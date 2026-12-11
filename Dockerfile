# kp-canonicalization's image (#540): the processing workers of every Processing Profile
# (`kp-canonicalization worker --queue ...`; the chart names each container's command), with the
# bundled profile files and the model weights. Nothing is downloaded at run time.
# Build at the root of the tree `scripts/split --weights DIR` made, whose weights/ holds each file
# of src/kp_canonicalization/model-manifest.json, whole or in chunks (weights/README.md):
#   docker build --platform linux/amd64 -t kp-canonicalization:<tag> .
# The build fails unless every file, joined, has the manifest's sha256. Each source can be
# swapped at build time; the defaults are public:
#   --build-arg PYTHON_IMAGE=...  the base image, a Python 3.12 on Debian (glibc), with apt
#   --build-arg UV_IMAGE=...      the image uv is copied from
#   --build-arg PYPI_URL=...      a mirror of https://pypi.org/simple
#   --build-arg TORCH_URL=...     a mirror of https://download.pytorch.org/whl/cpu
#   --build-arg DEBIAN_URL=...           a mirror of http://deb.debian.org/debian, and
#   --build-arg DEBIAN_SECURITY_URL=...  of http://deb.debian.org/debian-security, for the apt
#     step; each replaces that line of the base image's debian.sources (deb822, as the default
#     image has). The build fails when the line is not there, when the URL holds &, | or a
#     backslash, and, with either given, when apt cannot read any source. Unset, the base image's
#     own sources are used. A mirror URL stays in the image's sources and history: no credentials.
# Three layers change at their own pace, so a release that changes only our code adds only the
# last: the locked packages (deps), the weights (weights), our packages (build, the files the
# project's install added to the venv).
ARG PYTHON_IMAGE=python:3.12-slim-bookworm
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.11.14
FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS deps
COPY --from=uv /uv /bin/uv
ARG PYPI_URL=https://pypi.org/simple
ARG TORCH_URL=https://download.pytorch.org/whl/cpu
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /build
COPY pyproject.toml uv.lock ./
# uv sync installs from the URLs in uv.lock whatever index is set, so the locked set is exported
# with its hashes and installed from the index given; a hash pins each file, whichever index
# serves it.
RUN uv export --frozen --no-default-groups --no-emit-project --format requirements-txt \
      -o requirements.txt \
    && uv venv /app/.venv \
    && uv pip install --python /app/.venv --no-deps --require-hashes -r requirements.txt \
      --index-url "$PYPI_URL" --extra-index-url "$TORCH_URL" \
      --index-strategy unsafe-best-match \
    && find /app/.venv | sort > /tmp/deps

FROM deps AS build
COPY src ./src
RUN uv pip install --python /app/.venv --no-deps --index-url "$PYPI_URL" . \
    && find /app/.venv | sort | comm -13 /tmp/deps - > /tmp/ours \
    && mkdir /ours && tar -cf - --no-recursion -T /tmp/ours | tar -xf - -C /ours

# Only the manifest and its checker (standard library only), so a code change keeps this stage.
FROM ${PYTHON_IMAGE} AS weights
COPY src/kp_canonicalization/weights.py src/kp_canonicalization/model-manifest.json \
     /tmp/checker/kp_canonicalization/
COPY assemble-weights.py /tmp/
COPY weights /tmp/weights
RUN PYTHONPATH=/tmp/checker python /tmp/assemble-weights.py /tmp/weights /models

FROM ${PYTHON_IMAGE}
ARG DEBIAN_URL=""
ARG DEBIAN_SECURITY_URL=""
# opencv-python (from rapidocr) links against X and GL even when nothing is displayed.
# A given mirror replaces its URIs line; then a source apt cannot read fails the build, where plain
# apt-get update only warns.
RUN sources=/etc/apt/sources.list.d/debian.sources && update="apt-get update" \
    && mirror() { \
      case "$2" in *'&'* | *'|'* | *'\'*) echo "$1 must not contain &, | or a backslash" >&2; \
        return 1;; esac; \
      grep -q "^URIs: http://deb.debian.org/$3\$" $sources \
        || { echo "$1: $sources has no URIs: http://deb.debian.org/$3 line" >&2; return 1; }; \
      sed -i "s|^URIs: http://deb.debian.org/$3\$|URIs: $2|" $sources \
        && update="apt-get update --error-on=any"; } \
    && { [ -z "$DEBIAN_URL" ] || mirror DEBIAN_URL "$DEBIAN_URL" debian; } \
    && { [ -z "$DEBIAN_SECURITY_URL" ] \
      || mirror DEBIAN_SECURITY_URL "$DEBIAN_SECURITY_URL" debian-security; } \
    && $update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libxcb1 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=deps /app/.venv /app/.venv
COPY --from=weights /models /models
COPY --from=build /ours/ /
ENV PATH=/app/.venv/bin:$PATH HF_HUB_OFFLINE=1 DOCLING_ARTIFACTS_PATH=/models
# numeric, so that runAsNonRoot can check it
USER 10001:10001
