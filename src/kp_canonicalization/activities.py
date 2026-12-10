"""The Temporal wrappers every family shares (#131, #350): the base that adds heartbeats,
cancellation and the runtime to a stage body, and the vlm and summary Activities. Free of
docling and pypdfium, so that any family's worker may import it. ProcessingFailure crosses
Temporal as a non-retryable ApplicationError whose details the workflow turns into the failure
report."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import timedelta
from typing import Any, TypeVar

from temporalio import activity
from temporalio.exceptions import ApplicationError

from kp_canonicalization import metrics
from kp_canonicalization.ports.status_reporter import StatusReport
from kp_canonicalization.stages import (
    FAILURE_TYPE,
    ChunkInput,
    EnrichInput,
    FailureInput,
    OutcomeRef,
    OverviewInput,
    Ports,
    ProcessingFailure,
    Runtime,
    SummaryPlan,
    enrich_vlm,
    finalize,
    report,
    summary,
)
from kp_canonicalization.summarize import SUMMARY_OVERVIEW_PROGRESS
from kp_canonicalization.workflow import tier

VLM_SLOTS = 5  # #93 §7: documents in VLM enrichment at once per worker
SUMMARY_SLOTS = 5  # #93 §7: summary Activities (a chunk each) at once per worker
# Activities that are status stages: the workflow times them, not stage_duration.
STATUS_STAGES = ("prepare", "parse", "finalize")

T = TypeVar("T")


class Activities:
    def __init__(self, ports: Ports, runtime: Runtime) -> None:
        self.ports = replace(ports, heartbeat=activity.heartbeat, progress=signal_progress)
        self.runtime = runtime

    async def _run(self, body: Callable[..., Awaitable[T]], input: Any) -> T:
        info = activity.info()
        label = current_tier()
        age = (info.started_time - info.current_attempt_scheduled_time).total_seconds()
        metrics.queue_age.labels(info.task_queue, label).observe(age)
        started = self.ports.clock.monotonic()
        heartbeat = asyncio.create_task(self._heartbeat())
        try:
            result = await body(input, self.ports, self.runtime)
            if info.activity_type not in STATUS_STAGES:
                metrics.stage_duration.labels(info.activity_type, label).observe(
                    self.ports.clock.monotonic() - started
                )
            return result
        except ProcessingFailure as failure:
            # Never source_facts: they hold file names (#348); stages keep them out of message too.
            activity.logger.warning(
                "%s: %s (cause %s) %s", failure.reason, failure.message, failure.cause,
                failure.metadata,
            )  # fmt: skip
            raise ApplicationError(
                failure.message, failure.details(), type=FAILURE_TYPE, non_retryable=True
            ) from failure
        finally:
            heartbeat.cancel()

    async def _heartbeat(self) -> None:
        while True:
            activity.heartbeat()
            await asyncio.sleep(self.runtime.settings["heartbeat_interval_s"])


class Reporting(Activities):
    """The orchestration Activities every family's workflow calls besides its own stages."""

    @activity.defn(name="register_failure")
    async def register_failure(self, input: FailureInput) -> str:
        ref = await self._run(finalize.run_failure, input)
        metrics.document_outcomes.labels("failed", current_tier(), input.error["reason"]).inc()
        return ref

    @activity.defn(name="report")
    async def report(self, input: StatusReport) -> bool:
        return await self._run(report.run, input)


class Vlm(Activities):
    @activity.defn(name="enrich_vlm")
    async def enrich_vlm(self, input: EnrichInput) -> list[OutcomeRef]:
        return count_enriched(await self._run(enrich_vlm.run, input))

    def all(self) -> list[Callable[..., Any]]:
        return [self.enrich_vlm]


class Summary(Activities):
    @activity.defn(name="summary_sections")
    async def summary_sections(self, input: EnrichInput) -> SummaryPlan:
        return await self._run(summary.run_sections, input)

    @activity.defn(name="summary_chunk")
    async def summary_chunk(self, input: ChunkInput) -> None:
        return await self._run(summary.run_chunk, input)

    @activity.defn(name="summary_overview")
    async def summary_overview(self, input: OverviewInput) -> OutcomeRef:
        (outcome,) = count_enriched([await self._run(summary.run_overview, input)])
        return outcome

    def all(self) -> list[Callable[..., Any]]:
        return [self.summary_sections, self.summary_chunk, self.summary_overview]


async def signal_progress(done: int) -> None:
    """Signal this Activity's own workflow run SUMMARY_OVERVIEW_PROGRESS with done (#396), through
    the worker's client. A run that ended, or a server that cannot be reached, loses the progress,
    not the Activity."""
    info = activity.info()
    if info.workflow_id is None:  # a standalone Activity, as no workflow of ours starts
        return
    handle = activity.client().get_workflow_handle(info.workflow_id, run_id=info.workflow_run_id)
    try:
        # a server that does not answer delays the overview's next request by 10 s at most
        await handle.signal(SUMMARY_OVERVIEW_PROGRESS, done, rpc_timeout=timedelta(seconds=10))
    except Exception as err:
        activity.logger.warning("summary progress signal failed: %s", type(err).__name__)


def current_tier() -> str:
    return tier(activity.info().priority.priority_key)


def count_enriched(outcomes: list[OutcomeRef]) -> list[OutcomeRef]:
    """Count the items this Activity enriched or checked (not reused) as its stage work."""
    fresh = sum(not outcome.reused for outcome in outcomes)
    metrics.stage_work.labels(activity.info().activity_type, current_tier()).inc(fresh)
    return outcomes
