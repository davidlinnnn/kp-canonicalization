"""Activity bodies of the paper-pdf workflow (#129, stage graph and Activities).

Each stage module exposes `async def run(input, ports, runtime)`, free of Temporal: the
Temporal wrappers in kp_canonicalization.worker only add heartbeats, cancellation and the
runtime. Temporal payloads carry references (object keys) and digests only.

Object keys (#129, object storage and registration):

    documents/{document_uid}/items/{key}/...         registered, write-once, shared across requests
    requests/{request_id}/attempts/{run_id}/plan.json the frozen group plan of one attempt
    requests/{request_id}/attempts/{run_id}/receipts/{item_id}/{attempt}.json
                                                      external request receipts (#133); the
                                                      Document Summary's add a directory per
                                                      chunk or the overview (#155)
    requests/{request_id}/attempts/{run_id}/request-cap/{service}/{n}
                                                      one write-once cap entry per send, n up to
                                                      the request cap; holds the receipt key (#369)
    requests/{request_id}/attempts/{run_id}/outcomes/{key}/outcome.json
                                                      outcome records that must not be reused
    requests/{request_id}/result.json | failure.json  the Processing Result or failure report

Enrichment (#132): inventory lists one item per enrichment target; an enrichment Activity
registers one outcome record per item under documents/{document_uid}/items/{key}/, and
finalize applies the profile's status rule to the outcome records. The check Activity (#161)
registers a Quality Check's outcome records the same way, and finalize merges each into the
record of the item it judges.
"""

import asyncio
import contextlib
import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

from kp_canonicalization.identity import canonical_json
from kp_canonicalization.methods import DocumentItem, InventoryItem, MethodOutput, MethodUnavailable
from kp_canonicalization.ports.clock import Clock, SystemClock
from kp_canonicalization.ports.inference import InferenceTransport
from kp_canonicalization.ports.object_store import ObjectNotFound, ObjectStore
from kp_canonicalization.ports.status_reporter import StatusReporter
from kp_canonicalization.profile import Method, ProcessingProfile

Cause = Literal["source", "platform"]
# v2 §6: configuration, method and integrity fail the document even on one item; source
# means the Source Revision itself is unprocessable; platform covers the rest.
Category = Literal["source", "configuration", "method", "integrity", "platform"]
ERROR_DOMAIN = "kp-canonicalization"
FAILURE_TYPE = "ProcessingFailure"  # ApplicationError type carrying ProcessingFailure.details()


@dataclass(frozen=True)
class Ports:
    store: ObjectStore
    reporter: StatusReporter
    clock: Clock = SystemClock()
    heartbeat: Callable[[], None] = lambda: None  # called after each completed item
    # told the requests the summary overview has answered, for its workflow's report (#396);
    # it never raises: lost progress must not fail the overview
    progress: Callable[[int], Awaitable[None]] = lambda done: asyncio.sleep(0)
    vlm: InferenceTransport | None = None  # only the vlm worker has one
    summary: InferenceTransport | None = None  # only the summary worker has one
    d3: InferenceTransport | None = None  # only the d3 worker has one


@dataclass(frozen=True)
class Runtime:
    profile: ProcessingProfile  # the worker's Processing Profile, loaded at start
    # The bucket ports.store reads; until #57 decides custody, custody_ref must name it.
    custody_bucket: str
    build_id: str  # the worker build, e.g. "1-r1"; recorded in runtime_identity
    # The family's settings with the deployment's overrides (kp_canonicalization.settings).
    settings: dict[str, Any]


class NoAnswer(Exception):
    """A request's retry chain ended without a usable answer; reason is Sent.reason. Defined here,
    beside ProcessingFailure, so that a method can tell it from a bug (#401)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ProcessingFailure(Exception):
    """A failure that ends the request with a failure report. `reason` is UPPER_SNAKE_CASE;
    `metadata` holds extra string facts (limit and actual values) for the AIP-193 block.
    `retryable` is False exactly when a rerun of the same Processing Profile version must fail
    the same way (#57 M3). `metadata` may be logged; `source_facts` (file names, image
    targets: CODING_STANDARDS § Logs and metrics) reach only the error block, through details()."""

    def __init__(
        self,
        cause: Cause,
        category: Category,
        reason: str,
        message: str,
        retryable: bool = False,
        metadata: dict[str, str] | None = None,
        source_facts: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.cause = cause
        self.category = category
        self.reason = reason
        self.message = message
        self.retryable = retryable
        self.metadata = metadata or {}
        self.source_facts = source_facts or {}

    def details(self) -> dict[str, Any]:
        """JSON-safe form carried across Temporal; error_block() turns it into the AIP-193
        block."""
        return {
            "cause": self.cause,
            "category": self.category,
            "reason": self.reason,
            "message": self.message,
            "retryable": self.retryable,
            "metadata": {**self.metadata, **self.source_facts},
        }


def error_block(details: dict[str, Any], occurred_at: str, support_ref: str) -> dict[str, Any]:
    """AIP-193 error block for the failure report and the failed status report. The cause, which
    admission reads (#97: source is a rejection), and the category go into metadata."""
    return {
        "domain": ERROR_DOMAIN,
        "reason": details["reason"],
        "message": details["message"],
        "retryable": details["retryable"],
        "metadata": {
            "cause": details["cause"],
            "category": details["category"],
            **details["metadata"],
        },
        "support_ref": support_ref,
        "occurred_at": occurred_at,
    }


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def custody_keys(start: Any, custody_bucket: str) -> list[str]:
    """The object key of each of start's files, in order, when start has every admission spec
    §10 field with its JSON type, priority normal or low, and files holds exactly one role main
    and otherwise role attachment, each custody_ref s3://{custody_bucket}/{key}; otherwise
    raises ProcessingFailure(platform, configuration, INVALID_START_INPUT)."""
    invalid = ProcessingFailure(
        "platform", "configuration", "INVALID_START_INPUT", "Invalid workflow start input"
    )
    strings = (
        "request_id",
        "document_uid",
        "source_revision_id",
        "adopted_version",
        "initiator",
        "priority",
        "trace_id",
    )
    if (
        not isinstance(start, dict)
        or any(not isinstance(start.get(key), str) for key in strings)
        or type(start.get("adoption_sequence")) is not int
        or start["priority"] not in ("normal", "low")
        or not isinstance(start.get("files"), list)
    ):
        raise invalid
    keys = []
    for file in start["files"]:
        if (
            not isinstance(file, dict)
            or any(
                not isinstance(file.get(key), str)
                for key in ("path", "role", "custody_ref", "sha256", "media_type")
            )
            or type(file.get("size")) is not int
            or file["role"] not in ("main", "attachment")
        ):
            raise invalid
        try:
            ref = urlsplit(file["custody_ref"])
        except ValueError as exc:
            raise invalid from exc
        if (
            ref.scheme != "s3"
            or ref.netloc != custody_bucket
            or not ref.path[1:]
            or ref.query
            or ref.fragment
        ):
            raise invalid
        keys.append(ref.path[1:])
    if [file["role"] for file in start["files"]].count("main") != 1:
        raise invalid
    return keys


def check_limit(reason: str, actual: int | float, limit: int, **facts: str) -> None:
    """Raise ProcessingFailure(source, source, reason) with metadata limit, actual and facts
    when actual exceeds limit."""
    if actual > limit:
        raise ProcessingFailure(
            "source",
            "source",
            reason,
            "Source exceeds the processing limit",
            metadata={
                "limit": str(limit),
                "actual": str(int(actual)) if actual == int(actual) else str(actual),
                **facts,
            },
        )


@dataclass(frozen=True)
class PrepareInput:
    start: Any  # admission may send anything; prepare validates
    run_id: str  # Temporal run ID; names the attempt's scratch prefix


@dataclass(frozen=True)
class Plan:
    source_key: str  # object key of the main file in custody
    source_sha256: str
    page_count: int
    groups: list[list[int]]  # [first, last], 1-based inclusive, in page order
    no_text_layer_pages: list[int]
    ref: str  # requests/{request_id}/attempts/{run_id}/plan.json
    # The worker's settings (Runtime.settings), frozen into workflow history by this
    # Activity's result; the workflow takes the later Activities' options from it.
    runtime: dict[str, Any]
    check: bool = False  # the profile lists a Quality Check: the workflow runs the check Activity


@dataclass(frozen=True)
class GroupInput:
    document_uid: str
    source_key: str
    source_sha256: str
    pages: list[int]  # [first, last]


@dataclass(frozen=True)
class GroupRef:
    pages: list[int]  # [first, last]
    ref: str  # key of the registered group.json
    digest: str  # sha256 of its bytes
    reused: bool  # True when it was registered before this call


@dataclass(frozen=True)
class Registered:
    ref: str  # key of the registered object
    digest: str  # sha256 of its bytes
    reused: bool


async def registered(store: ObjectStore, ref: str) -> Registered | None:
    """The object already registered at ref (reused=True), or None."""
    if await store.head(ref) is None:
        return None
    return Registered(ref, sha256(await store.get(ref)), True)


async def register(store: ObjectStore, ref: str, body: bytes) -> Registered:
    """Write once. When another writer won, its object is returned with reused=True."""
    created = await store.put_if_absent(ref, body)
    if not created:
        body = await store.get(ref)
    return Registered(ref, sha256(body), not created)


def item_prefix(document_uid: str, key: str) -> str:
    """documents/{document_uid}/items/{key}: where one registered item's objects live."""
    return f"documents/{document_uid}/items/{key}"


async def register_item(
    store: ObjectStore, prefix: str, record: str, body: bytes, files: dict[str, bytes]
) -> Registered:
    """Put each file at {prefix}/{name} (first write wins), then register {prefix}/{record}
    write-once and last, so that the record's presence means the item is complete."""
    for name, data in files.items():
        await store.put_if_absent(f"{prefix}/{name}", data)
    return await register(store, f"{prefix}/{record}", body)


async def in_thread[T](function: Callable[..., T], *args: Any) -> T:
    """asyncio.to_thread that, when cancelled, waits for the thread to end before raising
    CancelledError: a thread cannot be stopped, and the worker must not free the slot of a
    parser that still runs."""
    future = asyncio.ensure_future(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        while not future.done():
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.wait({future})
        raise


async def read_verified(
    store: ObjectStore, ref: str, digest: str, failure: Callable[[], ProcessingFailure]
) -> bytes:
    """The object at ref; raises failure() when it is missing or its sha256 is not digest."""
    try:
        data = await store.get(ref)
    except ObjectNotFound as exc:
        raise failure() from exc
    if sha256(data) != digest:
        raise failure()
    return data


def outcome_record_missing(item_id: str) -> ProcessingFailure:
    """The integrity failure of an item without a usable outcome record."""
    return ProcessingFailure(
        "platform",
        "integrity",
        "OUTCOME_RECORD_MISSING",
        "Enrichment outcome record is missing or differs from its declared digest",
        retryable=True,
        metadata={"item_id": item_id},
    )


@dataclass(frozen=True)
class AssembleInput:
    document_uid: str
    source_key: str
    source_sha256: str
    groups: list[GroupRef]  # every group of the plan, in page order


@dataclass(frozen=True)
class InventoryInput:
    document_uid: str
    source_key: str
    source_sha256: str
    groups: list[GroupRef]  # every group of the plan, in page order (for page images)
    assembly: Registered


@dataclass(frozen=True)
class InventoryRef:
    ref: str  # key of the registered inventory.json
    digest: str
    reused: bool
    items: int  # number of enrichment items it lists


@dataclass(frozen=True)
class EnrichInput:
    document_uid: str
    inventory: InventoryRef
    request_id: str  # with run_id, names the attempt's scratch prefix (receipts)
    run_id: str


@dataclass(frozen=True)
class OutcomeRef:
    item_id: str  # the inventory item this outcome record answers
    ref: str  # key of the registered outcome.json
    digest: str  # sha256 of its bytes
    reused: bool  # True when it was registered before this call


def method_failure(item_id: str, error: Exception) -> ProcessingFailure:
    """A method's exception as the document failure: MethodUnavailable is configuration /
    METHOD_UNAVAILABLE, retryable (a deployment fix cures it), anything else method /
    METHOD_ERROR."""
    if isinstance(error, MethodUnavailable):
        return ProcessingFailure(
            "platform",
            "configuration",
            "METHOD_UNAVAILABLE",
            str(error),
            retryable=True,
            metadata={"item_id": item_id},
        )
    return ProcessingFailure(
        "platform",
        "method",
        "METHOD_ERROR",
        "Enrichment method failed",
        metadata={"item_id": item_id},
    )


def enrichment_key(document_uid: str, item: InventoryItem | DocumentItem, method: Method) -> str:
    """The item's reuse key, including its ordered inputs and its target: the compact sorted-key
    JSON of {"target_ref", "page", "bbox"} for an InventoryItem, of {"target_ref"} for a
    DocumentItem."""
    fields = dict(item)
    target = canonical_json(
        {key: fields[key] for key in ("target_ref", "page", "bbox") if key in fields}
    ).decode("utf-8")
    return method.reuse_key(document_uid, [*(ref["sha256"] for ref in item["input_refs"]), target])


async def enrichment_inputs(
    store: ObjectStore,
    item: InventoryItem | DocumentItem,
    verified: dict[str, tuple[bytes, str]],
    lock: asyncio.Lock,
) -> list[bytes]:
    """Read each ref once per call; missing bytes or conflicting digests fail integrity."""

    def invalid() -> ProcessingFailure:
        return ProcessingFailure(
            "platform",
            "integrity",
            "INPUT_DIGEST_MISMATCH",
            "Enrichment input is missing or differs from its declared digest",
            retryable=True,
            metadata={"item_id": item["item_id"]},
        )

    inputs = []
    async with lock:
        for source in item["input_refs"]:
            if source["ref"] not in verified:
                data = await read_verified(store, source["ref"], source["sha256"], invalid)
                verified[source["ref"]] = (data, source["sha256"])
            data, digest = verified[source["ref"]]
            if digest != source["sha256"]:
                raise invalid()
            inputs.append(data)
    return inputs


def enrichment_body(method: Method, prefix: str, output: MethodOutput) -> bytes:
    """The enrichment-outcome/v1 bytes, with each declared field's outcome when present."""
    record = {
        "schema": "enrichment-outcome/v1",
        "method_ref": {
            "id": method.id,
            "version": method.version,
            "digest": method.module_digest,
        },
        "scope": method.scope,
        "origin": getattr(method.package, "ORIGIN", None),  # a Quality Check has none
        "outcome": output.outcome,
        "reason": output.reason,
        "content": output.content,
        "evidence_refs": [f"{prefix}/{name}" for name in output.evidence],
        "provider_artifact_ref": (
            f"{prefix}/{output.provider_artifact}" if output.provider_artifact else None
        ),
        "signals": output.signals,
        "contradictions": output.contradictions,
    }
    if hasattr(method.package, "FIELDS"):
        fields = {}
        for name in method.package.FIELDS:
            field = (
                MethodOutput(outcome="failed", reason=output.reason)
                if output.outcome == "failed"
                else output.fields[name]
            )
            fields[name] = {
                "outcome": field.outcome,
                "reason": field.reason,
                "content": field.content,
                "signals": field.signals,
                "contradictions": field.contradictions,
            }
        record["fields"] = fields
    return canonical_json(record)


async def register_enrichment(
    store: ObjectStore,
    item_id: str,
    method: Method,
    prefix: str,
    output: MethodOutput,
) -> OutcomeRef:
    """Register the item's files before its outcome; return the first writer's record."""
    body = enrichment_body(method, prefix, output)
    result = await register_item(store, prefix, "outcome.json", body, output.files)
    return OutcomeRef(item_id, result.ref, result.digest, result.reused)


@dataclass(frozen=True)
class CheckInput:
    enrich: EnrichInput
    outcomes: list[OutcomeRef]  # from every enrichment Activity, in any order


@dataclass(frozen=True)
class FinalizeInput:
    start: dict[str, Any]
    plan: Plan
    groups: list[GroupRef]
    assembly: Registered
    inventory: InventoryRef
    outcomes: list[OutcomeRef]  # from every enrichment Activity and the check, in any order


@dataclass(frozen=True)
class Finalized:
    ref: str  # requests/{request_id}/result.json, the Processing Result
    candidate: dict[str, Any]  # {"ref", "sha256", "size"} of the stored content object (§7.3)


@dataclass(frozen=True)
class FailureInput:
    request_id: str  # the workflow ID; the start input may be too malformed to hold it
    start: Any  # admission may send anything; prepare validates
    stage: Literal["prepare", "parse", "enrich", "finalize"]
    cause: Cause
    error: dict[str, Any]  # error_block()
    inventory_ref: str | None


@dataclass(frozen=True)
class SummaryPlan:
    item_id: str  # the Document Summary's inventory item
    key: str  # its reuse key: documents/{document_uid}/items/{key}
    sections: Registered | None  # the registered sections.json; None when outcome is set
    chunks: int  # number of chunk Activities to run
    outcome: OutcomeRef | None  # the outcome record already registered, when reused
    # the method's planned(): requests of the chunk Activities and of the overview Activity
    chunk_requests: int = 0
    overview_requests: int = 0
    # the summary's budget and the overview Activity's least share of it, seconds (#372)
    budget_s: float = 0.0
    overview_share_s: float = 0.0
    # chunks a child workflow runs when the plan has more; 0, or chunks <= it: all inline (#374)
    chunks_per_child: int = 0
    # least seconds between two progress reports while chunks complete; 0: none (#389)
    report_every_s: float = 0.0


@dataclass(frozen=True)
class ChunkInput:
    enrich: EnrichInput
    plan: SummaryPlan
    index: int  # which chunk of sections.json


@dataclass(frozen=True)
class ChunksInput:
    """A summary_chunks child workflow's: chunks first to last - 1 of the plan (#374)."""

    enrich: EnrichInput
    plan: SummaryPlan
    first: int
    last: int
    runtime: dict[str, Any]  # the Plan's, as the parent workflow has it
    since: float = 0.0  # workflow time of the parent's last progress report, or summary start


@dataclass(frozen=True)
class OverviewInput:
    enrich: EnrichInput
    plan: SummaryPlan
    complete: bool  # every chunk Activity returned within the summary budget
    budget_s: float  # its share of the summary budget; no send starts later
    since_s: float = 0.0  # seconds since the workflow's last progress report, when scheduled
