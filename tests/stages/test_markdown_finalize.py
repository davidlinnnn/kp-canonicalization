"""#349: the Markdown finalize at its run function, over the real Markdown stages (#348) and
markdown-mapping (#346), with enrichment outcome records registered from stub MethodOutputs (no
model, no OCR inference). The profile is built here: markdown@1 is #350's."""

import dataclasses
import hashlib
import json
import platform
from pathlib import Path

import pytest
from prometheus_client import REGISTRY

from kp_canonicalization.methods import MethodOutput, markdown_mapping
from kp_canonicalization.methods.canonical_mapping import check_content, content_key
from kp_canonicalization.stages import (
    Ports,
    PrepareInput,
    ProcessingFailure,
    Runtime,
    enrichment_key,
    item_prefix,
    markdown,
    markdown_finalize,
    register_enrichment,
)
from tests.stages.test_markdown import (  # md_runtime: a fixture
    loaded,
    md_runtime,  # noqa: F401
    method,
    start_input,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "markdown-content"
RUNBOOK = (FIXTURE / "runbook.md").read_bytes()
REPORT_PNG = (FIXTURE / "assets" / "report.png").read_bytes()
SUMMARY = {
    "overview": [{"text": "Restore the store.", "evidence": [{"section_id": "#/body"}]}],
    "overview_text": "Restore the store.",
    "sections": [{"section_id": "#/body", "heading": "", "sentences": [{"text": "Restore."}]}],
}


@pytest.fixture
def fin_runtime(md_runtime: Runtime) -> Runtime:  # noqa: F811  the imported fixture
    """md_runtime with the mapper listed last."""
    profile = md_runtime.profile
    methods = {**profile.methods, markdown_mapping.ID: method(markdown_mapping)}
    profile = dataclasses.replace(profile, methods=methods)
    return dataclasses.replace(md_runtime, profile=profile)


def stub(method_id: str, failed: dict[str, str]) -> MethodOutput:
    """A successful output of the method, or outcome failed with failed[method_id]."""
    if method_id in failed:
        return MethodOutput(outcome="failed", reason=failed[method_id])
    if method_id == "picture-ocr":
        return MethodOutput(outcome="success", content="halted_at cursor")
    if method_id == "document-summary":
        return MethodOutput(outcome="success", content=SUMMARY)
    fields = {
        "caption": MethodOutput(outcome="success", content="Report fields"),
        "description": MethodOutput(outcome="success", content="A table of report fields."),
        "figure_type": MethodOutput(outcome="success", content="screenshot"),
        "chart_values": MethodOutput(outcome="no_text", content=""),
    }
    return MethodOutput(outcome="success", fields=fields)


async def processed(
    ports: Ports,
    runtime: Runtime,
    main: bytes = RUNBOOK,
    failed: dict[str, str] | None = None,
    outputs: dict[str, MethodOutput] | None = None,
) -> markdown_finalize.MarkdownFinalizeInput:
    """The real prepare, parse and inventory, then one registered outcome per inventory item:
    outputs[method id] when given, else stub()."""
    attachments = {"assets/report.png": (REPORT_PNG, "image/png")}
    start = await start_input(ports, main, attachments, "runbook.md")
    start["request_id"] = "req_" + "0" * 31 + "1"
    plan = await markdown.run_prepare(PrepareInput(start, "run_1"), ports, runtime)
    parse = await markdown.run_parse(markdown.ParseInput("doc_1", plan), ports, runtime)
    inventory = await markdown.run_inventory(
        markdown.MarkdownInventoryInput("doc_1", parse), ports, runtime
    )
    outcomes = []
    for item in json.loads(await ports.store.get(inventory.ref))["items"]:
        m = runtime.profile.methods[item["method"]]
        prefix = item_prefix("doc_1", enrichment_key("doc_1", item, m))
        output = (outputs or {}).get(m.id) or stub(m.id, failed or {})
        outcomes.append(await register_enrichment(ports.store, item["item_id"], m, prefix, output))
    return markdown_finalize.MarkdownFinalizeInput(start, inventory, outcomes)


def key_of(input: markdown_finalize.MarkdownFinalizeInput) -> str:
    return content_key("doc_1", input.start["request_id"])


async def stored(ports: Ports, key: str) -> dict:
    return json.loads(await ports.store.get(key))


async def test_the_runbook_finalizes_to_valid_content_a_complete_result_and_its_candidate(
    ports, fin_runtime
):
    input = await processed(ports, fin_runtime)

    done = await markdown_finalize.run(input, ports, fin_runtime)

    request_id = input.start["request_id"]
    assert done.ref == f"requests/{request_id}/result.json"
    body = await ports.store.get(key_of(input))
    assert done.candidate == {
        "ref": key_of(input),
        "sha256": hashlib.sha256(body).hexdigest(),
        "size": len(body),
    }
    content = json.loads(body)
    check_content(content)
    result = await stored(ports, done.ref)
    assert result["schema"] == "markdown-processing-result/v1"
    assert result["outcome"] == "complete"
    assert result["profile"]["runtime_identity"] == {
        "python": platform.python_version(),
        "build_id": "test-r1",
    }
    main, attachment = input.start["files"]
    assert result["request"]["files"] == [
        {k: f[k] for k in ("role", "custody_ref", "sha256", "size", "media_type")}
        for f in (main, attachment)
    ]
    inventory = await stored(ports, input.inventory.ref)
    parse = await stored(ports, inventory["parse_ref"])
    assert result["native"] == {"parse_ref": inventory["parse_ref"], "images": parse["images"]}
    zero = {"unverified": 0, "disputed": 0, "no_text": 0}
    assert result["inventory"] == {
        "ref": input.inventory.ref,
        "counts": {
            "picture-ocr": {**zero, "unverified": 1},
            "standalone-picture-interpretation": {**zero, "unverified": 3, "no_text": 1},
            "document-summary": {**zero, "unverified": 1},
        },
    }
    assert [e["item_id"] for e in result["enrichments"]] == [
        "picture-ocr:#/pictures/0",
        *(  # the record's key order: canonical JSON sorts keys
            f"standalone-picture-interpretation:#/pictures/0/{f}"
            for f in ("caption", "chart_values", "description", "figure_type")
        ),
        "document-summary:#",
    ]
    # The content's limitations are the document's, from the parse record; what the methods can
    # get wrong is spec §3.5's, in neither (#516).
    assert "limitations" not in result
    assert [(x["code"], x["scope"]) for x in content["limitations"]] == [
        ("REMOTE_IMAGE_NOT_CAPTURED", "document")
    ]
    # Tracing stays in the Processing Result, not in the content (#512).
    assert "runtime_identity" not in content["processing"]
    assert all("signals" in e and "digest" in e["method_ref"] for e in result["enrichments"])
    assert all(set(e["method_ref"]) == {"id", "version"} for e in content["enrichments"])
    assert not {"signals", "evidence_refs"} & {k for e in content["enrichments"] for k in e}


async def test_processing_methods_list_every_method_in_profile_order_digests_in_the_result(
    ports, fin_runtime
):
    done = await markdown_finalize.run(await processed(ports, fin_runtime), ports, fin_runtime)

    content = await stored(ports, done.candidate["ref"])
    methods = content["processing"]["methods"]
    assert [m["id"] for m in methods] == [
        "markdown-parse",
        "picture-ocr",
        "standalone-picture-interpretation",
        "document-summary",
        "markdown-mapping",
    ]
    assert all(set(m) == {"id", "version", "components"} for m in methods)
    digests = {m.id: m.module_digest for m in fin_runtime.profile.methods.values()}
    result = await stored(ports, done.ref)
    assert all(len(m["module_digest"]) == 64 for m in result["profile"]["methods"])
    assert {m["id"]: m["module_digest"] for m in result["profile"]["methods"]} == digests


def item_count(method: str, status: str, reason: str) -> float:
    labels = {"method": method, "status": status, "reason": reason}
    return REGISTRY.get_sample_value("kp_canonicalization_item_outcomes_total", labels) or 0.0


@pytest.mark.parametrize(
    ("failed", "retryable"),
    [
        ({"picture-ocr": "SERVICE_UNAVAILABLE", "document-summary": "SERVICE_UNAVAILABLE"}, True),
        ({"picture-ocr": "SERVICE_UNAVAILABLE", "document-summary": "SUMMARY_UNSUPPORTED"}, False),
    ],
)
async def test_a_failed_item_fails_the_request_with_no_content_object_and_no_result(
    ports, fin_runtime, failed, retryable
):
    input = await processed(ports, fin_runtime, failed=failed)
    before = item_count("picture-ocr@1", "failed", "SERVICE_UNAVAILABLE")

    with pytest.raises(ProcessingFailure) as caught:
        await markdown_finalize.run(input, ports, fin_runtime)

    err = caught.value
    assert (err.reason, err.retryable) == ("ENRICHMENT_INCOMPLETE", retryable)
    assert err.category == ("platform" if retryable else "method")
    assert err.metadata == {"failed": "2", "not_run": "0", "item_id": "picture-ocr:#/pictures/0"}
    assert await ports.store.head(key_of(input)) is None
    assert await ports.store.head(f"requests/{input.start['request_id']}/result.json") is None
    assert item_count("picture-ocr@1", "failed", "SERVICE_UNAVAILABLE") == before + 1


async def test_a_rerun_keeps_the_stored_content_object_and_reports_its_digest(ports, fin_runtime):
    input = await processed(ports, fin_runtime)
    first = await markdown_finalize.run(input, ports, fin_runtime)
    key = first.candidate["ref"]
    earlier = await ports.store.get(key) + b"\n"  # bytes an earlier build wrote
    ports.store.objects[key] = earlier

    again = await markdown_finalize.run(input, ports, fin_runtime)

    assert await ports.store.get(key) == earlier
    assert again.candidate == {"ref": key, "sha256": hashlib.sha256(earlier).hexdigest(),
                               "size": len(earlier)}  # fmt: skip


async def test_an_image_without_text_gives_a_no_text_ocr_item_and_the_request_completes(
    ports, fin_runtime
):
    no_text = {"picture-ocr": MethodOutput(outcome="no_text", content="")}
    done = await markdown_finalize.run(
        await processed(ports, fin_runtime, outputs=no_text), ports, fin_runtime
    )

    content = await stored(ports, done.candidate["ref"])
    (ocr,) = [e for e in content["enrichments"] if e["method_ref"]["id"] == "picture-ocr"]
    assert (ocr["content"], ocr["status"], ocr["status_reason"]) == ("", "unverified", "NO_TEXT")
    assert ocr["target_refs"] == ["#/pictures/0"]
    result = await stored(ports, done.ref)
    assert result["inventory"]["counts"]["picture-ocr"] == {
        "unverified": 0, "disputed": 0, "no_text": 1,
    }  # fmt: skip


async def test_an_empty_main_file_gives_no_blocks_and_a_no_text_summary(ports, fin_runtime):
    no_text = {"document-summary": MethodOutput(outcome="no_text", content="")}
    input = await processed(ports, fin_runtime, main=b"", outputs=no_text)

    done = await markdown_finalize.run(input, ports, fin_runtime)

    content = await stored(ports, done.candidate["ref"])
    assert content["blocks"] == []
    (summary,) = content["enrichments"]
    assert summary["method_ref"]["id"] == "document-summary"
    assert (summary["content"], summary["status_reason"]) == ("", "NO_TEXT")
    assert summary["target_refs"] == ["#"]
    assert (await stored(ports, done.ref))["outcome"] == "complete"


async def test_an_image_used_twice_is_one_item_that_targets_both_uses(ports, fin_runtime):
    main = b"# Twice\n\n![a](assets/report.png)\n\nText.\n\n![b](assets/report.png)\n"
    done = await markdown_finalize.run(
        await processed(ports, fin_runtime, main=main), ports, fin_runtime
    )

    result = await stored(ports, done.ref)
    ocr = result["enrichments"][0]
    assert ocr["item_id"] == "picture-ocr:#/pictures/0"
    assert ocr["target_refs"] == ["#/pictures/0", "#/pictures/1"]


async def test_an_item_without_its_outcome_record_is_an_integrity_failure(ports, fin_runtime):
    input = await processed(ports, fin_runtime)
    input = dataclasses.replace(input, outcomes=input.outcomes[1:])

    with pytest.raises(ProcessingFailure) as caught:
        await markdown_finalize.run(input, ports, fin_runtime)

    assert (caught.value.reason, caught.value.metadata) == (
        "OUTCOME_RECORD_MISSING", {"item_id": "picture-ocr:#/pictures/0"},
    )  # fmt: skip
    assert await ports.store.head(key_of(input)) is None


async def test_a_main_file_changed_in_custody_fails_before_the_content_is_written(
    ports, fin_runtime
):
    input = await processed(ports, fin_runtime)
    main = input.start["files"][0]
    ports.store.objects[main["custody_ref"].removeprefix("s3://kp-dev/")] = b"# changed\n"

    with pytest.raises(ProcessingFailure) as caught:
        await markdown_finalize.run(input, ports, fin_runtime)

    assert caught.value.reason == "SOURCE_DIGEST_MISMATCH"
    assert await ports.store.head(key_of(input)) is None


def test_the_markdown_finalize_imports_no_docling_torch_or_pdfium():
    modules = loaded("kp_canonicalization.stages.markdown_finalize")
    assert modules & {"docling", "torch", "pypdfium2"} == set()
