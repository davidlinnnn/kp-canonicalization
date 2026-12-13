"""The request's correlation ids on the lines its processing logs (#584).

The request's workflow takes request_id, document_uid, source_revision_id and trace_id from its
start input, and its run id as attempt_id; its summary_chunks children take its ids from the
HEADER Temporal header. Each Activity a workflow schedules gets them in the same header. RequestIds
adds them to a record logged in the workflow (workflow.logger: stage transitions, a failure) or
while an Activity runs, through any logger: in the Activity's own task, and in the threads it
starts with asyncio.to_thread (stages.in_thread), which copy its context. A thread started any
other way, such as docling's pipeline threads, does not have them, nor does a line the platform's
api writes (a status report's line names the request_id only).

Replay matches a scheduled Activity or child by id and type, not by header: a history written
before the header replays with it (tests/test_markdown_workflow.py)."""

import contextvars
import logging
import weakref
from typing import Any

from temporalio import activity, workflow
from temporalio.api.common.v1 import Payload
from temporalio.worker import (
    ActivityInboundInterceptor,
    ExecuteActivityInput,
    ExecuteWorkflowInput,
    Interceptor,
    StartActivityInput,
    StartChildWorkflowInput,
    WorkflowInboundInterceptor,
    WorkflowInterceptorClassInput,
    WorkflowOutboundInterceptor,
)

HEADER = "kp-correlation"
FIELDS = ("request_id", "document_uid", "source_revision_id", "trace_id")

_ids: contextvars.ContextVar[dict[str, str]] = contextvars.ContextVar("kp_correlation")
# A workflow's ids by its instance: read when it logs, gone when the worker drops the instance.
_workflows: "weakref.WeakKeyDictionary[Any, dict[str, str]]" = weakref.WeakKeyDictionary()


class Correlation(Interceptor):
    """A worker's interceptor: workflows pass HEADER on, Activities read it."""

    def intercept_activity(self, next: ActivityInboundInterceptor) -> ActivityInboundInterceptor:
        return _Activity(next)

    def workflow_interceptor_class(
        self, input: WorkflowInterceptorClassInput
    ) -> type[WorkflowInboundInterceptor]:
        return _Workflow


class RequestIds(logging.Filter):
    """Adds the request's correlation ids to a record logged in a workflow or an Activity, and
    to one logged in an Activity the Activity's ids, as temporalio's activity logger does, when
    its logger did not."""

    def filter(self, record: logging.LogRecord) -> bool:
        if activity.in_activity():
            if not getattr(record, "temporal_activity", None):
                info = activity.info()
                record.temporal_activity = {
                    "workflow_id": info.workflow_id,
                    "workflow_run_id": info.workflow_run_id,
                    "activity_type": info.activity_type,
                }
            ids = _ids.get({})
        elif workflow.in_workflow():
            ids = _workflows.get(workflow.instance()) or {}
        else:
            return True
        record.correlation = ids | (getattr(record, "correlation", None) or {})
        return True


class _Activity(ActivityInboundInterceptor):
    async def execute_activity(self, input: ExecuteActivityInput) -> Any:
        if header := input.headers.get(HEADER):
            # Not reset: temporalio logs a failed Activity after this returns, in the same task.
            _ids.set(activity.payload_converter().from_payload(header, dict))
        return await self.next.execute_activity(input)


class _Workflow(WorkflowInboundInterceptor):
    header: Payload | None = None

    def init(self, outbound: WorkflowOutboundInterceptor) -> None:
        super().init(_Outbound(outbound, self))

    async def execute_workflow(self, input: ExecuteWorkflowInput) -> Any:
        # A child has its parent's; the request's own workflow takes them from its start input.
        converter = workflow.payload_converter()
        self.header = input.headers.get(HEADER)
        if self.header is not None:
            ids = converter.from_payload(self.header, dict)
        else:
            start = input.args[0] if input.args and isinstance(input.args[0], dict) else {}
            ids = {k: start[k] for k in FIELDS if isinstance(start.get(k), str)}
            ids["attempt_id"] = workflow.info().run_id
            self.header = converter.to_payload(ids)
        _workflows[workflow.instance()] = ids
        return await super().execute_workflow(input)


class _Outbound(WorkflowOutboundInterceptor):
    def __init__(self, next: WorkflowOutboundInterceptor, inbound: _Workflow) -> None:
        super().__init__(next)
        self._inbound = inbound

    def start_activity(self, input: StartActivityInput) -> workflow.ActivityHandle[Any]:
        self._add(input)
        return super().start_activity(input)

    async def start_child_workflow(
        self, input: StartChildWorkflowInput
    ) -> workflow.ChildWorkflowHandle[Any, Any]:
        self._add(input)
        return await super().start_child_workflow(input)

    def _add(self, input: StartActivityInput | StartChildWorkflowInput) -> None:
        if self._inbound.header is not None:
            input.headers = {**input.headers, HEADER: self._inbound.header}
