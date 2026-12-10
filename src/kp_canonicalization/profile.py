"""Processing Profile: a yaml file shipped with the worker, released and immutable once it is on
`dev` (ADR-0010)."""

import importlib
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any, Literal

import yaml

from kp_canonicalization.identity import module_digest, reuse_key

PROFILES_DIR = Path(__file__).parent / "profiles"
# The inference egresses of the data-security design §5; a new one updates §5 in the same PR.
Service = Literal["vlm", "summary", "d3"]
SERVICES: tuple[Service, ...] = ("vlm", "summary", "d3")
# Named after what their workers can run; each Processing Profile version has its own.
Queue = Literal["orchestration", "inference", "vlm", "summary", "d3"]
QUEUES: tuple[Queue, ...] = ("orchestration", "inference", "vlm", "summary", "d3")


def latest_profile(family: str = "paper-pdf") -> Path:
    """The bundled file of `family` with the highest version: the one this tree's method
    packages load, since an older file names method versions the tree has moved past."""
    paths = list(PROFILES_DIR.glob(f"{family}@*.yaml"))
    if not paths:
        raise ProfileError(f"{PROFILES_DIR}: no {family}@<N>.yaml")
    return max(paths, key=lambda p: int(p.stem.rpartition("@")[2]))


def family(profile_id: str) -> str:
    """The family of a Processing Profile version, `paper-pdf` for `paper-pdf@2`: the workflow
    type its requests start, and kp_canonicalization.families.<family with _>, its code."""
    return profile_id.rpartition("@")[0]


def family_code(name: str) -> ModuleType:
    """The module of family `name` (families/__init__.py says what it declares)."""
    module = f"kp_canonicalization.families.{name.replace('-', '_')}"
    try:
        return importlib.import_module(module)
    except ModuleNotFoundError as exc:
        if exc.name != module:
            raise  # the family's module exists; something it imports does not
        raise ProfileError(f"no code for family {name}: {exc}") from exc


def profile_queues(profile_id: str) -> tuple[Queue, ...]:
    """The task queues that the bundled file of profile_id declares, read from that file alone,
    so that it answers for a version this tree no longer loads; QUEUES when the file declares
    none or this tree has no such file."""
    path = PROFILES_DIR / f"{profile_id}.yaml"
    try:
        data = yaml.safe_load(path.read_text())
    except FileNotFoundError:
        return QUEUES
    except (OSError, yaml.YAMLError) as exc:
        raise ProfileError(f"{path}: {exc}") from exc
    return _queues(data, path)


def _check_feeds_mapper(data: dict[str, Any], methods: dict[str, "Method"], path: Path) -> None:
    """`feeds_mapper`, which scripts/check-method-versions reads: {listed method id: [repo path,
    ...]}, the code besides the method package that decides the Canonical content. Only
    paper-pdf may leave it out (its finalize and status rules then feed canonical-mapping), so
    another family's finalize never goes unguarded."""
    if "feeds_mapper" not in data:
        if family(str(data["profile"])) != "paper-pdf":
            raise ProfileError(f"{path}: missing feeds_mapper, the code that feeds its mapper")
        return
    feeds = data["feeds_mapper"]
    if not isinstance(feeds, dict) or not all(
        method in methods
        and isinstance(paths, list)
        and paths
        and all(isinstance(p, str) and p.startswith("src/") for p in paths)
        for method, paths in feeds.items()
    ):
        raise ProfileError(
            f"{path}: feeds_mapper must map listed method ids to lists of src/ paths"
        )


def _queues(data: Any, path: Path) -> tuple[Queue, ...]:
    """The file's `queues`, a list of distinct QUEUES names with orchestration (the queue a
    request starts on); QUEUES without the key."""
    if not isinstance(data, dict) or "queues" not in data:
        return QUEUES
    queues = data["queues"]
    if not isinstance(queues, list):
        raise ProfileError(f"{path}: queues must be a list")
    for queue in queues:
        if queue not in QUEUES:
            raise ProfileError(f"{path}: unknown queue {queue!r}; known: {', '.join(QUEUES)}")
        if queues.count(queue) > 1:
            raise ProfileError(f"{path}: queues lists {queue} twice")
    if "orchestration" not in queues:
        raise ProfileError(f"{path}: queues must include orchestration")
    return tuple(queues)


class ProfileError(Exception):
    """Malformed profile, or one that disagrees with the method packages: do not start."""


@dataclass(frozen=True)
class Method:
    id: str  # "docling-parse"
    version: int  # 1
    components: tuple[str, ...]  # declared order, e.g. ("docling-slim@2.132.0", ...)
    module_digest: str  # hex sha256 of the method package, computed when the profile loads
    package: ModuleType = field(compare=False, repr=False)  # kp_canonicalization.methods.<id>

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"

    @property
    def scope(self) -> Literal["item", "document"] | None:
        """ "item" for a package that declares TARGET, the package's SCOPE ("document") when it
        declares one, None for a method without inventory items (docling-parse, a Quality
        Check)."""
        if hasattr(self.package, "SCOPE"):
            return self.package.SCOPE
        return "item" if hasattr(self.package, "TARGET") else None

    @property
    def service(self) -> Service | None:
        """The external service whose Activities run its items: the package's SERVICE when it
        declares one, else "vlm" when it declares request and parse; None for a package that
        declares only run, whose items run in the local Activity."""
        if hasattr(self.package, "SERVICE"):
            return self.package.SERVICE
        return "vlm" if hasattr(self.package, "request") else None

    @property
    def checks(self) -> dict[str, Any]:
        """A Quality Check package's CHECKS, {judged method ref: Check}; {} for any other."""
        return getattr(self.package, "CHECKS", {})

    def reuse_key(self, document_uid: str, input_digests: Sequence[str]) -> str:
        """The reuse key of one of this method's items (identity.reuse_key)."""
        return reuse_key(document_uid, self.ref, self.components, self.module_digest, input_digests)


@dataclass(frozen=True)
class ProcessingProfile:
    id: str  # "paper-pdf@1"
    status_rule: str
    methods: dict[str, Method]  # keyed by method id, in file order
    queues: tuple[Queue, ...] = QUEUES  # the task queues its workers serve

    @property
    def family(self) -> str:
        return family(self.id)

    @property
    def quality_check(self) -> Method | None:
        """The profile's Quality Check, its method with checks; None when it lists none."""
        return next((method for method in self.methods.values() if method.checks), None)


def load_profile(path: Path) -> ProcessingProfile:
    """Load a profile yaml and check it against the method packages.

    Raises ProfileError when a required key (profile, status_rule, methods) is missing, the file
    still has `runtime` or `limitations` (its shape before #516: a stale limit there would look
    in force), the profile's family has no module under kp_canonicalization.families, `queues`
    or `feeds_mapper` is malformed (_queues, _check_feeds_mapper), a methods key is not
    `<id>@<int>`, a method's package (kp_canonicalization.methods.<id with _>) does not exist,
    or the package's ID or VERSION differs from the listed `<id>@<version>`, a method's service
    is not one of SERVICES, or a Quality Check judges a listed method at other versions only.
    When the package is missing or its VERSION is past the listed one, the error names the
    profile's release branch, the tree that still loads it.
    """
    try:
        data = yaml.safe_load(path.read_text())
        for key in ("profile", "status_rule", "methods"):
            if key not in data:
                raise ProfileError(f"{path}: missing required key {key}")
        for key in ("runtime", "limitations"):
            if key in data:
                raise ProfileError(
                    f"{path}: {key} is no longer part of a Processing Profile (#516): settings "
                    "are the worker's (kp_canonicalization.settings), method-level limitations "
                    "the content specification's §3.5; remove the section"
                )
        try:
            family_code(family(str(data["profile"])))
        except ProfileError as exc:
            raise ProfileError(f"{path}: {exc}") from exc
        queues = _queues(data, path)
        methods: dict[str, Method] = {}
        for ref, entry in data["methods"].items():
            match = re.fullmatch(r"([a-z][a-z0-9-]*)@(\d+)", str(ref))
            if not match:
                raise ProfileError(f"{path}: malformed method key {ref!r}; expected <id>@<int>")
            method_id, version = match.group(1), int(match.group(2))
            if method_id in methods:
                raise ProfileError(f"{path}: duplicate method ID {method_id}")
            package_name = f"kp_canonicalization.methods.{method_id.replace('-', '_')}"
            branch = f"release/{str(data['profile']).replace('@', '-')}"
            try:
                package = importlib.import_module(package_name)
            except ImportError as exc:
                raise ProfileError(
                    f"{path}: cannot import method {ref} ({package_name}): {exc}; if this tree "
                    f"is past {data['profile']}, load it on {branch}"
                ) from exc
            if getattr(package, "ID", None) != method_id:
                raise ProfileError(f"{path}: {ref} package ID differs from {method_id}")
            if getattr(package, "VERSION", None) != version:
                later = isinstance(package.VERSION, int) and package.VERSION > version
                hint = f"; this tree is past {data['profile']}, load it on {branch}"
                raise ProfileError(
                    f"{path}: {ref} package VERSION differs from {version}{hint if later else ''}"
                )
            if package.__file__ is None:
                raise ProfileError(f"{path}: {ref} package has no source file")
            method = Method(
                id=method_id,
                version=version,
                components=tuple(entry["components"]),
                module_digest=module_digest(Path(package.__file__).parent),
                package=package,
            )
            if method.service not in (None, *SERVICES):
                raise ProfileError(f"{path}: {ref} calls undeclared service {method.service!r}")
            methods[method_id] = method
        for check in methods.values():
            judged_ids = {ref.split("@")[0] for ref in check.checks}
            for method in methods.values():
                if method.id in judged_ids and method.ref not in check.checks:
                    raise ProfileError(f"{path}: {check.ref} has no check for {method.ref}")
        _check_feeds_mapper(data, methods, path)
        return ProcessingProfile(
            id=data["profile"],
            status_rule=data["status_rule"],
            methods=methods,
            queues=queues,
        )
    except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ProfileError(f"{path}: {exc}") from exc
