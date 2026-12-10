"""markdown-mapping: the Markdown mapper (#346). A Markdown request's parsed document and
Processing Result mapped to its Canonical content, and the Markdown parts of its validation
(docs/design/knowledge-platform-canonical-content-spec.md, the passages marked *Markdown*).
A method without inventory items, like canonical-mapping, whose check_content it runs.

    build(result, parse, store) -> dict           the content (spec §3, §4)
    validate(content, main, store) -> None        spec §6; raises ProcessingFailure

`parse` is the parse stage's record (kp_canonicalization.stages.markdown, "markdown-parse/v1"),
of which build reads `document` (markdown_parse's parsed document), `images` (each distinct
registered attachment image: its object key `ref`, `sha256`, `size` and the `pictures` that use
it; a picture in no entry has `image` null) and `limitations` (the document limitations, spec
§3.5, `{code, detail}`). `result` is the request's Processing Result, of which build reads:

    request       request_id, document_uid, source_revision_id, adopted_version,
                  adoption_sequence, files[{role, sha256, size, media_type, ...}]
    profile       id, status_rule, methods[{id, version, components}] in profile order
    enrichments   each with its whole content: item_id, method_ref{id, version}, scope, origin,
                  target_refs, content, status, status_reason

The content's limitations are the parse record's, with scope "document". An
enrichment that targets a picture names every picture block of that image, in block order
(spec §3.3).
"""

import re
from pathlib import PurePosixPath
from typing import Any

from markdown_it import MarkdownIt

from kp_canonicalization.methods.canonical_mapping import (
    MEDIA_TYPES,
    REVISION,
    SCHEMA,
    _invalid,
    _mismatch,
    check_content,
    enrichment,
    processing,
    revision_id,
)
from kp_canonicalization.ports.object_store import ObjectNotFound, ObjectStore
from kp_canonicalization.stages import in_thread, sha256

ID = "markdown-mapping"
VERSION = 1
LINE_END = re.compile(r"\r\n|\r|\n")  # CommonMark §2.1
# Indentation and block quote markers: before other text they are its containers' (or its own
# indentation, which no form here depends on).
MARKS = re.compile(r"[ \t>]*")
LIST_MARKER = re.compile(r"(?:\d{1,9}[.)]|[-+*])(?:[ \t]+|$)")
THEMATIC_BREAK = re.compile(r"(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,}")  # §4.1
COMMENTS = re.compile(r"\s*<!--.*?-->(?:\s*<!--.*?-->)*\s*", re.DOTALL)
FRONT_MATTER_OPEN = re.compile(r"-{3,}[ \t]*")
FRONT_MATTER_CLOSE = re.compile(r"[ \t]*-{3,}[ \t]*|\.\.\.[ \t]*")  # dashes, or YAML's document end


async def build(result: dict[str, Any], parse: dict[str, Any], store: ObjectStore) -> dict:
    """The content of a Markdown request (module docstring)."""
    request = result["request"]
    prefix = f"documents/{request['document_uid']}/items/"
    artifacts: dict[str, dict[str, Any]] = {}

    def manifest(ref: str, kind: str, digest: str, size: int) -> str:
        media = MEDIA_TYPES.get(PurePosixPath(ref).suffix.lower(), "application/octet-stream")
        artifacts[ref] = {"ref": ref, "kind": kind, "media_type": media,
                          "sha256": digest, "size": size}  # fmt: skip
        return ref

    image_of: dict[str, str] = {}  # a picture block's ref -> its image's reference
    uses: dict[str, list[str]] = {}  # an image's reference -> its picture blocks
    for image in parse["images"]:
        # A key outside the prefix stays whole and fails REFERENCE_FORM.
        ref = manifest(image["ref"].removeprefix(prefix), "picture_image", image["sha256"],
                       image["size"])  # fmt: skip
        uses[ref] = image["pictures"]
        image_of |= dict.fromkeys(image["pictures"], ref)
    blocks = []
    for parsed_block in parse["document"]["blocks"]:
        block = dict(parsed_block)
        if block["kind"] == "picture":
            image = image_of.get(block["ref"])
            written = f"![{block.get('alt', '')}]({image or block['source_target']})"
            block["markdown"] = "\n".join(block.pop("prefix") + x for x in written.split("\n"))
            block |= {"image": image, "native_text": []}
        elif block["ref"].startswith("#/texts/"):
            block["role_uncertain"] = False
        blocks.append(block)

    targets = await in_thread(_targets, result["enrichments"], image_of, uses)
    enrichments = [enrichment(e) | {"target_refs": refs}
                   for e, refs in zip(result["enrichments"], targets, strict=True)]  # fmt: skip
    return {
        "schema": SCHEMA,
        "revision": {"canonical_revision_id": revision_id(request["request_id"])}
        | {key: request[key] for key in REVISION},
        "source_files": [
            {key: f[key] for key in ("role", "sha256", "size", "media_type")}
            for f in request["files"]
        ],
        "processing": processing(result["profile"]),
        "pages": [],
        "blocks": blocks,
        "enrichments": enrichments,
        "limitations": [
            {"code": x["code"], "scope": "document", "detail": x["detail"]}
            for x in parse["limitations"]
        ],
        "omitted": parse["document"]["omitted"],
        "artifacts": sorted(artifacts.values(), key=lambda a: a["ref"]),
    }


def _targets(
    enrichments: list[dict[str, Any]], image_of: dict[str, str], uses: dict[str, list[str]]
) -> list[list[str]]:
    """Each enrichment's target_refs with every picture block of each image it targets, in order
    of first appearance, in time linear in the refs."""
    found = []
    for e in enrichments:
        targets: dict[str, None] = {}
        expanded: set[str] = set()
        for target in e["target_refs"]:
            image = image_of.get(target)
            if image is None:
                targets.setdefault(target)
            elif image not in expanded:
                expanded.add(image)
                targets |= dict.fromkeys(uses[image])
        found.append(list(targets))
    return found


async def validate(content: dict[str, Any], main: bytes, store: ObjectStore) -> None:
    """Spec §6, in its order, for a Markdown request whose `main` file is `main`: check_content,
    then COVERAGE over the source file (never the parser's output), then ARTIFACT. Raises
    ProcessingFailure CANONICAL_INVALID, or ARTIFACT_MISMATCH for the ARTIFACT check."""
    await in_thread(check_content, content)
    await in_thread(_coverage, content, main)
    attachments = {f["sha256"] for f in content["source_files"] if f["role"] == "attachment"}
    prefix = f"documents/{content['revision']['document_uid']}/items/"
    for entry in content["artifacts"]:
        try:
            data = await store.get(prefix + entry["ref"])
        except ObjectNotFound:
            raise _mismatch(entry["ref"]) from None
        if (sha256(data), len(data)) != (entry["sha256"], entry["size"]) or (
            entry["sha256"] not in attachments
        ):
            raise _mismatch(entry["ref"])


def _coverage(content: dict[str, Any], main: bytes) -> None:
    """Spec §6 COVERAGE, Markdown: every non-blank line of `main` is in the locators of a block or
    an omitted range, and each range's lines have its reason's form."""
    source = LINE_END.split(main.decode("utf-8-sig"))
    held = {
        n
        for entry in content["blocks"] + content["omitted"]
        for loc in entry["locators"]
        if loc["kind"] == "markdown"
        for n in range(loc["line_start"], loc["line_end"] + 1)
    }
    for n, line in enumerate(source, 1):
        # blank: nothing but quote markers and white space as str.strip reads it, the parser's own
        if n not in held and line.replace(">", "").strip():
            raise _invalid("COVERAGE", f"line {n}")
    for entry in content["omitted"]:
        for loc in entry["locators"]:
            first, last = loc["line_start"], loc["line_end"]
            lines = source[first - 1 : last]
            if last > len(source) or not _has_form(entry["reason"], lines, first):
                raise _invalid("COVERAGE", f"{entry['reason']} lines {first}-{last}")


def _has_form(reason: str, lines: list[str], first: int) -> bool:
    if reason == "FRONT_MATTER":
        return (
            first == 1
            and len(lines) >= 2
            and FRONT_MATTER_OPEN.fullmatch(lines[0]) is not None
            and FRONT_MATTER_CLOSE.fullmatch(lines[-1]) is not None
        )
    rest = "".join("\n" + MARKS.sub("", line, count=1) for line in lines[1:])
    for bare in _bare(lines[0]):
        if reason == "THEMATIC_BREAK" and not rest and THEMATIC_BREAK.fullmatch(bare):
            return True
        if reason == "HTML_COMMENT" and COMMENTS.fullmatch(bare + rest):
            return True
        if reason == "LINK_DEFINITION" and _link_definition(bare + rest):
            return True
    return False


def _bare(line: str) -> list[str]:
    """`line` without its containers' markers and indentation, each way it may be read: with
    no list marker removed, then with one more at a time."""
    found = []
    while True:
        line = MARKS.sub("", line, count=1)
        found.append(line)
        m = LIST_MARKER.match(line)
        if m is None:
            return found
        line = line[m.end() :]


def _link_definition(text: str) -> bool:
    """`text` is link reference definitions and nothing else (CommonMark §4.7)."""
    env: dict[str, Any] = {}
    return not MarkdownIt("commonmark").parse(text, env) and bool(env.get("references"))
