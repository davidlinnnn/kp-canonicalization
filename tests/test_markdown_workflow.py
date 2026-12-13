"""The markdown workflow on a real Temporal dev server (#350; Markdown profile design §6), with
in-process workers on the draft profile's four queues, the real parser and Picture OCR, and the
store, reporter, VLM and summary fakes."""

import asyncio
import contextlib
import dataclasses
import hashlib
import itertools
import json
import logging
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from temporalio import activity, workflow
from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.converter import DataConverter
from temporalio.worker import Interceptor, Replayer

from kp_canonicalization import correlation
from kp_canonicalization.cli import JsonFormatter, log_json_lines, start_request
from kp_canonicalization.families import make_worker
from kp_canonicalization.markdown_workflow import MarkdownWorkflow
from kp_canonicalization.methods import markdown_mapping
from kp_canonicalization.ports.clock import SystemClock
from kp_canonicalization.ports.inference import Completion, FakeInference, completion
from kp_canonicalization.ports.status_reporter import Progress
from kp_canonicalization.profile import load_profile
from kp_canonicalization.stages import ChunkInput, ChunksInput, Ports, Runtime, SummaryPlan, summary
from kp_canonicalization.summarize import SUMMARY_PROGRESS
from kp_canonicalization.workflow import SummaryChunksWorkflow, priority, task_queue
from tests.dev_settings import dev_settings
from tests.stages.conftest import with_runtime
from tests.summary import answer as summary_answer
from tests.summary import reply, step

pytestmark = pytest.mark.network

REPO = Path(__file__).parents[1]
MARKDOWN_PROFILE = Path(__file__).parent / "profiles" / "markdown-dev.yaml"
CORPUS = REPO / "docs/validation/351/corpus"


@pytest.fixture
def md_runtime() -> Runtime:
    profile = load_profile(MARKDOWN_PROFILE)
    return Runtime(
        profile=profile,
        build_id="test-r1",
        custody_bucket="kp-dev",
        settings=dev_settings("markdown"),
    )


async def custody(ports: Ports, path: str, data: bytes, role: str, media_type: str) -> dict:
    sha = hashlib.sha256(data).hexdigest()
    await ports.store.put_if_absent(f"custody/{sha}", data)
    return {"path": path, "role": role, "custody_ref": f"s3://kp-dev/custody/{sha}",
            "sha256": sha, "size": len(data), "media_type": media_type}  # fmt: skip


async def start_input(
    ports: Ports, main: tuple[str, bytes], attachments: dict[str, bytes] | None = None
) -> dict:
    files = [await custody(ports, *main, "main", "text/markdown")]
    for path, data in (attachments or {}).items():
        files.append(await custody(ports, path, data, "attachment", "image/png"))
    request_id = f"req_{uuid.uuid4().hex[:12]}"
    return {
        "request_id": request_id,
        "document_uid": f"doc_{request_id}",
        "source_revision_id": "srv_1",
        "files": files,
        "adopted_version": "markdown@1",
        "adoption_sequence": 1,
        "initiator": "source",
        "priority": "normal",
        "trace_id": "4bf92f3577b34da6",
    }


async def m1_sop(ports: Ports) -> dict:
    root = CORPUS / "m1-sop"
    png = (root / "assets/check.png").read_bytes()
    main = ("m1-sop.md", (root / "m1-sop.md").read_bytes())
    return await start_input(ports, main, {"assets/check.png": png})


@contextlib.asynccontextmanager
async def workers(client: Client, ports: Ports, runtime: Runtime):
    async with contextlib.AsyncExitStack() as stack:
        for queue in runtime.profile.queues:
            await stack.enter_async_context(await make_worker(client, ports, runtime, queue))
        yield


async def process(client: Client, ports: Ports, runtime: Runtime, start: dict) -> dict:
    async with workers(client, ports, runtime):
        return await client.execute_workflow(
            "markdown",
            start,
            id=start["request_id"],
            task_queue=task_queue(runtime.profile.id),
            priority=priority(start["priority"]),
        )


async def test_the_m1_sop_runs_end_to_end_and_reports_four_stages(client, ports, md_runtime):
    start = await m1_sop(ports)

    outcome = await process(client, ports, md_runtime, start)

    assert outcome["outcome"] == "complete", outcome
    result = json.loads(await ports.store.get(outcome["manifest_ref"]))
    assert result["schema"] == "markdown-processing-result/v1"
    # One image used twice: one OCR item and one interpretation, both naming both pictures.
    enrichments = [(e["item_id"], e["target_refs"]) for e in result["enrichments"]]
    pictures = ["#/pictures/0", "#/pictures/1"]
    assert enrichments == [
        ("picture-ocr:#/pictures/0", pictures),
        *[
            (f"standalone-picture-interpretation:#/pictures/0/{field}", pictures)
            for field in ("caption", "chart_values", "description", "figure_type")
        ],
        ("document-summary:#", ["#"]),
    ]
    content = json.loads(await ports.store.get(outcome["candidate"]["ref"]))
    main = await ports.store.get(f"custody/{start['files'][0]['sha256']}")
    await markdown_mapping.validate(content, main, ports.store)  # every check, again
    assert [m["id"] for m in result["profile"]["methods"]][-2:] == [
        "canonical-mapping",
        "markdown-mapping",
    ]

    reports = ports.reporter.reports  # type: ignore[attr-defined]
    assert [(r.seq, r.stage, r.state, r.progress) for r in reports] == [
        (1, "prepare", "running", None),
        (2, "prepare", "succeeded", None),
        (3, "parse", "running", None),
        (4, "parse", "succeeded", None),
        (5, "enrich", "running", Progress(0, 3, "items")),
        (6, "enrich", "succeeded", Progress(3, 3, "items")),
        (7, "finalize", "running", None),
        (8, "finalize", "succeeded", None),
    ]
    assert {r.method_version for r in reports} == {"markdown@1"}
    assert reports[-1].candidate == outcome["candidate"]


async def test_a_missing_attachment_fails_the_request_once_with_a_failure_report(
    client, ports, md_runtime, caplog
):
    start = await start_input(ports, ("doc.md", b"# T\n\n![x](secret/gone.png)\n"))

    # INFO, as a worker logs (cli.log_json_lines); the SDK's DEBUG lines dump whole payloads.
    with caplog.at_level(logging.INFO):
        outcome = await process(client, ports, md_runtime, start)

    ref = f"requests/{start['request_id']}/failure.json"
    failure = json.loads(await ports.store.get(ref))
    assert outcome == {"outcome": "failed", "manifest_ref": ref, "error": failure["error"]}
    error = failure["error"]
    assert (error["reason"], error["metadata"]["cause"], error["retryable"]) == (
        "ATTACHMENT_MISSING", "source", False,
    )  # fmt: skip
    assert error["metadata"]["target"] == "secret/gone.png"  # for the Source only
    history = await client.get_workflow_handle(start["request_id"]).fetch_history()
    parse_attempts = [
        e.activity_task_started_event_attributes.attempt
        for e in history.events
        if e.HasField("activity_task_started_event_attributes")
    ]
    assert len(parse_attempts) >= 1 and max(parse_attempts) == 1  # nothing retried
    last = ports.reporter.reports[-1]  # type: ignore[attr-defined]
    assert (last.stage, last.state, last.manifest_ref) == ("parse", "failed", ref)
    assert "ATTACHMENT_MISSING" in caplog.text  # control: the failure is logged
    assert "secret/gone.png" not in caplog.text  # the markdown wrapper logs no file name


def correlation_ids(start: dict) -> dict:
    return {k: start[k] for k in ("request_id", "document_uid", "source_revision_id", "trace_id")}


class Emitted(logging.Handler):
    """Each record as the worker writes it, with where it was logged and that workflow's id. Add
    it after cli.log_json_lines: the worker's handler, first, has run its filter on the record."""

    def __init__(self) -> None:
        super().__init__()
        self.lines: list[tuple[str | None, str | None, dict]] = []

    def emit(self, record: logging.LogRecord) -> None:
        if activity.in_activity():
            where, origin = "activity", activity.info().workflow_id
        elif workflow.in_workflow():
            where, origin = "workflow", workflow.info().workflow_id
        else:
            where, origin = None, None
        self.lines.append((where, origin, json.loads(JsonFormatter().format(record))))

    def logged(self) -> list[tuple[str, str | None, dict]]:
        return [(w, o, line) for w, o, line in self.lines if w is not None]


def emitted() -> Emitted:
    log_json_lines()
    handler = Emitted()
    logging.root.addHandler(handler)
    return handler


async def run_id(client: Client, workflow_id: str) -> str:
    return (await client.get_workflow_handle(workflow_id).describe()).run_id


async def test_every_line_an_activity_or_workflow_logs_carries_the_requests_correlation_ids(
    client, ports, md_runtime, root_logging
):
    """#584: as the worker writes its lines (cli.log_json_lines), whatever logger an Activity
    logs through (parse logs through its module's, temporalio a failed Activity), and the
    workflow's own lines (stage transitions, the failure). A line logged during an Activity or
    in the workflow without them fails the test, whatever keys it has."""
    lines = emitted()
    main = (CORPUS / "runbook-en/runbook-en.md").read_bytes()
    good = await start_input(ports, ("runbook-en.md", main))
    bad = await start_input(ports, ("doc.md", b"# T\n\n![x](gone.png)\n"))

    for start, ending in ((good, "complete"), (bad, "failed")):
        lines.lines.clear()
        outcome = await process(client, ports, md_runtime, start)

        assert outcome["outcome"] == ending, outcome
        logged = lines.logged()
        assert {line.get("activity") for w, _, line in logged if w == "activity"} >= {
            "prepare",
            "parse",
        }
        assert any(w == "workflow" for w, _, _ in logged)  # control: the workflow logged
        ids = correlation_ids(start) | {"attempt_id": await run_id(client, start["request_id"])}
        assert [line for _, _, line in logged if {k: line.get(k) for k in ids} != ids] == []
    messages = [line["message"] for _, _, line in logged]
    assert any(m.startswith("Completing activity as failed") for m in messages)
    assert any(m.startswith("stage ") and "failed" in m for m in messages)


async def test_a_childs_lines_carry_the_requests_ids_and_its_run(
    client, monkeypatch, ports, md_runtime, root_logging
):
    """A summary_chunks child's lines name the request and its run, not the child (#584)."""
    monkeypatch.setattr("kp_canonicalization.stages.summary.CHUNKS_PER_CHILD", 2)
    chunk = summary.run_chunk

    async def logged_chunk(input: ChunkInput, ports: Ports, runtime: Runtime) -> None:
        logging.getLogger("tests.chunk").warning("chunk")  # a child's Activity logs a line
        return await chunk(input, ports, runtime)

    monkeypatch.setattr(summary, "run_chunk", logged_chunk)
    lines = emitted()
    start = await start_input(ports, ("doc.md", sections()))

    outcome = await process(client, ports, md_runtime, start)

    assert outcome["outcome"] == "complete", outcome
    children = await children_of(client, start["request_id"])
    assert {origin for _, origin, _ in lines.logged()} & set(children)  # control: children logged
    ids = correlation_ids(start) | {"attempt_id": await run_id(client, start["request_id"])}
    assert [line for _, _, line in lines.logged() if {k: line.get(k) for k in ids} != ids] == []
    converter = DataConverter.default.payload_converter
    for workflow_id in [start["request_id"], *children]:
        history = await client.get_workflow_handle(workflow_id).fetch_history()
        headers = [
            e.activity_task_scheduled_event_attributes.header.fields.get(correlation.HEADER)
            for e in history.events
            if e.HasField("activity_task_scheduled_event_attributes")
        ]
        assert headers, workflow_id
        decoded = [converter.from_payload(h, dict) if h else None for h in headers]
        assert decoded == [ids] * len(headers), workflow_id


async def test_a_history_from_before_the_header_replays_with_it_and_logs_nothing(
    client, monkeypatch, ports, md_runtime, root_logging
):
    """Replay matches an Activity or a child by id and type, not by header (#584): a request
    and its children run by a worker without the interceptor replay with it, and the workflow
    logger stays silent during replay, as before."""
    monkeypatch.setattr("kp_canonicalization.families.Correlation", Interceptor)  # the old worker
    monkeypatch.setattr("kp_canonicalization.stages.summary.CHUNKS_PER_CHILD", 2)
    start = await start_input(ports, ("doc.md", sections()))
    outcome = await process(client, ports, md_runtime, start)
    assert outcome["outcome"] == "complete", outcome
    children = await children_of(client, start["request_id"])
    assert children
    lines = emitted()
    replayer = Replayer(
        workflows=[MarkdownWorkflow, SummaryChunksWorkflow],
        interceptors=[correlation.Correlation()],
    )

    for workflow_id in [start["request_id"], *children]:
        history = await client.get_workflow_handle(workflow_id).fetch_history()
        await replayer.replay_workflow(history)

    assert [line for where, _, line in lines.logged() if where == "workflow"] == []


async def test_start_request_starts_the_workflow_of_the_adopted_versions_family(
    client, monkeypatch, ports, md_runtime
):
    async def connect(**_):
        return client

    monkeypatch.setattr("kp_canonicalization.cli.connect", connect)
    start = await m1_sop(ports)

    async with workers(client, ports, md_runtime):
        assert await start_request(start, wait=True) == 0

    described = await client.get_workflow_handle(start["request_id"]).describe()
    assert described.workflow_type == "markdown"
    assert described.status == WorkflowExecutionStatus.COMPLETED


async def test_the_runbook_without_images_runs_to_complete(client, ports, md_runtime):
    root = CORPUS / "runbook-en"
    main = (root / "runbook-en.md").read_bytes()
    start = await start_input(ports, ("runbook-en.md", main))

    outcome = await process(client, ports, md_runtime, start)

    assert outcome["outcome"] == "complete", outcome
    result = json.loads(await ports.store.get(outcome["manifest_ref"]))
    assert [e["item_id"] for e in result["enrichments"]] == ["document-summary:#"]
    content = json.loads(await ports.store.get(outcome["candidate"]["ref"]))
    await markdown_mapping.validate(content, main, ports.store)
    codes = [(x["code"], x["scope"]) for x in content["limitations"]]
    assert ("REMOTE_IMAGE_NOT_CAPTURED", "document") in codes  # its one remote image


# --- #374: a plan over the child size runs its chunks in child workflows -------------------------


async def test_a_chinese_document_delivers_its_overview_as_one_text(client, ports, md_runtime):
    body = "製程參數變更須經驗證與簽核後方可生效，" * 20 + "並記錄於變更單。"
    main = ("# 變更程序\n\n" + "".join(f"## 第{i}節\n\n{body}\n\n" for i in range(3))).encode()
    start = await start_input(ports, ("doc.md", main))

    outcome = await process(client, ports, md_runtime, start)

    assert outcome["outcome"] == "complete", outcome
    content = json.loads(await ports.store.get(outcome["candidate"]["ref"]))
    await markdown_mapping.validate(content, main, ports.store)  # every check, again
    (summary,) = [e["content"] for e in content["enrichments"]
                  if e["method_ref"]["id"] == "document-summary"]  # fmt: skip
    texts = [o["text"] for o in summary["overview"]]
    # the fake's sentences end in a CJK character, so nothing goes between them (#383)
    assert len(texts) > 1 and summary["overview_text"] == "".join(texts)


def sections(count: int = 30) -> bytes:
    """count headed sections of about 1,200 characters: 30 make five summary chunks."""
    words = "process chamber recipe operator shift check value limit".split()
    body = " ".join(words[i % len(words)] for i in range(180)) + "."
    return ("# Doc\n\n" + "".join(f"## S{i}\n\n{body}\n\n" for i in range(count))).encode()


async def children_of(client: Client, request_id: str) -> list[str]:
    history = await client.get_workflow_handle(request_id).fetch_history()
    return [
        e.child_workflow_execution_started_event_attributes.workflow_execution.workflow_id
        for e in history.events
        if e.HasField("child_workflow_execution_started_event_attributes")
    ]


async def activity_types(client: Client, workflow_id: str) -> list[str]:
    history = await client.get_workflow_handle(workflow_id).fetch_history()
    return [
        e.activity_task_scheduled_event_attributes.activity_type.name
        for e in history.events
        if e.HasField("activity_task_scheduled_event_attributes")
    ]


async def test_a_plan_over_the_child_size_runs_its_chunks_in_child_workflows(
    client, monkeypatch, ports, md_runtime
):
    monkeypatch.setattr("kp_canonicalization.stages.summary.CHUNKS_PER_CHILD", 2)
    start = await start_input(ports, ("doc.md", sections()))

    outcome = await process(client, ports, md_runtime, start)

    assert outcome["outcome"] == "complete", outcome
    result = json.loads(await ports.store.get(outcome["manifest_ref"]))
    (summary,) = [e for e in result["enrichments"] if e["item_id"] == "document-summary:#"]
    assert summary["status"] == "unverified"  # as the summary fake answers inline
    children = await children_of(client, start["request_id"])
    assert len(children) == 3  # five chunks, two a child
    assert "summary_chunk" not in await activity_types(client, start["request_id"])
    per_child = [(await activity_types(client, c)).count("summary_chunk") for c in children]
    assert per_child == [2, 2, 1]


async def test_a_plan_at_the_child_size_runs_its_chunks_inline(
    client, monkeypatch, ports, md_runtime
):
    monkeypatch.setattr("kp_canonicalization.stages.summary.CHUNKS_PER_CHILD", 5)
    start = await start_input(ports, ("doc.md", sections()))

    outcome = await process(client, ports, md_runtime, start)

    assert outcome["outcome"] == "complete", outcome
    assert await children_of(client, start["request_id"]) == []
    assert (await activity_types(client, start["request_id"])).count("summary_chunk") == 5


async def test_a_plan_one_chunk_over_the_child_size_runs_two_children(
    client, monkeypatch, ports, md_runtime
):
    monkeypatch.setattr("kp_canonicalization.stages.summary.CHUNKS_PER_CHILD", 4)
    start = await start_input(ports, ("doc.md", sections()))

    outcome = await process(client, ports, md_runtime, start)

    assert outcome["outcome"] == "complete", outcome
    children = await children_of(client, start["request_id"])
    per_child = [(await activity_types(client, c)).count("summary_chunk") for c in children]
    assert per_child == [4, 1]


async def test_a_processing_failure_in_a_child_fails_the_document_as_inline(
    client, monkeypatch, ports, md_runtime
):
    # No cap entry: the first chunk's first send raises REQUEST_CAP_EXCEEDED, not retryable.
    runtime = with_runtime(md_runtime, request_cap={"per_item": 3, "per_planned_request": 0,
                                                    "extra": 0})  # fmt: skip
    outcomes = []
    for per_child in (5, 2):  # inline, then in children
        monkeypatch.setattr("kp_canonicalization.stages.summary.CHUNKS_PER_CHILD", per_child)
        start = await start_input(ports, ("doc.md", sections()))
        outcomes.append(await process(client, ports, runtime, start))

    errors = [(o["outcome"], o["error"]["reason"]) for o in outcomes]
    assert errors[0] == errors[1] == ("failed", "REQUEST_CAP_EXCEEDED")
    last = ports.reporter.reports[-1]  # type: ignore[attr-defined]
    assert (last.stage, last.state) == ("enrich", "failed")


async def test_a_budget_that_runs_out_cancels_the_children_and_fails_retryably(
    client, monkeypatch, ports, md_runtime
):
    async def hang(request: dict):
        await asyncio.sleep(10)  # past the 2 s budget
        return completion("{}")

    monkeypatch.setattr("kp_canonicalization.stages.summary.CHUNKS_PER_CHILD", 2)
    ports = dataclasses.replace(ports, summary=FakeInference(hang))
    runtime = with_runtime(md_runtime, summary_budget_s=2, summary_s_per_request=0)
    start = await start_input(ports, ("doc.md", sections()))

    outcome = await process(client, ports, runtime, start)

    assert outcome["outcome"] == "failed"
    assert (outcome["error"]["reason"], outcome["error"]["retryable"]) == (
        "ENRICHMENT_INCOMPLETE", True,
    )  # fmt: skip
    (child,) = await children_of(client, start["request_id"])  # the first, cancelled
    described = await client.get_workflow_handle(child).describe()
    assert described.status == WorkflowExecutionStatus.CANCELED


async def test_a_childs_chunks_keep_the_documents_priority_and_fairness_key(
    client, monkeypatch, ports, md_runtime
):
    monkeypatch.setattr("kp_canonicalization.stages.summary.CHUNKS_PER_CHILD", 2)
    start = await start_input(ports, ("doc.md", sections()))
    start["priority"] = "low"

    outcome = await process(client, ports, md_runtime, start)

    assert outcome["outcome"] == "complete", outcome
    seen = set()
    for child in await children_of(client, start["request_id"]):
        history = await client.get_workflow_handle(child).fetch_history()
        for e in history.events:
            if e.HasField("activity_task_scheduled_event_attributes"):
                p = e.activity_task_scheduled_event_attributes.priority
                seen.add((p.priority_key, p.fairness_key))
    assert seen == {(priority("low").priority_key, start["document_uid"])}


# --- #389: progress reports while the summary's chunks complete ----------------------------------

# Scaled down from 1,800 s (canonical processing's update_interval_s, admission spec §7.3) and
# 600 s (REPORT_EVERY_S): the stall judgment (§7.2) holds once no report comes within UPDATE.
UPDATE = 2.0
EVERY = 0.5


def slow_maps(seconds: float, stop_after: int | None = None, stop_s: float = 0.0) -> FakeInference:
    """The summary fake, each map request (one a chunk) answered after `seconds`; from map
    number stop_after on, after stop_s instead, so that no chunk completes for that long."""
    maps = 0

    async def answer(request: dict) -> Completion:
        nonlocal maps
        if step(request) == "map":
            maps += 1
            stopped = stop_after is not None and maps > stop_after
            await asyncio.sleep(stop_s if stopped else seconds)
        return reply(summary_answer(request))

    return FakeInference(answer)


def gaps(reports: list) -> list[float]:
    """Seconds between consecutive reports: what the stall judgment compares to UPDATE."""
    times = [datetime.fromisoformat(r.observed_at) for r in reports]
    return [(b - a).total_seconds() for a, b in itertools.pairwise(times)]


def chunk_reports(reports: list) -> list:
    return [r for r in reports if r.progress and r.progress.unit == "chunks"]


async def history_size(client: Client, workflow_id: str) -> int:
    return len((await client.get_workflow_handle(workflow_id).fetch_history()).events)


@pytest.mark.parametrize("per_child", [1000, 8], ids=["inline", "children"])
async def test_a_summary_longer_than_the_update_interval_reports_while_its_chunks_complete(
    client, monkeypatch, ports, md_runtime, per_child
):
    monkeypatch.setattr("kp_canonicalization.stages.summary.CHUNKS_PER_CHILD", per_child)
    ports = dataclasses.replace(ports, summary=slow_maps(0.5))  # 24 chunks, 4 at once: 3 s
    runs = {}
    for every in (0.0, EVERY):  # the control first: no progress reports
        monkeypatch.setattr("kp_canonicalization.stages.summary.REPORT_EVERY_S", every)
        ports.reporter.reports.clear()  # type: ignore[attr-defined]
        start = await start_input(ports, ("doc.md", sections(144)))
        outcome = await process(client, ports, md_runtime, start)
        assert outcome["outcome"] == "complete", outcome
        runs[every] = (start["request_id"], list(ports.reporter.reports))  # type: ignore[attr-defined]

    control_id, control = runs[0.0]
    request_id, reports = runs[EVERY]
    assert chunk_reports(control) == []
    assert max(gaps(control)) > UPDATE  # control: the judgment would see the stall
    enrich = [r for r in reports if r.stage == "enrich"]
    assert 0 < max(gaps(enrich)) <= UPDATE  # never past the interval while chunks complete
    progress = chunk_reports(reports)
    done = [r.progress.done for r in progress]
    (summary_s,) = gaps([enrich[0], enrich[-1]])
    assert 2 <= len(done) <= summary_s / EVERY + 1  # at most one per EVERY, plus one at the end
    assert done == sorted(set(done)) and done[-1] == progress[-1].progress.total == 24
    assert {(r.stage, r.state) for r in progress} == {("enrich", "running")}
    assert [r.seq for r in reports] == list(range(1, len(reports) + 1))
    # due_at rides on every report from the first progress report on, and on none before
    first = reports.index(progress[0])
    assert {r.due_at for r in reports[:first]} == {None}
    (due_at,) = {r.due_at for r in reports[first:]}
    (enrich,) = [
        r
        for r in reports
        if (r.stage, r.state, r.progress) == ("enrich", "running", Progress(0, 1, "items"))
    ]
    planned = datetime.fromisoformat(due_at) - datetime.fromisoformat(enrich.observed_at)
    # the summary's start + its budget (summary_budget_s for so small a plan) + slack, then the
    # overview's least share (163 s for this plan since #396: 38 requests' time at 4.3 s) and a
    # margin
    floor = 900 + md_runtime.settings["external_start_to_close_slack_s"]
    assert floor <= planned.total_seconds() <= floor + 200
    # the events the reports add to the document's workflow: about 6 each inline, 9 with children
    # (the PR records them); the two runs' own counts differ by a few events
    added = await history_size(client, request_id) - await history_size(client, control_id)
    assert 0 < added <= 12 * len(progress), (added, len(progress))


async def test_chunks_that_stop_completing_send_no_report_and_the_stall_shows(
    client, monkeypatch, ports, md_runtime
):
    monkeypatch.setattr("kp_canonicalization.stages.summary.REPORT_EVERY_S", EVERY)
    # 8 chunks, 4 at once: the first four answer in 0.6 s, the other four after 2.5 s
    ports = dataclasses.replace(ports, summary=slow_maps(0.6, stop_after=4, stop_s=UPDATE + 0.5))
    start = await start_input(ports, ("doc.md", sections(48)))

    outcome = await process(client, ports, md_runtime, start)

    assert outcome["outcome"] == "complete", outcome
    reports = ports.reporter.reports  # type: ignore[attr-defined]
    pairs = zip(itertools.pairwise(reports), gaps(reports), strict=True)
    stalled = [pair for pair, gap in pairs if gap > UPDATE]
    assert len(stalled) == 1  # the stop is seen ...
    before, after = stalled[0]
    assert before.progress.unit == "chunks" and 1 <= before.progress.done <= 4
    assert after.progress.unit == "chunks" and after.progress.done > 4  # ... and the restart


def test_a_plan_recorded_before_progress_reports_decodes_to_none():
    """A SummaryPlan or ChunksInput in a history from before #389 lacks the new fields: they
    decode to 0, so a replayed workflow sends no progress report and no signal (no new command)."""
    converter = DataConverter.default.payload_converter
    plan = SummaryPlan("i", "k", None, 5, None, 10, 2, 900.0, 4.8, 2, report_every_s=600.0)
    old = json.loads(converter.to_payloads([plan])[0].data)
    del old["report_every_s"]
    (payload,) = converter.to_payloads([old])
    (decoded,) = converter.from_payloads([payload], [SummaryPlan])
    assert (decoded.report_every_s, dataclasses.replace(decoded, report_every_s=600.0)) == (0, plan)
    assert ChunksInput.__dataclass_fields__["since"].default == 0.0  # a child's, likewise


# --- #396: progress reports while the summary's overview runs ----------------------------------


def slow_overview(seconds: float, stop_after: int | None = None, stop_s: float = 0.0):
    """The summary fake, each of the overview's requests (from its first guide or reduce on, #401)
    answered after `seconds`; from overview request number stop_after on, none answered until
    stop_s after that request came, so that no overview request completes for about that long.
    The chunks answer at once."""
    overview = 0
    resume_at: float | None = None

    async def answer(request: dict) -> Completion:
        nonlocal overview, resume_at
        if overview or step(request) in ("reduce", "guide"):
            overview += 1
            now = asyncio.get_running_loop().time()
            if stop_after is not None and overview > stop_after and resume_at is None:
                resume_at = now + stop_s
            await asyncio.sleep(max(seconds, (resume_at or 0) - now))
        return reply(summary_answer(request))

    return FakeInference(answer)


def overview_reports(reports: list) -> list:
    return [r for r in reports if r.progress and r.progress.unit == "requests"]


def signaled(event, name: str = "") -> bool:
    attributes = event.workflow_execution_signaled_event_attributes
    return event.HasField("workflow_execution_signaled_event_attributes") and (
        not name or attributes.signal_name == name
    )


async def events_per_overview_report(client: Client, workflow_id: str) -> list[int]:
    """For each summary_overview_progress signal: its events through the workflow task after its
    report Activity completed (the signal, the task it wakes, the Activity, the task it wakes)."""
    events = (await client.get_workflow_handle(workflow_id).fetch_history()).events

    def first(start: int, test) -> int:
        return next(j for j in range(start, len(events)) if test(events[j]))

    spans = []
    for i, e in enumerate(events):
        if not signaled(e, "summary_overview_progress"):
            continue
        k = first(i, lambda e: e.activity_task_scheduled_event_attributes.activity_type.name
                  == "report")  # fmt: skip
        scheduled = events[k].event_id
        k = first(k, lambda e, s=scheduled: e.activity_task_completed_event_attributes
                  .scheduled_event_id == s)  # fmt: skip
        k = first(k, lambda e: e.HasField("workflow_task_completed_event_attributes"))
        spans.append(k - i + 1)
    return spans


async def test_an_overview_longer_than_the_update_interval_reports_while_its_requests_complete(
    client, monkeypatch, ports, md_runtime
):
    # the overview Activity times its reports on its own clock: the system's, as a worker's
    runs = {}
    for every in (0.0, EVERY):  # the control first: no progress reports
        monkeypatch.setattr("kp_canonicalization.stages.summary.REPORT_EVERY_S", every)
        ports = dataclasses.replace(ports, clock=SystemClock(), summary=slow_overview(0.8))
        ports.reporter.reports.clear()  # type: ignore[attr-defined]
        start = await start_input(ports, ("doc.md", sections(144)))
        outcome = await process(client, ports, md_runtime, start)
        assert outcome["outcome"] == "complete", outcome
        runs[every] = (start["request_id"], list(ports.reporter.reports))  # type: ignore[attr-defined]

    _, control = runs[0.0]
    request_id, reports = runs[EVERY]
    assert overview_reports(control) == [] and chunk_reports(control) == []
    assert max(gaps(control)) > UPDATE  # control: the judgment would see the stall
    enrich = [r for r in reports if r.stage == "enrich"]
    assert 0 < max(gaps(enrich)) <= UPDATE  # never past the interval while requests complete
    progress = overview_reports(reports)
    done = [r.progress.done for r in progress]
    totals = {r.progress.total for r in progress}
    (summary_s,) = gaps([enrich[0], enrich[-1]])
    assert 2 <= len(done) <= summary_s / EVERY  # at most one per EVERY of the overview
    assert done == sorted(set(done)) and len(totals) == 1 and 0 < done[-1] <= totals.pop()
    assert {(r.stage, r.state) for r in progress} == {("enrich", "running")}
    assert [r.seq for r in reports] == list(range(1, len(reports) + 1))
    assert len({r.due_at for r in progress}) == 1 and progress[0].due_at
    # the events each report adds to the document's workflow (the PR records them): a signal, the
    # workflow task it wakes, the report Activity, the workflow task its end wakes
    spans = await events_per_overview_report(client, request_id)
    assert len(spans) == len(progress)
    # the last one also spans the overview's end and the stage's report
    assert all(0 < n <= 10 for n in spans[:-1]), spans


async def test_a_chunk_count_arriving_while_the_overview_runs_moves_no_progress(
    client, monkeypatch, ports, md_runtime
):
    # a summary_chunks child cancelled at the budget may still have a chunk count in flight
    monkeypatch.setattr("kp_canonicalization.stages.summary.REPORT_EVERY_S", EVERY)
    overview, late = slow_overview(0.8), {}

    async def answer(request: dict) -> Completion:
        if step(request) == "reduce" and not late:
            late["sent"] = await client.get_workflow_handle(late_id).signal(SUMMARY_PROGRESS, 10**6)
        return await overview.complete(request)

    ports = dataclasses.replace(ports, clock=SystemClock(), summary=FakeInference(answer))
    start = await start_input(ports, ("doc.md", sections(144)))
    late_id = start["request_id"]
    outcome = await process(client, ports, md_runtime, start)

    assert outcome["outcome"] == "complete", outcome
    assert "sent" in late  # the late count reached the workflow while the overview ran
    progress = overview_reports(ports.reporter.reports)  # type: ignore[attr-defined]
    done = [r.progress.done for r in progress]
    assert len(done) >= 2 and done == sorted(set(done)) and done[-1] <= progress[0].progress.total


async def test_overview_requests_that_stop_completing_send_no_report_and_the_stall_shows(
    client, monkeypatch, ports, md_runtime
):
    monkeypatch.setattr("kp_canonicalization.stages.summary.REPORT_EVERY_S", EVERY)
    # the overview's first six requests answer in 0.6 s each, then none for 3 s
    fake = slow_overview(0.6, stop_after=6, stop_s=UPDATE + 1)
    ports = dataclasses.replace(ports, clock=SystemClock(), summary=fake)
    start = await start_input(ports, ("doc.md", sections(144)))

    outcome = await process(client, ports, md_runtime, start)

    assert outcome["outcome"] == "complete", outcome
    reports = ports.reporter.reports  # type: ignore[attr-defined]
    pairs = zip(itertools.pairwise(reports), gaps(reports), strict=True)
    stalled = [pair for pair, gap in pairs if gap > UPDATE]
    assert len(stalled) == 1  # the stop is seen ...
    before, after = stalled[0]
    assert before.progress.unit == "requests" and 1 <= before.progress.done <= 6
    assert after.stage == "enrich"  # ... and the restart: a report again, or the stage's end
    assert after.state == "succeeded" or after.progress.done > before.progress.done


async def test_a_summary_shorter_than_report_every_s_keeps_its_report_sequence(
    client, ports, md_runtime
):
    # REPORT_EVERY_S as built (600 s); the overview asks, on the system clock as a worker's
    fake = FakeInference(lambda request: reply(summary_answer(request)))
    ports = dataclasses.replace(ports, clock=SystemClock(), summary=fake)
    start = await start_input(ports, ("doc.md", sections(144)))

    outcome = await process(client, ports, md_runtime, start)

    assert outcome["outcome"] == "complete", outcome
    assert "reduce" in [step(r) for r in fake.requests]  # the overview sent requests
    reports = ports.reporter.reports  # type: ignore[attr-defined]
    assert [(r.seq, r.stage, r.state, r.progress) for r in reports] == [
        (1, "prepare", "running", None),
        (2, "prepare", "succeeded", None),
        (3, "parse", "running", None),
        (4, "parse", "succeeded", None),
        (5, "enrich", "running", Progress(0, 1, "items")),
        (6, "enrich", "succeeded", Progress(1, 1, "items")),
        (7, "finalize", "running", None),
        (8, "finalize", "succeeded", None),
    ]
    history = (await client.get_workflow_handle(start["request_id"]).fetch_history()).events
    assert not [e for e in history if signaled(e)]
