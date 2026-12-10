"""summarize(): the Document Summary's orchestration in workflow code, for every format's
workflow (#155). It runs the summary Activities of kp_canonicalization.stages.summary under one
workflow timer of the plan's budget_s; what the summary says is the method package's."""

import asyncio
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import Priority
from temporalio.exceptions import ActivityError, ApplicationError, ChildWorkflowError

with workflow.unsafe.imports_passed_through():
    from kp_canonicalization.stages import (
        FAILURE_TYPE,
        ChunkInput,
        ChunksInput,
        EnrichInput,
        OutcomeRef,
        OverviewInput,
        SummaryPlan,
    )

SUMMARY_CHUNKS = "summary_chunks"  # the child workflow type that runs a batch of chunks (#374)
# The signal a summary_chunks child sends its parent: the number of the plan's chunks done (#389).
SUMMARY_PROGRESS = "summary_progress"
# The signal the summary_overview Activity sends its workflow: the overview's requests answered.
SUMMARY_OVERVIEW_PROGRESS = "summary_overview_progress"


@dataclass
class ChunkProgress:
    """The summary's progress in `unit` (#389): chunks, then the overview's requests (#396).
    chunk_done() after each chunk that returns calls send(done, total) when report_every_s or more
    of workflow time has passed since `since`, the last send or the summary's start; flush() sends
    whatever completed since the last send. A plan without report_every_s sends nothing. due_at
    is the latest the summary's overview may end (RFC 3339), once start() has the plan.
    overview() counts the overview's requests from 0 instead. stop() ends the sending: after the
    overview, or when the stage failed."""

    send: Callable[[int, int], None]
    every_s: float = 0.0
    unit: str = "chunks"
    total: int = 0
    done: int = 0
    sent: int = 0
    since: float = 0.0
    due_at: str | None = None
    ended: bool = False

    def start(self, plan: SummaryPlan, started: float, slack_s: float) -> None:
        self.every_s, self.total, self.since = plan.report_every_s, plan.chunks, started
        # the overview's latest end: what is left of the budget, at least its share, plus slack
        due = started + plan.budget_s + plan.overview_share_s + slack_s
        self.due_at = datetime.fromtimestamp(due, UTC).isoformat().replace("+00:00", "Z")

    def chunk_done(self) -> None:
        self.done += 1
        if self.every_s and workflow.time() - self.since >= self.every_s:
            self.flush()

    def overview(self, requests: int) -> None:
        self.unit, self.total, self.done, self.sent = "requests", requests, 0, 0

    def reached(self, done: int) -> None:
        """A count already spaced by its sender (a child, the overview Activity): sent at once
        when higher than the last sent, so a retried overview's lower count sends nothing."""
        self.done = max(self.done, done)
        self.flush()

    def stop(self) -> None:
        self.ended = True

    def flush(self) -> None:
        if self.every_s and self.done > self.sent and not self.ended:
            self.since, self.sent = workflow.time(), self.done
            self.send(self.done, self.total)


def _processing_failure(error: BaseException) -> bool:
    cause = error.cause if isinstance(error, ActivityError) else None
    return isinstance(cause, ApplicationError) and cause.type == FAILURE_TYPE


async def run_chunks(
    input: EnrichInput,
    plan: SummaryPlan,
    indices: Iterable[int],
    runtime: dict[str, Any],
    options: dict[str, Any],
    done: Callable[[], None],
) -> bool:
    """summary_chunk for each of indices, at most summary_concurrency_per_document at once, each
    with fairness key document_uid, calling done() after each chunk that returns. True when every
    chunk returned; a chunk that failed for good after its retries makes it False. A chunk's
    ProcessingFailure (ApplicationError of FAILURE_TYPE) is raised. Cancelled, it cancels the
    chunks it started and waits for them."""
    fair = {
        **options,
        "priority": Priority(
            priority_key=workflow.info().priority.priority_key,
            fairness_key=input.document_uid,
        ),
    }
    gate = asyncio.Semaphore(runtime["summary_concurrency_per_document"])

    async def chunk(index: int) -> None:
        async with gate:
            await workflow.execute_activity("summary_chunk", ChunkInput(input, plan, index), **fair)
        done()

    tasks = [asyncio.ensure_future(chunk(index)) for index in indices]
    try:
        if tasks:
            await asyncio.wait(tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    complete = True
    for task in tasks:
        error = task.exception()
        if error is None:
            continue
        if _processing_failure(error):
            raise error
        complete = False
    return complete


async def _in_children(
    input: EnrichInput, plan: SummaryPlan, runtime: dict[str, Any], progress: ChunkProgress
) -> bool:
    """The plan's chunks in child workflows of plan.chunks_per_child, one after another, so that
    each history stays below Temporal's event warning; as run_chunks. Each child starts its
    progress clock at progress.since and signals SUMMARY_PROGRESS instead of calling send."""
    info = workflow.info()
    complete = True
    for first in range(0, plan.chunks, plan.chunks_per_child):
        last = min(first + plan.chunks_per_child, plan.chunks)
        try:
            complete &= await workflow.execute_child_workflow(
                SUMMARY_CHUNKS,
                ChunksInput(input, plan, first, last, runtime, progress.since),
                id=f"{info.workflow_id}/summary/{info.run_id}/{first}",
                result_type=bool,
            )
            progress.done = max(progress.done, last)  # its chunks after its last signal ended too
        except ChildWorkflowError as err:
            if isinstance(err.cause, ActivityError):  # a chunk's ProcessingFailure
                # its own cause kept: an ActivityError's cause is its __cause__
                raise err.cause from err.cause.cause
            raise
    return complete


async def summarize(
    input: EnrichInput, runtime: dict[str, Any], options: dict[str, Any], progress: ChunkProgress
) -> list[OutcomeRef]:
    """The Document Summary's OutcomeRef, from the Activities
    summary_sections, then summary_chunk per chunk (run_chunks), then summary_overview, all with
    options. A plan of more than its chunks_per_child chunks runs them in summary_chunks child
    workflows of that many chunks each, one after another, on this workflow's task queue (#374).
    progress is started with the plan and told of each chunk done; before summary_overview, when
    the chunks ran the plan's report_every_s or more, it sends what completed since its last
    send; then it counts the overview's requests (the SUMMARY_OVERVIEW_PROGRESS signal) until
    summary_overview ends.

    When the plan's budget_s (from summary_sections' start) runs out before every
    chunk returned, the rest are cancelled (with their child workflow) and summary_overview is
    told the chunks are incomplete; a chunk that failed for good after its retries, or a child
    that ended otherwise, counts as incomplete too. A chunk's ProcessingFailure is raised as its
    ActivityError, failing the document.
    summary_overview gets what is left of it, or the plan's overview_share_s when that is more,
    and a start-to-close timeout of that plus external_start_to_close_slack_s.
    """
    started = workflow.time()
    plan = await workflow.execute_activity(
        "summary_sections", input, result_type=SummaryPlan, **options
    )
    if plan.outcome is not None:
        return [plan.outcome]
    deadline = started + plan.budget_s
    progress.start(plan, started, runtime["external_start_to_close_slack_s"])
    if 0 < plan.chunks_per_child < plan.chunks:
        chunks = _in_children(input, plan, runtime, progress)
    else:
        chunks = run_chunks(input, plan, range(plan.chunks), runtime, options, progress.chunk_done)
    task = asyncio.ensure_future(chunks)
    done, _ = await asyncio.wait([task], timeout=max(0.0, deadline - workflow.time()))
    if not done:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        complete = False
    elif (error := task.exception()) is None:
        complete = task.result()
    elif _processing_failure(error):
        raise error
    else:
        complete = False
    # After chunks that ran report_every_s or more, the overview starts from a fresh report; a
    # shorter summary adds none.
    if workflow.time() - started >= plan.report_every_s:
        progress.reached(plan.chunks if complete else progress.done)
    progress.overview(plan.overview_requests)
    left = max(plan.overview_share_s, deadline - workflow.time())
    timeout = timedelta(seconds=left + runtime["external_start_to_close_slack_s"])
    try:
        outcome = await workflow.execute_activity(
            "summary_overview",
            OverviewInput(input, plan, complete, left, workflow.time() - progress.since),
            result_type=OutcomeRef,
            **{**options, "start_to_close_timeout": timeout},
        )
    finally:
        progress.stop()  # a signal of an attempt that timed out reports nothing after this
    return [outcome]
