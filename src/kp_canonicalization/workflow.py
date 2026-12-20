"""The paper-pdf workflow: the stage graph of #129 as code (#131), with local enrichment (#132),
VLM enrichment (#133), the Document Summary (#134, #155) and the Quality Check (#161).

prepare -> parse group x N (in order) -> assemble -> inventory -> {local, VLM, summary}
enrichment -> check (when the plan says the profile lists a Quality Check) -> finalize,
reporting the four admission stages; the check is part of enrich. Activities are addressed by
name so that this module, which the workflow sandbox re-imports, stays free of docling.
"""

import asyncio
import math
from datetime import timedelta
from typing import Any, TypeVar

from temporalio import workflow
from temporalio.common import Priority, RetryPolicy, SearchAttributeKey
from temporalio.exceptions import ActivityError, ApplicationError

with workflow.unsafe.imports_passed_through():
    from kp_canonicalization.ports.status_reporter import Progress, Stage, State, StatusReport
    from kp_canonicalization.profile import QUEUES, Queue
    from kp_canonicalization.stages import (
        FAILURE_TYPE,
        AssembleInput,
        CheckInput,
        ChunksInput,
        EnrichInput,
        FailureInput,
        Finalized,
        FinalizeInput,
        GroupInput,
        GroupRef,
        InventoryInput,
        InventoryRef,
        OutcomeRef,
        Plan,
        PrepareInput,
        ProcessingFailure,
        Registered,
        error_block,
    )
    from kp_canonicalization.summarize import (
        SUMMARY_CHUNKS,
        SUMMARY_OVERVIEW_PROGRESS,
        SUMMARY_PROGRESS,
        ChunkProgress,
        run_chunks,
        summarize,
    )

T = TypeVar("T")
# Start contract, mirrored by admission (#207): add optional fields only; see workflow_start.json.
WORKFLOW = "paper-pdf"
STAGES_VERSION = "1"


def deployment_name(profile_id: str) -> str:
    """The Worker Deployment of a Processing Profile version (#178): `paper-pdf-2` for
    `paper-pdf@2`. Temporal refuses a `.` in a deployment name."""
    return profile_id.replace("@", "-")


def profile_id(deployment: str) -> str:
    """The Processing Profile version of a Worker Deployment, deployment_name reversed."""
    return "@".join(deployment.rsplit("-", 1))


def task_queue(profile_id: str, queue: Queue = "orchestration") -> str:
    """A task queue of a Processing Profile version, `paper-pdf-2.inference`, from its id or
    its deployment name. A request starts on the orchestration queue of its adopted_version."""
    return f"{deployment_name(profile_id)}.{queue}"


def priority(admission_priority: Any) -> Priority:
    """Admission priority low waits behind normal on the shared queues. Temporal priority keys
    run 1 (first) to 5; Activities inherit the workflow's."""
    return Priority(priority_key=4 if admission_priority == "low" else 2)


def tier(priority_key: int | None) -> str:
    """The metrics label of a priority key: bulk for admission priority low."""
    return "bulk" if priority_key == priority("low").priority_key else "normal"


# Correlation IDs besides request_id (the workflow ID); namespaces register them as Keyword (#137).
SEARCH_ATTRIBUTES = {
    "document_uid": SearchAttributeKey.for_keyword("DocumentUid"),
    "source_revision_id": SearchAttributeKey.for_keyword("SourceRevisionId"),
    "trace_id": SearchAttributeKey.for_keyword("TraceId"),
}

# Provisional until #78; the workflow records status stages under it through the Temporal meter.
STAGE_DURATION = "kp_canonicalization_stage_duration_seconds"


# For prepare and register_failure, which can run before the plan; no queue: the workflow's own.
_BOOTSTRAP: dict[str, Any] = {
    "start_to_close_timeout": timedelta(minutes=2),
    "retry_policy": RetryPolicy(
        initial_interval=timedelta(seconds=2),
        maximum_interval=timedelta(seconds=30),
        maximum_attempts=5,
        non_retryable_error_types=[FAILURE_TYPE],
    ),
}


def activity_options(
    runtime: dict[str, Any], deployment: str, items: int = 0
) -> dict[Queue, dict[str, Any]]:
    """execute_activity options per task queue of Worker Deployment `deployment` from the
    worker's settings, as the plan froze them:
    activity_retry.<queue> ({initial_s, multiplier, cap_s, max_attempts}; ProcessingFailure
    never retried); start_to_close_s.<queue>, except the external backstops (#93 §3.2): for vlm
    and d3 and a document of `items` inventory items (a check item per inventory item at
    most), ceil(items / <queue>_concurrency_per_document) x <queue>_request_deadline_s.total x
    retry.max_attempts + external_start_to_close_slack_s; for summary, summary_budget_s +
    external_start_to_close_slack_s (the budget's workflow timer, not this timeout, ends a slow
    summary); and heartbeat_timeout_s.<queue> for all but orchestration."""
    summary_s = runtime["summary_budget_s"] + runtime["external_start_to_close_slack_s"]
    options: dict[Queue, dict[str, Any]] = {}
    for queue in QUEUES:
        if queue not in runtime["activity_retry"]:
            continue  # a Plan recorded before the queue existed schedules nothing on it
        retry = runtime["activity_retry"][queue]
        match queue:
            case "vlm" | "d3":
                seconds = (
                    math.ceil(items / runtime[f"{queue}_concurrency_per_document"])
                    * runtime[f"{queue}_request_deadline_s"]["total"]
                    * runtime["retry"]["max_attempts"]
                    + runtime["external_start_to_close_slack_s"]
                )
            case "summary":
                seconds = summary_s
            case _:
                seconds = runtime["start_to_close_s"][queue]
        options[queue] = {
            "task_queue": task_queue(deployment, queue),
            "start_to_close_timeout": timedelta(seconds=seconds),
            "retry_policy": RetryPolicy(
                initial_interval=timedelta(seconds=retry["initial_s"]),
                backoff_coefficient=retry["multiplier"],
                maximum_interval=timedelta(seconds=retry["cap_s"]),
                maximum_attempts=retry["max_attempts"],
                non_retryable_error_types=[FAILURE_TYPE],
            ),
        }
        if queue != "orchestration":
            options[queue]["heartbeat_timeout"] = timedelta(
                seconds=runtime["heartbeat_timeout_s"][queue]
            )
    return options


@workflow.defn(name=WORKFLOW)
class PaperPdfWorkflow:
    def __init__(self) -> None:
        self._seq = 0
        self._sending: asyncio.Future[None] | None = None
        self._delivered = True  # whether the last report sent reached the receiver
        self._stage_started: dict[str, Any] = {}
        self._progress = ChunkProgress(self._summary_report)

    @workflow.run
    async def run(self, start: Any) -> dict[str, Any]:
        """Returns {"outcome": "complete" | "failed", "manifest_ref": result or failure key}, with
        "candidate" (admission spec §7.3) when complete and "error", the failed status report's
        error block, when failed."""
        info = workflow.info()
        self._start = start
        stage: Stage = "prepare"
        inventory: InventoryRef | None = None
        orchestration = _BOOTSTRAP
        try:
            self._report("prepare", "running")
            plan = await self._call(
                "prepare", PrepareInput(start, info.run_id), Plan, orchestration
            )
            self._report("prepare", "succeeded")
            # The queues of the version this workflow started on, whatever its input says.
            deployment = info.task_queue.rpartition(".")[0]
            options = activity_options(plan.runtime, deployment)
            orchestration, inference = options["orchestration"], options["inference"]

            stage = "parse"
            uid = start["document_uid"]
            pages = Progress(0, plan.page_count, "pages")
            self._report("parse", "running", pages)
            groups: list[GroupRef] = []
            for group_pages in plan.groups:
                group_input = GroupInput(uid, plan.source_key, plan.source_sha256, group_pages)
                groups.append(await self._call("parse_group", group_input, GroupRef, inference))
                pages = Progress(group_pages[1], plan.page_count, "pages")
                self._report("parse", "running", pages)
            assemble_input = AssembleInput(uid, plan.source_key, plan.source_sha256, groups)
            assembly = await self._call("assemble", assemble_input, Registered, inference)
            self._report("parse", "succeeded", pages)

            stage = "enrich"
            inventory_input = InventoryInput(
                uid, plan.source_key, plan.source_sha256, groups, assembly
            )
            inventory = await self._call("inventory", inventory_input, InventoryRef, orchestration)
            self._report("enrich", "running")  # items done are counted only as enrich ends (#636)
            # #108 screening goes here, before any enrichment.
            enrich_input = EnrichInput(uid, inventory, info.workflow_id, info.run_id)
            external = activity_options(plan.runtime, deployment, inventory.items)
            local, vlm, summary = await asyncio.gather(
                self._call("enrich_local", enrich_input, list[OutcomeRef], inference),
                self._call("enrich_vlm", enrich_input, list[OutcomeRef], external["vlm"]),
                summarize(enrich_input, plan.runtime, external["summary"], self._progress),
            )
            outcomes = local + vlm + summary
            enriched = Progress(len(outcomes), inventory.items, "items")
            if plan.check:
                check_input = CheckInput(enrich_input, outcomes)
                outcomes += await self._call("check", check_input, list[OutcomeRef], external["d3"])
            self._report("enrich", "succeeded", enriched)

            stage = "finalize"
            self._report("finalize", "running")
            finalize_input = FinalizeInput(start, plan, groups, assembly, inventory, outcomes)
            done = await self._call("finalize", finalize_input, Finalized, orchestration)
            self._report("finalize", "succeeded", manifest_ref=done.ref, candidate=done.candidate)
            outcome = {"outcome": "complete", "manifest_ref": done.ref, "candidate": done.candidate}
        except ActivityError as err:
            self._progress.stop()  # a summary still running reports nothing after this
            details = _failure_details(err)
            error = error_block(
                details,
                occurred_at=_rfc3339(workflow.now()),
                support_ref=f"temporal:{info.workflow_id}/{info.run_id}",
            )
            failure = FailureInput(
                info.workflow_id, start, stage, details["cause"], error,
                inventory.ref if inventory else None,
            )  # fmt: skip
            ref = await self._call("register_failure", failure, str, orchestration)
            self._report(stage, "failed", manifest_ref=ref, error=error)
            outcome = {"outcome": "failed", "manifest_ref": ref, "error": error}
        if self._sending:
            await self._sending
        return outcome

    @workflow.signal(name=SUMMARY_PROGRESS)
    def summary_progress(self, done: int) -> None:
        """A summary_chunks child's count of the plan's chunks done (#389)."""
        if self._progress.unit == "chunks":  # a cancelled child's late signal counts no requests
            self._progress.reached(done)

    @workflow.signal(name=SUMMARY_OVERVIEW_PROGRESS)
    def summary_overview_progress(self, done: int) -> None:
        """The summary_overview Activity's count of its requests answered (#396)."""
        self._progress.reached(done)

    def _summary_report(self, done: int, total: int) -> None:
        unit = self._progress.unit
        workflow.logger.info("stage enrich: %s of %s summary %s done", done, total, unit)
        self._report("enrich", "running", Progress(done, total, unit))

    async def _call(self, name: str, arg: Any, result_type: type[T], options: dict[str, Any]) -> T:
        return await workflow.execute_activity(name, arg, result_type=result_type, **options)

    def _report(
        self,
        stage: Stage,
        state: State,
        progress: Progress | None = None,
        manifest_ref: str | None = None,
        error: dict[str, Any] | None = None,
        candidate: dict[str, Any] | None = None,
    ) -> None:
        """Build the report here (seq, workflow time) so that every resend is identical, and
        queue it behind the previous one so that reports leave in seq order."""
        info = workflow.info()
        if state == "running":
            if stage not in self._stage_started:  # later reports of the stage carry progress
                self._stage_started[stage] = workflow.now()
                workflow.logger.info("stage %s running", stage)
        else:
            if error:  # the reason code only: a platform error's message is an exception's text
                workflow.logger.warning("stage %s %s: %s", stage, state, error["reason"])
            else:
                workflow.logger.info("stage %s %s", stage, state)
            if stage in self._stage_started:  # a stage can fail before it reports running
                seconds = (workflow.now() - self._stage_started[stage]).total_seconds()
                workflow.metric_meter().create_histogram_float(
                    STAGE_DURATION, "Wall time per status stage", "s"
                ).with_additional_attributes(
                    {"stage": stage, "tier": tier(info.priority.priority_key)}
                ).record(seconds)
        self._seq += 1
        version = self._start.get("adopted_version") if isinstance(self._start, dict) else None
        report = StatusReport(
            request_id=info.workflow_id,
            attempt_id=info.run_id,
            seq=self._seq,
            stages_version=STAGES_VERSION,
            stage=stage,
            state=state,
            progress=progress,
            message=error["message"] if error else "",
            method_version=version if isinstance(version, str) else "",
            manifest_ref=manifest_ref,
            observed_at=_rfc3339(workflow.now()),
            error=error,
            candidate=candidate,
            due_at=self._progress.due_at,
        )
        self._sending = asyncio.ensure_future(self._send(self._sending, report))

    async def _send(self, previous: asyncio.Future[None] | None, report: StatusReport) -> None:
        if previous:
            await previous
        if not self._delivered and report.seq < self._seq:
            return  # receiver unreachable: skip to the newest report instead of a budget each
        try:
            # The Activity spends the report budget itself; Temporal retries only lost workers.
            self._delivered = await workflow.execute_activity(
                "report",
                report,
                start_to_close_timeout=timedelta(minutes=5),
                retry_policy=RetryPolicy(maximum_attempts=3),
                result_type=bool,
            )
        except ActivityError:
            self._delivered = False
            workflow.logger.warning("status report seq %s abandoned", report.seq)


@workflow.defn(name=SUMMARY_CHUNKS)
class SummaryChunksWorkflow:
    """A batch of a large summary plan's chunks, run by summarize() as a child workflow so that
    no history passes Temporal's event warning (#374). Every family's orchestration worker
    registers it."""

    @workflow.run
    async def run(self, input: ChunksInput) -> bool:
        """As run_chunks, signalling the parent SUMMARY_PROGRESS where an inline summary would
        report, from the parent's last report on (input.since)."""
        info = workflow.info()
        deployment = info.task_queue.rpartition(".")[0]
        options = activity_options(input.runtime, deployment)["summary"]
        signals: list[asyncio.Future[None]] = []

        async def signal(done: int) -> None:
            if info.parent is None:  # started on its own, as no workflow of ours does
                return
            parent = workflow.get_external_workflow_handle(
                info.parent.workflow_id, run_id=info.parent.run_id
            )
            try:
                await parent.signal(SUMMARY_PROGRESS, done)
            except Exception as err:  # a parent that ended: progress is lost, the chunks are not
                workflow.logger.warning("summary progress signal failed: %s", type(err).__name__)

        def send(done: int, total: int) -> None:
            signals.append(asyncio.ensure_future(signal(done)))

        plan = input.plan
        progress = ChunkProgress(
            send, every_s=plan.report_every_s, total=plan.chunks, done=input.first,
            sent=input.first, since=input.since,
        )  # fmt: skip
        indices = range(input.first, input.last)
        complete = await run_chunks(
            input.enrich, plan, indices, input.runtime, options, progress.chunk_done
        )
        await asyncio.gather(*signals)
        return complete


def _failure_details(err: ActivityError) -> dict[str, Any]:
    cause = err.cause
    if isinstance(cause, ApplicationError) and cause.type == FAILURE_TYPE and cause.details:
        return cause.details[0]
    # Retries exhausted, timeouts and bugs: a platform failure that a redispatch may cure.
    return ProcessingFailure(
        "platform",
        "platform",
        "PLATFORM_ERROR",
        str(cause or err),
        retryable=True,
        metadata={"activity": err.activity_type or ""},
    ).details()


def _rfc3339(moment: Any) -> str:
    return moment.isoformat().replace("+00:00", "Z")
