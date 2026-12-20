"""prepare: validate the start input, read and verify the source, preflight, freeze the plan."""

import json
from contextlib import closing
from dataclasses import asdict
from typing import Any

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw
from docling.utils.locks import pypdfium2_lock

from kp_canonicalization.identity import canonical_json
from kp_canonicalization.methods.docling_parse import IMAGES_SCALE
from kp_canonicalization.ports.object_store import ObjectNotFound
from kp_canonicalization.stages import (
    Plan,
    Ports,
    PrepareInput,
    ProcessingFailure,
    Runtime,
    check_limit,
    custody_keys,
    in_thread,
    sha256,
)


def _main_file(start: Any, custody_bucket: str) -> tuple[str, dict[str, Any]]:
    """The main file's object key and entry; raises INVALID_START_INPUT unless it is
    application/pdf."""
    keys = custody_keys(start, custody_bucket)
    ((key, file),) = [
        (k, f) for k, f in zip(keys, start["files"], strict=True) if f["role"] == "main"
    ]
    if file["media_type"] != "application/pdf":
        raise ProcessingFailure(
            "platform", "configuration", "INVALID_START_INPUT", "Invalid workflow start input"
        )
    return key, file


def _preflight(data: bytes, limits: dict[str, Any]) -> tuple[int, list[int]]:
    try:
        with pypdfium2_lock, pdfium.PdfDocument(data) as document:
            count = len(document)
            if count == 0:
                raise ProcessingFailure("source", "source", "CORRUPT_PDF", "PDF has no pages")
            check_limit("PAGE_LIMIT_EXCEEDED", count, limits["max_pages"])
            no_text = []
            for index in range(count):
                with closing(document[index]) as page:
                    width, height = page.get_size()
                    pixels = width * height * IMAGES_SCALE**2  # as rendered, not in points
                    check_limit(
                        "PIXEL_LIMIT_EXCEEDED",
                        pixels,
                        limits["max_page_pixels"],
                        page=str(index + 1),
                    )
                    with closing(page.get_textpage()) as text:
                        if text.count_chars() == 0:
                            no_text.append(index + 1)
            return count, no_text
    except pdfium.PdfiumError as exc:
        reason, message = (
            ("PASSWORD_REQUIRED", "PDF needs a password")
            if exc.err_code == pdfium_raw.FPDF_ERR_PASSWORD
            else ("CORRUPT_PDF", "PDF cannot be opened or read")
        )
        raise ProcessingFailure("source", "source", reason, message) from exc


async def run(input: PrepareInput, ports: Ports, runtime: Runtime) -> Plan:
    """Checks, in this order, raising ProcessingFailure (cause, category, reason) on the first
    that fails:

    1. custody_keys(start), and the main file's media_type is application/pdf
       -> platform, configuration, INVALID_START_INPUT.
    2. adopted_version equals runtime.profile.id
       -> platform, integrity, ADOPTED_VERSION_MISMATCH.
    3. The main file's declared size is at most the setting preflight.max_bytes
       -> source, source, SIZE_LIMIT_EXCEEDED.
    4. The main file's object exists -> else platform, integrity, SOURCE_NOT_FOUND; its bytes
       match the declared sha256 and size -> else platform, integrity, SOURCE_DIGEST_MISMATCH.
    5. The PDF opens without a password -> else source, source, PASSWORD_REQUIRED; it opens
       at all and has at least one page -> else source, source, CORRUPT_PDF.
    6. Page count at most preflight.max_pages -> else source, source, PAGE_LIMIT_EXCEEDED.
    7. Every page, rendered at the parser's images scale (points x IMAGES_SCALE squared), has
       at most preflight.max_page_pixels -> else source, source, PIXEL_LIMIT_EXCEEDED.

    Attachments are not read: the workflow processes the main file only.
    Source failures are not retryable; metadata carries "limit" and "actual" for 3, 6 and 7,
    and "page" (1-based) for 7.
    On success, splits the pages into groups of parse_group_pages (a setting), lists the pages
    whose text layer has no characters, copies the worker's settings, writes the plan
    as JSON to requests/{request_id}/attempts/{run_id}/plan.json (write-once) and returns it.
    """
    start = input.start
    key, file = _main_file(start, runtime.custody_bucket)
    if start["adopted_version"] != runtime.profile.id:
        raise ProcessingFailure(
            "platform",
            "integrity",
            "ADOPTED_VERSION_MISMATCH",
            "Adopted profile differs from worker",
        )
    limits = runtime.settings["preflight"]
    check_limit("SIZE_LIMIT_EXCEEDED", file["size"], limits["max_bytes"])
    try:
        data = await ports.store.get(key)
    except ObjectNotFound as exc:
        raise ProcessingFailure(
            "platform", "integrity", "SOURCE_NOT_FOUND", "Source object is absent"
        ) from exc
    if sha256(data) != file["sha256"] or len(data) != file["size"]:
        raise ProcessingFailure(
            "platform",
            "integrity",
            "SOURCE_DIGEST_MISMATCH",
            "Source bytes differ from declaration",
        )
    count, no_text = await in_thread(_preflight, data, limits)
    group_size = runtime.settings["parse_group_pages"]
    plan = Plan(
        source_key=key,
        source_sha256=file["sha256"],
        page_count=count,
        groups=[
            [first, min(first + group_size - 1, count)] for first in range(1, count + 1, group_size)
        ],
        no_text_layer_pages=no_text,
        runtime=runtime.settings,
        check=runtime.profile.quality_check is not None,
        ref=f"requests/{start['request_id']}/attempts/{input.run_id}/plan.json",
    )
    encoded = canonical_json(asdict(plan))
    if not await ports.store.put_if_absent(plan.ref, encoded):
        return Plan(**json.loads(await ports.store.get(plan.ref)))
    return plan
