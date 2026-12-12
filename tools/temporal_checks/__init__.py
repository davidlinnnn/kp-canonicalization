"""On-site checks of a deployed Temporal (#569), run from kp-canonicalization's development
environment: `python -m tools.temporal_checks.priority` and `... .routing`.

Each connects to TEMPORAL_ADDRESS and TEMPORAL_NAMESPACE the way the platform's roles do (deployment
document § 1), creates only things named with its own prefix and a fresh run id, deletes them
before it ends, prints one verdict line starting PASS or FAIL with what it measured, and exits 0
or 1; 2, with one line on stderr, when it cannot start (a variable missing, a namespace that does
not exist or that Temporal refuses to describe or list, a namespace it must not run in); 130 on
Ctrl-C, after its verdict.
"""

import asyncio
import uuid
from collections.abc import Mapping

from temporalio.api.common.v1 import WorkflowExecution
from temporalio.api.workflowservice.v1 import (
    DeleteWorkflowExecutionRequest,
    DescribeNamespaceRequest,
)
from temporalio.client import Client
from temporalio.service import RPCError, RPCStatusCode

VARIABLES = ("TEMPORAL_ADDRESS", "TEMPORAL_NAMESPACE")


def connection(environ: Mapping[str, str]) -> tuple[str, str]:
    """(address, namespace). Raises ValueError naming each variable that is unset or empty:
    unlike the worker, a check never defaults to a local server, which would pass in its place."""
    missing = [name for name in VARIABLES if not environ.get(name)]
    if missing:
        raise ValueError(
            f"set {' and '.join(missing)}: the Temporal frontend and namespace to check"
        )
    return environ["TEMPORAL_ADDRESS"], environ["TEMPORAL_NAMESPACE"]


def new_run_id() -> str:
    return uuid.uuid4().hex[:8]


async def missing_namespace(client: Client) -> str | None:
    """The line to print when Temporal has no namespace of that name (a worker asks the same
    when it starts); None when it has."""
    try:
        await client.workflow_service.describe_namespace(
            DescribeNamespaceRequest(namespace=client.namespace)
        )
    except RPCError as error:
        if error.status != RPCStatusCode.NOT_FOUND:
            raise
        target = client.service_client.config.target_host
        return f"namespace {client.namespace} does not exist at {target}"
    return None


def cannot_start(error: RPCError, client: Client) -> str:
    """The line for a call Temporal refused before the check made anything."""
    target = client.service_client.config.target_host
    return f"cannot start in namespace {client.namespace} at {target}: {why(error)}"


def why(error: BaseException) -> str:
    """An exception as a verdict line gives it."""
    if isinstance(error, asyncio.CancelledError):
        return "interrupted"
    return f"{type(error).__name__}: {error}"


async def delete_workflows(client: Client, workflow_ids: list[str]) -> list[str]:
    """Deletes each workflow, terminating one still open; returns those Temporal refused."""
    refused = []
    for workflow_id in workflow_ids:
        try:
            await client.workflow_service.delete_workflow_execution(
                DeleteWorkflowExecutionRequest(
                    namespace=client.namespace,
                    workflow_execution=WorkflowExecution(workflow_id=workflow_id),
                )
            )
        except RPCError as error:
            if error.status != RPCStatusCode.NOT_FOUND:  # never started: nothing to delete
                refused.append(f"{workflow_id} ({error.message})")
    return refused
