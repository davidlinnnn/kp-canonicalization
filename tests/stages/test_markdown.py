"""#348: the Markdown stages before enrichment (prepare, parse, inventory) at their run functions,
with the real markdown-parse method and Pillow; Markdown profile design §4, §8, content spec
§3.2 `source_target`. The profile is built here: markdown@1 is #350's."""

import dataclasses
import hashlib
import io
import json
import logging
import subprocess
import sys
import traceback
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from temporalio.exceptions import ApplicationError
from temporalio.testing import ActivityEnvironment

from kp_canonicalization.identity import module_digest
from kp_canonicalization.methods import (
    document_summary,
    markdown_parse,
    picture_ocr,
    standalone_picture_interpretation,
)
from kp_canonicalization.ports.inference import FakeInference, completion
from kp_canonicalization.profile import Method, ProcessingProfile
from kp_canonicalization.settings import load_settings
from kp_canonicalization.stages import (
    EnrichInput,
    Ports,
    PrepareInput,
    ProcessingFailure,
    Runtime,
    enrich_local,
    enrich_vlm,
    error_block,
    markdown,
)
from tests.dev_settings import dev_settings

LIMITS = {"max_bytes": 1_000_000, "max_images": 100, "max_image_pixels": 20_000_000}


def method(package: Any, components: tuple[str, ...] = ()) -> Method:
    return Method(
        id=package.ID,
        version=package.VERSION,
        components=components,
        module_digest=module_digest(Path(package.__file__).parent),
        package=package,
    )


@pytest.fixture
def md_runtime() -> Runtime:
    methods = [
        method(markdown_parse, ("markdown-it-py@4.3.0", "mdit-py-plugins@0.7.0")),
        method(picture_ocr, ("rapidocr-ppocrv6-small",)),
        method(standalone_picture_interpretation, ("vlm",)),
        method(document_summary, ("summary",)),
    ]
    profile = ProcessingProfile(
        id="markdown@1",
        status_rule="v1",
        methods={m.id: m for m in methods},
        queues=("orchestration", "inference", "vlm", "summary"),
    )
    settings = {**dev_settings("markdown"), "preflight": LIMITS}
    return Runtime(profile=profile, custody_bucket="kp-dev", build_id="test-r1", settings=settings)


def limited(runtime: Runtime, **limits: int) -> Runtime:
    preflight = {**runtime.settings["preflight"], **limits}
    return dataclasses.replace(runtime, settings={**runtime.settings, "preflight": preflight})


def image(fmt: str = "PNG", size: tuple[int, int] = (8, 8), color: str = "red") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, fmt)
    return buffer.getvalue()


PNG = image()


async def custody(ports: Ports, path: str, data: bytes, role: str, media_type: str) -> dict:
    sha = hashlib.sha256(data).hexdigest()
    await ports.store.put_if_absent(f"custody/{sha}", data)
    return {
        "path": path,
        "role": role,
        "custody_ref": f"s3://kp-dev/custody/{sha}",
        "sha256": sha,
        "size": len(data),
        "media_type": media_type,
    }


async def start_input(
    ports: Ports,
    main: bytes | str,
    attachments: dict[str, tuple[bytes, str]] | None = None,
    main_path: str = "doc.md",
) -> dict:
    data = main.encode() if isinstance(main, str) else main
    files = [await custody(ports, main_path, data, "main", "text/markdown")]
    for path, (body, media_type) in (attachments or {}).items():
        files.append(await custody(ports, path, body, "attachment", media_type))
    return {
        "request_id": "req_1",
        "document_uid": "doc_1",
        "source_revision_id": "srv_1",
        "files": files,
        "adopted_version": "markdown@1",
        "adoption_sequence": 1,
        "initiator": "source",
        "priority": "normal",
        "trace_id": "4bf92f3577b34da6",
    }


async def parsed(ports, runtime, main, attachments=None, main_path="doc.md"):
    """prepare then parse; the registered parse.json as data."""
    start = await start_input(ports, main, attachments, main_path)
    plan = await markdown.run_prepare(PrepareInput(start, "run_1"), ports, runtime)
    result = await markdown.run_parse(markdown.ParseInput("doc_1", plan), ports, runtime)
    return result, json.loads(await ports.store.get(result.ref))


async def failure(coroutine) -> ProcessingFailure:
    with pytest.raises(ProcessingFailure) as caught:
        await coroutine
    return caught.value


def is_source_rejection(err: ProcessingFailure, reason: str) -> bool:
    """The error block admission reads: cause source (a rejection), not retryable."""
    block = error_block(err.details(), "2026-12-05T00:00:00Z", "sup_1")
    return (block["reason"], block["retryable"], block["metadata"]["cause"]) == (
        reason, False, "source",
    )  # fmt: skip


# --- prepare --------------------------------------------------------------------------------


async def test_prepare_plans_the_main_file_and_its_attachments(ports, md_runtime):
    start = await start_input(ports, "# T\n", {"img/a.png": (PNG, "image/png")}, "docs/t.md")

    plan = await markdown.run_prepare(PrepareInput(start, "run_1"), ports, md_runtime)

    main, attachment = start["files"]
    assert plan.main == markdown.SourceFile(
        "docs/t.md", f"custody/{main['sha256']}", main["sha256"], main["size"], "text/markdown"
    )
    assert plan.attachments == [
        markdown.SourceFile(
            "img/a.png",
            f"custody/{attachment['sha256']}",
            attachment["sha256"],
            len(PNG),
            "image/png",
        )  # fmt: skip
    ]
    assert plan.runtime == md_runtime.settings


@pytest.mark.parametrize("main", ["# Caf\u00e9\n".encode("latin-1"), "# T\n".encode("utf-16")])
async def test_a_main_file_that_is_not_utf8_is_rejected(ports, md_runtime, main):
    start = await start_input(ports, main)

    err = await failure(markdown.run_prepare(PrepareInput(start, "r"), ports, md_runtime))

    assert is_source_rejection(err, "ENCODING_UNSUPPORTED")


async def test_a_leading_bom_and_an_empty_main_file_are_accepted(ports, md_runtime):
    for main in (b"\xef\xbb\xbf# Title\n", b""):
        start = await start_input(ports, main)
        await markdown.run_prepare(PrepareInput(start, "r"), ports, md_runtime)


async def test_a_main_file_over_the_size_limit_is_rejected(ports, md_runtime):
    start = await start_input(ports, "x" * 101)

    runtime = limited(md_runtime, max_bytes=100)
    err = await failure(markdown.run_prepare(PrepareInput(start, "r"), ports, runtime))

    assert is_source_rejection(err, "SIZE_LIMIT_EXCEEDED")
    assert err.metadata == {"limit": "100", "actual": "101"}


async def test_the_markdown_defaults_take_a_main_file_of_5_mib_and_not_one_byte_more(
    ports, md_runtime
):
    runtime = limited(md_runtime, **load_settings("markdown")["preflight"])
    limit = 5 * 2**20  # #402: 5 MB counted as the platform API's 50 MB is, in 2^20 bytes
    at_limit = await start_input(ports, b"a" * limit)
    over = await start_input(ports, b"a" * (limit + 1))

    await markdown.run_prepare(PrepareInput(at_limit, "r"), ports, runtime)
    err = await failure(markdown.run_prepare(PrepareInput(over, "r"), ports, runtime))

    assert is_source_rejection(err, "SIZE_LIMIT_EXCEEDED")
    assert err.metadata == {"limit": str(limit), "actual": str(limit + 1)}


async def test_a_start_input_without_a_markdown_main_file_is_a_platform_failure(ports, md_runtime):
    start = await start_input(ports, "# T\n", {"b.md": (b"x", "text/markdown")})
    start["files"][1]["role"] = "main"
    pdf = await start_input(ports, "# T\n")
    pdf["files"][0]["media_type"] = "application/pdf"

    for bad in (start, pdf):
        err = await failure(markdown.run_prepare(PrepareInput(bad, "r"), ports, md_runtime))
        assert (err.cause, err.reason) == ("platform", "INVALID_START_INPUT")


async def test_main_bytes_that_differ_from_the_declaration_are_a_platform_failure(
    ports, md_runtime
):
    start = await start_input(ports, "# T\n")
    start["files"][0]["sha256"] = "0" * 64

    err = await failure(markdown.run_prepare(PrepareInput(start, "r"), ports, md_runtime))

    assert (err.cause, err.category, err.reason) == (
        "platform", "integrity", "SOURCE_DIGEST_MISMATCH",
    )  # fmt: skip


# --- parse: source failures -----------------------------------------------------------------


async def test_a_target_matching_no_attachment_fails_with_the_target_and_line(ports, md_runtime):
    err = await failure(parsed(ports, md_runtime, "# T\n\ntext\n\n![x](img/gone.png)\n"))

    assert is_source_rejection(err, "ATTACHMENT_MISSING")
    assert err.details()["metadata"] == {"line": "5", "target": "img/gone.png"}
    assert "img/gone.png" not in str(err)
    assert "img/gone.png" not in json.dumps(err.metadata)  # metadata is logged


@pytest.mark.parametrize(
    "body",
    [PNG[:40], image("BMP")],  # truncated; a BMP declared as PNG (#347's handoff)
    ids=["truncated", "format-differs-from-declared"],
)
async def test_an_attachment_in_a_read_format_that_does_not_decode_is_unreadable(
    ports, md_runtime, body
):
    err = await failure(parsed(ports, md_runtime, "![](a.png)\n", {"a.png": (body, "image/png")}))

    assert is_source_rejection(err, "ATTACHMENT_UNREADABLE")
    assert err.details()["metadata"] == {"line": "1", "path": "a.png"}


async def test_more_distinct_images_than_the_limit_are_rejected(ports, md_runtime):
    attachments = {"a.png": (PNG, "image/png"), "b.png": (image(color="blue"), "image/png")}

    runtime = limited(md_runtime, max_images=1)
    err = await failure(parsed(ports, runtime, "![](a.png)\n![](b.png)\n", attachments))

    assert is_source_rejection(err, "IMAGE_LIMIT_EXCEEDED")
    assert err.metadata == {"limit": "1", "actual": "2"}


async def test_the_same_image_used_twice_counts_once_against_the_limit(ports, md_runtime):
    runtime = limited(md_runtime, max_images=1)
    await parsed(ports, runtime, "![](a.png)\n![](./a.png)\n", {"a.png": (PNG, "image/png")})


async def test_an_image_over_the_pixel_limit_is_rejected(ports, md_runtime):
    big = image(size=(20, 10))

    runtime = limited(md_runtime, max_image_pixels=199)
    err = await failure(parsed(ports, runtime, "\n![](a.png)\n", {"a.png": (big, "image/png")}))

    assert is_source_rejection(err, "PIXEL_LIMIT_EXCEEDED")
    assert err.metadata == {"limit": "199", "actual": "200", "line": "2"}
    assert err.details()["metadata"]["path"] == "a.png"


def png_with_a_zero_chunk_length() -> bytes:
    """#440 row 5: a PNG whose IDAT chunk's length reads 0, on which Pillow raises SyntaxError."""
    data = bytearray(PNG)
    assert data[33:41] == b"\0\0\0\x12IDAT"
    data[36] = 0
    return bytes(data)


async def test_row_5_any_exception_while_decoding_an_attachment_is_unreadable(ports, md_runtime):
    attachments = {"a.png": (png_with_a_zero_chunk_length(), "image/png")}

    err = await failure(parsed(ports, md_runtime, "![](a.png)\n", attachments))

    assert is_source_rejection(err, "ATTACHMENT_UNREADABLE")
    assert err.details()["metadata"] == {"line": "1", "path": "a.png"}


async def test_a_worker_out_of_memory_while_decoding_is_no_source_rejection(
    ports, md_runtime, monkeypatch
):
    def starved(*args, **kwargs):
        raise MemoryError

    monkeypatch.setattr(Image, "open", starved)
    attachments = {"a.png": (PNG, "image/png")}

    with pytest.raises(MemoryError):
        await parsed(ports, md_runtime, "![](a.png)\n", attachments)


async def test_row_7_two_paths_with_equal_bytes_count_once_against_the_image_limit(
    ports, md_runtime
):
    attachments = {"a.png": (PNG, "image/png"), "b/a.png": (PNG, "image/png")}

    runtime = limited(md_runtime, max_images=1)
    _, document = await parsed(ports, runtime, "![](a.png)\n![](b/a.png)\n", attachments)

    assert len(document["images"]) == 1


async def test_row_8_a_long_target_reaches_the_source_cut_to_200_characters(ports, md_runtime):
    target = "a" * 3_000_000

    runtime = limited(md_runtime, max_bytes=4_000_000)
    err = await failure(parsed(ports, runtime, f"![]({target})\n"))

    assert is_source_rejection(err, "ATTACHMENT_MISSING")
    assert err.details()["metadata"] == {"line": "1", "target": "a" * 200}


async def test_row_9_media_types_are_matched_in_any_letter_case(ports, md_runtime):
    start = await start_input(ports, "![](a.png)\n", {"a.png": (PNG, "Image/PNG")})
    start["files"][0]["media_type"] = "Text/Markdown"
    plan = await markdown.run_prepare(PrepareInput(start, "run_1"), ports, md_runtime)
    result = await markdown.run_parse(markdown.ParseInput("doc_1", plan), ports, md_runtime)

    (registered,) = json.loads(await ports.store.get(result.ref))["images"]
    assert registered["media_type"] == "image/png"
    assert registered["ref"].endswith(".png")


async def test_a_nesting_too_deep_fails_the_parse_stage_as_a_source_rejection(ports, md_runtime):
    err = await failure(parsed(ports, md_runtime, "> " * 101 + "x\n"))

    assert is_source_rejection(err, "NESTING_LIMIT_EXCEEDED")
    assert err.metadata == {"limit": "100", "line": "1"}


# --- parse: the stage writes what markdown-parse decides (#440) ------------------------------


async def test_the_parse_record_and_the_summary_input_are_markdown_parses_output(ports, md_runtime):
    main = "# T\n\n![a](img/a.png) and ![r](https://x/r.png)\n\n![d](d.svg)\n"
    attachments = {"img/a.png": (PNG, "image/png"), "d.svg": (b"<svg/>", "image/svg+xml")}
    result, stored = await parsed(ports, md_runtime, main, attachments)

    document = markdown_parse.parse(main.encode())
    declared = (await start_input(ports, main, attachments))["files"][1:]
    keys = ("path", "sha256", "size", "media_type")
    files = [{key: f[key] for key in keys} for f in declared]
    used, limitations = markdown_parse.match(document, "doc.md", files)
    refs = {image["path"]: stored["images"][0]["ref"] for image in used}
    record, summary_input = markdown_parse.record(
        document, stored["main"], used, refs, limitations, stored["summary_input"]["ref"]
    )

    assert await ports.store.get(result.ref) == record
    assert await ports.store.get(stored["summary_input"]["ref"]) == summary_input


def test_a_change_to_markdown_parse_changes_its_reuse_key(tmp_path):
    package = Path(markdown_parse.__file__).parent
    copy = tmp_path / "markdown_parse"
    copy.mkdir()
    source = (package / "__init__.py").read_text()
    (copy / "__init__.py").write_text(source.replace("TARGET_MAX = 200", "TARGET_MAX = 201"))

    def key(digest: str) -> str:
        return dataclasses.replace(method(markdown_parse), module_digest=digest).reuse_key(
            "doc_1", ["0" * 64]
        )

    assert key(module_digest(copy)) != key(module_digest(package))


# --- parse: matching a target to an attachment ----------------------------------------------

MATCHING = [
    # (main path, image target as written, attachment path, matches)
    ("docs/guide.md", "img/a.png", "docs/img/a.png", True),
    ("./docs/guide.md", "img/a.png", "docs/img/a.png", True),  # the main path's . dropped
    ("docs/guide.md", "../a.png", "a.png", True),
    ("docs/guide.md", "/a.png", "a.png", True),
    ("docs/guide.md", "/img/a.png", "docs/img/a.png", False),
    ("doc.md", "<my img.png>", "my img.png", True),
    ("doc.md", "my%20img.png", "my img.png", True),
    ("doc.md", "A.png", "a.png", False),
    ("doc.md", "./a.png", "a.png", True),
    ("doc.md", "../a.png", "a.png", False),  # climbs above the root
    ("docs/guide.md", "../../docs/a.png", "docs/a.png", False),
    ("doc.md", "a.png?v=2", "a.png", False),
    ("doc.md", "a.png#top", "a.png", False),
    ("doc.md", "img\\a.png", "img\\a.png", True),  # a backslash is no separator
    ("doc.md", "img\\a.png", "img/a.png", False),
    ("doc.md", "%FF.png", "\ufffd.png", False),  # does not decode as UTF-8
    ("doc.md", "img/a.png", "img/./a.png", True),  # the attachment's . segments dropped
]


@pytest.mark.parametrize(("main_path", "target", "path", "matches"), MATCHING)
async def test_a_target_is_matched_to_an_attachment_path(
    ports, md_runtime, main_path, target, path, matches
):
    run = parsed(ports, md_runtime, f"![x]({target})\n", {path: (PNG, "image/png")}, main_path)

    if matches:
        _, document = await run
        assert [image["pictures"] for image in document["images"]] == [["#/pictures/0"]]
    else:
        assert is_source_rejection(await failure(run), "ATTACHMENT_MISSING")


async def test_an_empty_target_is_missing(ports, md_runtime):
    err = await failure(parsed(ports, md_runtime, "![x]()\n", {"a.png": (PNG, "image/png")}))

    assert is_source_rejection(err, "ATTACHMENT_MISSING")
    assert err.details()["metadata"] == {"line": "1", "target": ""}


@pytest.mark.parametrize(
    "target",
    [
        "//host/a.png",
        "C:/a.png",
        "https://example.com/a.png",
        "data:image/png;base64,AA==",
        "javascript:alert(1)",
    ],  # fmt: skip
)
async def test_a_url_target_is_not_captured_and_not_a_failure(ports, md_runtime, target):
    _, document = await parsed(ports, md_runtime, f"\n![x]({target})\n", {})

    assert document["images"] == []
    assert document["limitations"] == [{"code": "REMOTE_IMAGE_NOT_CAPTURED", "detail": "lines 2"}]


# --- parse: registration --------------------------------------------------------------------


async def test_one_image_used_twice_is_registered_once_and_listed_once_per_method(
    ports, md_runtime
):
    main = "# T\n\n![a](img/a.png)\n\n![b](./img/./a.png)\n"

    result, document = await parsed(ports, md_runtime, main, {"img/a.png": (PNG, "image/png")})

    sha = hashlib.sha256(PNG).hexdigest()
    (registered,) = document["images"]
    assert registered["pictures"] == ["#/pictures/0", "#/pictures/1"]
    assert registered["ref"].startswith("documents/doc_1/items/")
    assert registered["ref"].endswith(f"/attachments/{sha}.png")
    assert {k: registered[k] for k in ("sha256", "size", "media_type")} == {
        "sha256": sha, "size": len(PNG), "media_type": "image/png",
    }  # fmt: skip
    assert await ports.store.get(registered["ref"]) == PNG
    stored = [key for key in ports.store.objects if "/attachments/" in key]
    assert stored == [registered["ref"]]

    inventory = await markdown.run_inventory(
        markdown.MarkdownInventoryInput("doc_1", result), ports, md_runtime
    )
    items = json.loads(await ports.store.get(inventory.ref))["items"]
    pictures = [item for item in items if item["target_ref"] != "#"]
    assert [(item["method"], item["target_refs"]) for item in pictures] == [
        ("picture-ocr", ["#/pictures/0", "#/pictures/1"]),
        ("standalone-picture-interpretation", ["#/pictures/0", "#/pictures/1"]),
    ]
    for item in pictures:
        assert item["input_refs"] == [{"ref": registered["ref"], "sha256": sha}]
        assert item["item_id"] == f"{item['method']}:#/pictures/0"
    assert inventory.items == 3


async def test_attachments_with_equal_bytes_are_one_image(ports, md_runtime):
    attachments = {"a.png": (PNG, "image/png"), "copy/a.png": (PNG, "image/png")}

    _, document = await parsed(ports, md_runtime, "![](copy/a.png)\n![](a.png)\n", attachments)

    assert [image["pictures"] for image in document["images"]] == [["#/pictures/0", "#/pictures/1"]]


async def test_an_svg_attachment_and_a_url_are_left_to_the_limitations(ports, md_runtime):
    main = "# T\n\n![d](d.svg)\n\n![r](https://example.com/r.png)\n\n<img src='x.png'>\n"
    svg = b"<svg xmlns='http://www.w3.org/2000/svg'/>"

    result, document = await parsed(ports, md_runtime, main, {"d.svg": (svg, "image/svg+xml")})

    assert document["images"] == []
    assert document["limitations"] == [
        {"code": "HTML_IMAGE_NOT_CAPTURED", "detail": "lines 7"},
        {"code": "REMOTE_IMAGE_NOT_CAPTURED", "detail": "lines 5"},
        {"code": "IMAGE_FORMAT_NOT_SUPPORTED", "detail": "lines 3"},
    ]
    assert not [key for key in ports.store.objects if "/attachments/" in key]
    inventory = await markdown.run_inventory(
        markdown.MarkdownInventoryInput("doc_1", result), ports, md_runtime
    )
    items = json.loads(await ports.store.get(inventory.ref))["items"]
    assert [item["method"] for item in items] == ["document-summary"]


async def test_an_attachment_no_image_uses_is_not_read(ports, md_runtime):
    _, document = await parsed(ports, md_runtime, "[link](a.png)\n", {"a.png": (b"x", "image/png")})

    assert document["images"] == []


async def test_a_rerun_reuses_the_registered_items_without_writing(ports, md_runtime, monkeypatch):
    main, attachments = "![a](a.png)\n", {"a.png": (PNG, "image/png")}
    first, _ = await parsed(ports, md_runtime, main, attachments)
    writes = []
    put = ports.store.put_if_absent

    async def counting(key, data):
        writes.append(key)
        return await put(key, data)

    monkeypatch.setattr(ports.store, "put_if_absent", counting)
    second, _ = await parsed(ports, md_runtime, main, attachments)

    assert (second.ref, second.digest, second.reused) == (first.ref, first.digest, True)
    assert [key for key in writes if key.startswith("documents/")] == []


async def test_a_new_main_file_reuses_the_registered_attachment(ports, md_runtime):
    attachments = {"a.png": (PNG, "image/png")}
    _, before = await parsed(ports, md_runtime, "![a](a.png)\n", attachments)
    _, after = await parsed(ports, md_runtime, "# New\n\n![a](a.png)\n", attachments)

    assert before["images"][0]["ref"] == after["images"][0]["ref"]


# --- the summary's input --------------------------------------------------------------------

SUMMARY_MAIN = """\
Intro before any heading.

# Title

Body *text* here.

- one
- two
  - nested

```sh
code
```

| a | b |
|---|---|
| 1 | 2 |

## Second

![p](https://example.com/p.png)

Last paragraph.
"""


async def test_the_summary_input_gives_sections_named_by_heading_refs(ports, md_runtime):
    result, document = await parsed(ports, md_runtime, SUMMARY_MAIN)

    inventory = await markdown.run_inventory(
        markdown.MarkdownInventoryInput("doc_1", result), ports, md_runtime
    )
    (item,) = json.loads(await ports.store.get(inventory.ref))["items"]
    (summary_ref,) = item["input_refs"]
    summary_input = await ports.store.get(summary_ref["ref"])
    assert hashlib.sha256(summary_input).hexdigest() == summary_ref["sha256"]
    sections = document_summary.sections(item, [summary_input])

    blocks = document["document"]["blocks"]
    headings = {b["ref"] for b in blocks if b["kind"] in ("title", "section_header")}
    listed = sections["sections"] + sections["skipped"] + sections.get("merged", [])
    ids = [s["section_id"] for s in listed]
    assert sorted(ids) == sorted(["#/body", "#/texts/1", "#/texts/7"])
    # "## Second" is under its minimum, so it joins "# Title" (#373)
    assert [(m["section_id"], m["into"]) for m in sections["merged"]] == [
        ("#/texts/7", "#/texts/1")
    ]
    assert set(ids) <= headings | {"#/body"}
    texts = json.loads(summary_input)["document"]["texts"]
    assert [(t["self_ref"], t["text"]) for t in texts] == [
        (b["ref"], b["text"]) for b in blocks if b["ref"].startswith("#/texts/")
    ]
    assert sections["title"] == "Title"


# --- logs -----------------------------------------------------------------------------------


def chain(exc: BaseException) -> str:
    return "".join(traceback.format_exception(exc))


@pytest.mark.parametrize(
    ("main", "attachments", "secret"),
    [
        ("![x](secret/gone.png)\n", {}, "secret/gone.png"),
        ("![x](secret.png)\n", {"secret.png": (PNG[:40], "image/png")}, "secret.png"),
    ],
    ids=["missing", "unreadable"],
)
async def test_a_file_name_reaches_the_error_block_but_no_log_or_exception_text(
    ports, md_runtime, caplog, main, attachments, secret
):
    from kp_canonicalization.markdown_worker import Orchestration  # logs a failure

    start = await start_input(ports, main, attachments)
    plan = await markdown.run_prepare(PrepareInput(start, "run_1"), ports, md_runtime)
    activities = Orchestration(ports, md_runtime)

    with pytest.raises(ApplicationError) as caught, caplog.at_level(logging.DEBUG):
        await ActivityEnvironment().run(
            activities._run, markdown.run_parse, markdown.ParseInput("doc_1", plan)
        )

    assert "'line': '1'" in caplog.text  # control: the failure's metadata is logged
    assert secret not in caplog.text
    assert secret not in chain(caught.value)
    assert secret in caught.value.details[0]["metadata"].values()


async def test_parse_logs_one_line_of_ids_counts_and_limitation_codes(ports, md_runtime, caplog):
    main = "# T\n\n![a](a.png)\n\n![r](https://example.com/r.png)\n\n<!-- c -->\n"
    with caplog.at_level(logging.INFO, logger="kp_canonicalization.stages.markdown"):
        await parsed(ports, md_runtime, main, {"a.png": (PNG, "image/png")})

    (record,) = [r for r in caplog.records if r.name == "kp_canonicalization.stages.markdown"]
    assert record.getMessage() == (
        "parsed doc_1: blocks 3, pictures 2, images 1, omitted 1, "
        "limitations REMOTE_IMAGE_NOT_CAPTURED"
    )
    assert "a.png" not in caplog.text


# --- consumers and imports ------------------------------------------------------------------


async def test_the_enrichment_stages_run_the_inventory_items(ports, md_runtime, monkeypatch):
    answer = {"caption": "c", "description": "d", "figure_type": "photo", "chart_values": []}
    ports = dataclasses.replace(ports, vlm=FakeInference(lambda r: completion(json.dumps(answer))))
    monkeypatch.setattr(picture_ocr, "ocr", lambda png: [])
    result, _ = await parsed(ports, md_runtime, "![a](a.png)\n", {"a.png": (PNG, "image/png")})
    inventory = await markdown.run_inventory(
        markdown.MarkdownInventoryInput("doc_1", result), ports, md_runtime
    )
    enrich = EnrichInput("doc_1", inventory, "req_1", "run_1")

    local = await enrich_local.run(enrich, ports, md_runtime)
    vlm = await enrich_vlm.run(enrich, ports, md_runtime)

    outcomes = [json.loads(await ports.store.get(o.ref))["outcome"] for o in local + vlm]
    assert outcomes == ["no_text", "success"]


def loaded(module: str) -> set[str]:
    code = (
        f"import sys, {module}; print(' '.join(sorted({{m.split('.')[0] for m in sys.modules}})))"
    )
    return set(subprocess.run([sys.executable, "-c", code], check=True, capture_output=True,
                              text=True).stdout.split())  # fmt: skip


def test_the_markdown_stages_import_no_docling_torch_or_pdfium():
    assert (
        loaded("kp_canonicalization.stages.markdown") & {"docling", "torch", "pypdfium2"} == set()
    )
    assert "pypdfium2" in loaded("kp_canonicalization.stages.prepare")  # control
