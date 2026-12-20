"""The workers' side of the start contract with admission (#207): their constants, the start of
`kp-canonicalization start-request` and prepare's reading of the input all match
workflow_start.json, admission's start as admission spec §10 defines it."""

import hashlib
import json
from importlib.resources import files
from pathlib import Path

import pytest
from temporalio.converter import DataConverter

from kp_canonicalization.cli import start_request
from kp_canonicalization.stages import (
    FailureInput,
    FinalizeInput,
    GroupRef,
    InventoryRef,
    OutcomeRef,
    Plan,
    PrepareInput,
    ProcessingFailure,
    Registered,
    error_block,
    prepare,
)
from kp_canonicalization.stages.markdown import MarkdownPlan, ParseInput, SourceFile
from kp_canonicalization.stages.markdown_finalize import MarkdownFinalizeInput
from kp_canonicalization.workflow import (
    QUEUES,
    SEARCH_ATTRIBUTES,
    WORKFLOW,
    deployment_name,
    priority,
    task_queue,
)
from tests.dev_settings import dev_settings

# The copies each release unit keeps (#208 item 4); tests/test_boundary.py checks they agree.
WORKFLOW_START_SHA256 = "4841a598941ecdda04a4fb9e1a2b249f1ac74a14488a109ba5fc54e54e457f65"
CHECK_PDF_SHA256 = "116c1dba238065b19e0d2c839765cbce8eae4f4ef710e8545ecd104934a16c60"
EXAMPLE = json.loads((files("kp_canonicalization") / "workflow_start.json").read_text())


def test_the_constants_match_the_contract_example():
    version = EXAMPLE["input"]["adopted_version"]
    assert WORKFLOW == EXAMPLE["workflow"]
    assert deployment_name(version) == EXAMPLE["deployment"]
    assert task_queue(version) == EXAMPLE["task_queue"]
    assert list(QUEUES) == EXAMPLE["queues"]
    assert {p: priority(p).priority_key for p in EXAMPLE["priority_keys"]} == EXAMPLE[
        "priority_keys"
    ]
    assert {key.name: EXAMPLE["input"][field] for field, key in SEARCH_ATTRIBUTES.items()} == (
        EXAMPLE["search_attributes"]
    )


# An input admission added a field to still reaches an older build of the workers.
@pytest.mark.parametrize("extra", [{}, {"added_later": "x"}])
async def test_prepare_takes_the_example_and_goes_on_to_read_its_source(ports, runtime, extra):
    start = {**EXAMPLE["input"], **extra}

    with pytest.raises(ProcessingFailure) as caught:
        await prepare.run(PrepareInput(start=start, run_id="run_1"), ports, runtime)

    assert caught.value.reason == "SOURCE_NOT_FOUND"  # past validation; the stand-in has no file


@pytest.mark.network
async def test_start_request_starts_what_the_contract_example_describes(client, monkeypatch):
    async def connect(**_):
        return client

    monkeypatch.setattr("kp_canonicalization.cli.connect", connect)

    assert await start_request(EXAMPLE["input"], wait=False) == 0

    handle = client.get_workflow_handle(EXAMPLE["input"]["request_id"])
    described = await handle.describe()
    assert (described.workflow_type, described.task_queue) == (
        EXAMPLE["workflow"], EXAMPLE["task_queue"],
    )  # fmt: skip
    priority_key = EXAMPLE["priority_keys"][EXAMPLE["input"]["priority"]]
    assert described.raw_info.priority.priority_key == priority_key
    assert {pair.key.name: pair.value for pair in described.typed_search_attributes} == (
        EXAMPLE["search_attributes"]
    )
    started = (await handle.fetch_history()).events[0].workflow_execution_started_event_attributes
    assert json.loads(started.input.payloads[0].data) == EXAMPLE["input"]


PROFILES = Path(__file__).parent / "profiles"


def largest_start() -> dict:
    """The start input of the largest accepted item: 1,000 files at exactly admission spec §11's
    file list size, the longest bucket name S3 allows and a two-digit item index."""
    uid, batch = "doc_" + "f" * 32, "bat_" + "f" * 32
    declared = [
        {"path": f"{n:04d}.png", "role": "attachment", "sha256": f"{n:064x}",
         "size": 50 * 2**20, "media_type": "image/png"}
        for n in range(1000)
    ]  # fmt: skip
    declared[0] |= {"path": "0000.md", "role": "main", "media_type": "text/markdown"}
    left = 1_000_000 - len(json.dumps(declared))
    for f in declared:
        grow = min(1024 - len(f["path"]), left)
        f["path"], left = "a" * grow + f["path"], left - grow
    assert left == 0
    custody = f"s3://{'b' * 63}/documents/{uid}/files/{batch}/49"
    return EXAMPLE["input"] | {
        "request_id": "req_" + "f" * 32,
        "document_uid": uid,
        "source_revision_id": "srv_" + "f" * 32,
        "files": [f | {"custody_ref": f"{custody}/{f['sha256']}"} for f in declared],
        "adopted_version": "markdown@1",
        "trace_id": "f" * 32,
    }


def runtime_of(profile: str) -> dict:
    return dev_settings(profile)


def outcome(n: int) -> OutcomeRef:
    ref = f"documents/doc_{'f' * 32}/items/{n:064x}/outcome.json"
    return OutcomeRef(
        f"standalone-picture-interpretation:#/pictures/{n}", ref, "c" * 64, reused=False
    )


async def test_every_message_that_carries_the_largest_file_list_is_within_the_payload_limit():
    """#451: every message that holds the largest accepted file list is within the workflow
    payload limit. Markdown's finalize holds two outcomes for each of at most
    preflight.max_images images, and the summary's. paper-pdf's finalize is built here with no
    outcomes; the PDF inventory has no item limit, and with this file list the message stays
    within the limit up to about 2,500 outcomes."""
    start = largest_start()
    uid, run_id = start["document_uid"], "0193a7c2-6c1e-7d3a-9f00-" + "f" * 12
    markdown_runtime = runtime_of("markdown")
    outcomes = 2 * markdown_runtime["preflight"]["max_images"] + 1
    sources = [
        SourceFile(f["path"], f["custody_ref"].split("/", 3)[3], f["sha256"], f["size"],
                   f["media_type"])
        for f in start["files"]
    ]  # fmt: skip
    plan = MarkdownPlan(sources[0], sources[1:], markdown_runtime)
    details = {
        "reason": "INVALID_START_INPUT", "message": "Invalid workflow start input",
        "retryable": False, "cause": "platform", "category": "configuration", "metadata": {},
    }  # fmt: skip
    error = error_block(details, "2026-12-07T00:00:00Z", f"temporal:{start['request_id']}/{run_id}")
    inventory = InventoryRef(
        f"documents/{uid}/items/{'e' * 64}/inventory.json", "e" * 64, reused=False, items=outcomes
    )
    pages = [[page, page] for page in range(1, 65)]
    groups = [GroupRef(p, f"documents/{uid}/items/{n:064x}/group.json", "d" * 64, reused=False)
              for n, p in enumerate(pages)]  # fmt: skip
    assembly = Registered(f"documents/{uid}/items/{'a' * 64}/assembly.json", "a" * 64, reused=False)
    pdf_plan = Plan(
        source_key="x" * 200, source_sha256="d" * 64, page_count=64, groups=pages,
        no_text_layer_pages=list(range(1, 65)),
        ref=f"requests/{start['request_id']}/attempts/{run_id}/plan.json",
        runtime=runtime_of("paper-pdf"), check=True,
    )  # fmt: skip
    messages = {
        "start": start,
        "prepare": PrepareInput(start, run_id),
        "failure": FailureInput(start["request_id"], start, "finalize", "platform", error,
                                inventory.ref),
        "markdown prepare result": plan,
        "markdown parse": ParseInput(uid, plan),
        "markdown finalize": MarkdownFinalizeInput(start, inventory,
                                                   [outcome(n) for n in range(outcomes)]),
        "paper-pdf finalize": FinalizeInput(start, pdf_plan, groups, assembly, inventory, []),
    }  # fmt: skip

    sizes = {
        name: (await DataConverter.default.encode([m]))[0].ByteSize()
        for name, m in messages.items()
    }

    assert {name: 1_000_000 < size < 2_000_000 for name, size in sizes.items()} == dict.fromkeys(
        messages, True
    ), sizes


def test_the_shared_files_are_the_pinned_ones():
    """The start example and the adoption gate's check.pdf have a copy in each release unit
    (#208 item 4): a change to either is made in both, and moves both pins."""
    pinned = {
        files("kp_canonicalization") / "workflow_start.json": WORKFLOW_START_SHA256,
        Path(__file__).parent / "fixtures" / "check.pdf": CHECK_PDF_SHA256,
    }
    assert {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in pinned} == {
        str(p): digest for p, digest in pinned.items()
    }
