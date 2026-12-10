"""The Markdown workflow's stages before enrichment (#348; Markdown profile design §4, §6, §8):
prepare, parse and inventory, on the orchestration queue. Free of docling, torch and pypdfium
(design §6.1). The parse stage is the I/O around markdown-parse, which decides what parse.json
and summary-input.json hold (#440): the stage reads and registers, checks the limits and logs.

Registered objects, write-once, under documents/{document_uid}/items/:

    {key}/parse.json      {"schema": "markdown-parse/v1",
                           "main": {"ref", "sha256"},           the main file in custody
                           "document": markdown-parsed-document/v1 (methods.markdown_parse),
                           "images": [{"ref", "sha256", "size", "media_type", "pictures"}],
                               one per distinct registered attachment image (attachments
                               with equal bytes are one), in order of first use; ref is the
                               registered attachment's object key, media_type in lower case,
                               pictures the refs of every picture block that uses it, in
                               content order
                           "limitations": [{"code", "detail"}], the document limitations of
                               content spec §3.5 that apply, in the order HTML_IMAGE_NOT_CAPTURED,
                               REMOTE_IMAGE_NOT_CAPTURED, IMAGE_FORMAT_NOT_SUPPORTED
                           "summary_input": {"ref", "sha256"}}
    {key}/summary-input.json  {"document": DoclingDocument JSON}: the parsed document's text
                           blocks in order, each with its block's ref as self_ref, the input
                           document-summary@3 reads as "assembly"
    {key'}/attachments/{sha256}.{ext}  one attachment image, ext png, jpg, gif or webp by its
                           media type; key' depends on its bytes and ext alone, so another
                           revision of the document reuses it
    {key''}/inventory.json  {"schema": "markdown-inventory/v1", "profile", "parse_ref",
                           "parse_digest", "items"}

No file name enters a registered object, a log line or an exception's text: a failure carries
an attachment's path or an image's target in source_facts only, for the Source's error block.
"""

import io
import json
import logging
from dataclasses import dataclass
from typing import Any

from PIL import Image

from kp_canonicalization.identity import canonical_json
from kp_canonicalization.methods import markdown_parse
from kp_canonicalization.ports.object_store import ObjectNotFound, ObjectStore
from kp_canonicalization.stages import (
    InventoryRef,
    Ports,
    PrepareInput,
    ProcessingFailure,
    Registered,
    Runtime,
    check_limit,
    custody_keys,
    in_thread,
    item_prefix,
    register,
    register_item,
    registered,
    sha256,
)

log = logging.getLogger(__name__)

MEDIA_TYPE = "text/markdown"
# Pillow's format -> media type, as standalone-picture-interpretation@1 reads the bytes
PILLOW_FORMATS = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "MPO": "image/jpeg",
    "GIF": "image/gif",
    "WEBP": "image/webp",
}


@dataclass(frozen=True)
class SourceFile:
    path: str  # the Source's path; a file name, never logged
    key: str  # object key in custody
    sha256: str
    size: int
    media_type: str


@dataclass(frozen=True)
class MarkdownPlan:
    main: SourceFile
    attachments: list[SourceFile]  # in start-input order
    # The worker's settings (Runtime.settings), frozen into workflow history by prepare's result.
    runtime: dict[str, Any]


@dataclass(frozen=True)
class ParseInput:
    document_uid: str
    plan: MarkdownPlan


@dataclass(frozen=True)
class MarkdownInventoryInput:
    document_uid: str
    parse: Registered  # run_parse's result


def _source_failure(
    reason: str, message: str, metadata: dict[str, str], source_facts: dict[str, str]
) -> ProcessingFailure:
    return ProcessingFailure(
        "source", "source", reason, message, metadata=metadata, source_facts=source_facts
    )


async def read_source(store: ObjectStore, file: SourceFile) -> bytes:
    """The file's bytes from custody; platform, integrity SOURCE_NOT_FOUND or
    SOURCE_DIGEST_MISMATCH when absent or unlike its declaration."""
    try:
        data = await store.get(file.key)
    except ObjectNotFound:
        raise ProcessingFailure(
            "platform", "integrity", "SOURCE_NOT_FOUND", "Source object is absent"
        ) from None
    if len(data) != file.size or await in_thread(sha256, data) != file.sha256:
        raise ProcessingFailure(
            "platform",
            "integrity",
            "SOURCE_DIGEST_MISMATCH",
            "Source bytes differ from declaration",
        )
    return data


async def run_prepare(input: PrepareInput, ports: Ports, runtime: Runtime) -> MarkdownPlan:
    """Checks, in this order, raising ProcessingFailure on the first that fails:

    1. custody_keys(start), and the main file's media_type is text/markdown in any letter case
       -> platform, configuration, INVALID_START_INPUT.
    2. adopted_version equals runtime.profile.id -> platform, integrity, ADOPTED_VERSION_MISMATCH.
    3. The main file's declared size is at most the setting preflight.max_bytes
       -> source, source, SIZE_LIMIT_EXCEEDED, metadata limit and actual.
    4. Its object exists -> else platform, integrity, SOURCE_NOT_FOUND; its bytes match the
       declared sha256 and size -> else platform, integrity, SOURCE_DIGEST_MISMATCH.
    5. It decodes as UTF-8, a leading BOM allowed -> else source, source, ENCODING_UNSUPPORTED.

    Attachments are not read here: parse reads the ones an image uses. Returns the plan; it
    writes nothing.
    """
    start = input.start
    keys = custody_keys(start, runtime.custody_bucket)
    files = [
        SourceFile(f["path"], key, f["sha256"], f["size"], f["media_type"])
        for f, key in zip(start["files"], keys, strict=True)
    ]
    (main,) = [f for f, d in zip(files, start["files"], strict=True) if d["role"] == "main"]
    if main.media_type.lower() != MEDIA_TYPE:
        raise ProcessingFailure(
            "platform", "configuration", "INVALID_START_INPUT", "Invalid workflow start input"
        )
    if start["adopted_version"] != runtime.profile.id:
        raise ProcessingFailure(
            "platform",
            "integrity",
            "ADOPTED_VERSION_MISMATCH",
            "Adopted profile differs from worker",
        )
    check_limit("SIZE_LIMIT_EXCEEDED", main.size, runtime.settings["preflight"]["max_bytes"])
    data = await read_source(ports.store, main)
    try:
        data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ProcessingFailure(
            "source", "source", "ENCODING_UNSUPPORTED", "Main file is not UTF-8"
        ) from None
    return MarkdownPlan(
        main=main,
        attachments=[f for f in files if f is not main],
        runtime=runtime.settings,
    )


def _check_image(data: bytes, declared: str, max_pixels: int, line: str, path: str) -> None:
    """Raise ATTACHMENT_UNREADABLE when the bytes are not the declared format or their first
    frame does not decode, PIXEL_LIMIT_EXCEEDED when the image has more than max_pixels."""
    unreadable = _source_failure(
        "ATTACHMENT_UNREADABLE", "Attachment image cannot be decoded", {"line": line},
        {"path": path},
    )  # fmt: skip
    try:
        with Image.open(io.BytesIO(data)) as image:
            if PILLOW_FORMATS.get(image.format or "") != declared:
                raise unreadable
            width, height = image.size
            if width * height > max_pixels:
                raise _source_failure(
                    "PIXEL_LIMIT_EXCEEDED", "Source exceeds the processing limit",
                    {"limit": str(max_pixels), "actual": str(width * height), "line": line},
                    {"path": path},
                )  # fmt: skip
            image.load()  # decodes the first frame: verify() alone passes a truncated file
    except Image.DecompressionBombError:
        raise _source_failure(
            "PIXEL_LIMIT_EXCEEDED", "Source exceeds the processing limit",
            {"limit": str(max_pixels), "line": line}, {"path": path},
        ) from None  # fmt: skip
    except (ProcessingFailure, MemoryError):  # a starved worker is no fault of the document
        raise
    except Exception:  # Pillow raises more than OSError on damaged bytes (SyntaxError on a chunk)
        raise unreadable from None


async def run_parse(input: ParseInput, ports: Ports, runtime: Runtime) -> Registered:
    """Parse the main file and match each picture's target to an attachment with markdown-parse,
    register the attachment images and the parse record (module docstring). key =
    reuse_key(document_uid, markdown-parse, [main sha256, sha256 of the compact JSON of every
    file's [path, sha256, media_type]]). When parse.json exists, returns it with reused=True
    and reads nothing.

    Failures, in this order: markdown-parse's NESTING_LIMIT_EXCEEDED and ATTACHMENT_MISSING; more
    distinct images (by sha256) than preflight.max_images, IMAGE_LIMIT_EXCEEDED. Then each
    attachment a picture uses in a read format, one at a time in order of first use: read and
    verified like the main file (platform, integrity), ATTACHMENT_UNREADABLE when
    its bytes are not its media type's format or raise anything while decoding, PIXEL_LIMIT_EXCEEDED
    over preflight.max_image_pixels (metadata limit, actual when Pillow reads the size, line), both
    with source_facts path; then registered. Source failures are source, source, not retryable.
    Logs one line: document_uid, counts, limitation codes.
    """
    method = runtime.profile.methods[markdown_parse.ID]
    plan = input.plan
    files = [[f.path, f.sha256, f.media_type] for f in (plan.main, *plan.attachments)]
    key = method.reuse_key(input.document_uid, [plan.main.sha256, sha256(canonical_json(files))])
    prefix = item_prefix(input.document_uid, key)
    if existing := await registered(ports.store, f"{prefix}/parse.json"):
        return existing
    document = await in_thread(markdown_parse.parse, await read_source(ports.store, plan.main))
    declared = [
        {"path": a.path, "sha256": a.sha256, "size": a.size, "media_type": a.media_type}
        for a in plan.attachments
    ]
    used, limitations = await in_thread(markdown_parse.match, document, plan.main.path, declared)
    limits = runtime.settings["preflight"]
    check_limit("IMAGE_LIMIT_EXCEEDED", len({a["sha256"] for a in used}), limits["max_images"])

    attachments = {a.path: a for a in plan.attachments}
    refs: dict[str, str] = {}
    for entry in used:  # one attachment in memory at a time
        attachment = attachments[entry["path"]]
        data = await read_source(ports.store, attachment)
        await in_thread(
            _check_image, data, entry["media_type"], limits["max_image_pixels"],
            str(entry["line"]), attachment.path,
        )  # fmt: skip
        attachment_key = method.reuse_key(input.document_uid, [attachment.sha256, entry["ext"]])
        name = f"attachments/{attachment.sha256}.{entry['ext']}"
        refs[attachment.path] = f"{item_prefix(input.document_uid, attachment_key)}/{name}"
        await ports.store.put_if_absent(refs[attachment.path], data)

    main = {"ref": plan.main.key, "sha256": plan.main.sha256}
    record, summary_input = await in_thread(
        markdown_parse.record, document, main, used, refs, limitations,
        f"{prefix}/summary-input.json",
    )  # fmt: skip
    result = await register_item(
        ports.store, prefix, "parse.json", record, {"summary-input.json": summary_input}
    )
    log.info(
        "parsed %s: blocks %d, pictures %d, images %d, omitted %d, limitations %s",
        input.document_uid, len(document["blocks"]),
        sum(block["kind"] == "picture" for block in document["blocks"]), len(set(refs.values())),
        len(document["omitted"]), ",".join(entry["code"] for entry in limitations) or "none",
    )  # fmt: skip
    return result


async def run_inventory(
    input: MarkdownInventoryInput, ports: Ports, runtime: Runtime
) -> InventoryRef:
    """Register documents/{document_uid}/items/{key}/inventory.json, key = sha256 of the compact
    JSON [profile id, parse digest, [[method ref, module digest] of each method with inventory
    items, in profile order]]. Write-once; reused=True when it already existed.

    Items are grouped by method in profile order. An item-scope method (its TARGET is
    ("pictures", None)) has one item per entry of parse.json's images: {"item_id": "<method
    id>:<first picture ref>", "method", "target_ref": the first picture ref, "target_refs":
    every picture ref of the image, "input_refs"}; no page or bbox. A document-scope method has
    one DocumentItem as in the paper-pdf inventory. input_refs follow the package's INPUTS:
    "picture_image" is the registered attachment, "assembly" the summary input.
    """
    profile = runtime.profile.id
    methods = [m for m in runtime.profile.methods.values() if m.scope]
    identities = [[m.ref, m.module_digest] for m in methods]
    key = sha256(canonical_json([profile, input.parse.digest, identities]))
    ref = f"{item_prefix(input.document_uid, key)}/inventory.json"
    if existing := await registered(ports.store, ref):
        body = json.loads(await ports.store.get(existing.ref))
        return InventoryRef(existing.ref, existing.digest, True, len(body["items"]))

    parsed = await in_thread(json.loads, await ports.store.get(input.parse.ref))

    def source(kind: str, image: dict[str, Any] | None) -> dict[str, str]:
        if kind == "picture_image" and image is not None:
            return {"ref": image["ref"], "sha256": image["sha256"]}
        if kind == "assembly" and image is None:
            return parsed["summary_input"]
        raise ValueError(f"Unknown input kind {kind}")

    items: list[dict[str, Any]] = []
    for method in methods:
        if method.scope == "document":
            items.append(
                {
                    "item_id": f"{method.id}:#",
                    "method": method.id,
                    "target_ref": "#",
                    "document_uid": input.document_uid,
                    "input_refs": [source(kind, None) for kind in method.package.INPUTS],
                }
            )
            continue
        if method.package.TARGET != ("pictures", None):
            raise ValueError(f"Unknown target {method.package.TARGET}")
        for image in parsed["images"]:
            first = image["pictures"][0]
            items.append(
                {
                    "item_id": f"{method.id}:{first}",
                    "method": method.id,
                    "target_ref": first,
                    "target_refs": image["pictures"],
                    "input_refs": [source(kind, image) for kind in method.package.INPUTS],
                }
            )
    data = canonical_json(
        {
            "schema": "markdown-inventory/v1",
            "profile": profile,
            "parse_ref": input.parse.ref,
            "parse_digest": input.parse.digest,
            "items": items,
        }
    )
    result = await register(ports.store, ref, data)
    count = len(items)
    if result.reused:
        count = len(json.loads(await ports.store.get(result.ref))["items"])
    return InventoryRef(result.ref, result.digest, result.reused, count)
