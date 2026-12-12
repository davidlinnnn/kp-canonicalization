"""The routing check (#178's P8, #137): once a Worker Deployment's current version moves to a new
build, does Temporal read its routingConfigUpdateState COMPLETED? temporalio/temporal#11842
reports it stuck IN_PROGRESS on a task queue that serves a workflow and its Activities, the shape
of the orchestration queue. #178 measured it on a local dev server
(docs/validation/178/mixed_queue_probe.py); this runs it against TEMPORAL_ADDRESS and
TEMPORAL_NAMESPACE.

    python -m tools.temporal_checks.routing

Run it in a namespace of its own, not the platform's: the platform's promoter retires every
Worker Deployment that is not on the deployment values' `profiles`, so it would make this one
unversioned and delete it mid-check. It refuses (exit 2) a namespace that lists a Worker
Deployment without its prefix. That guard sees only what has polled: in the platform's namespace
before any platform worker has polled, the list is empty and the check proceeds. Give the
namespace the platform namespace's dynamic config. A Worker Deployment with its prefix that an
earlier run left (killed, or its clean-up stopped) it names on stderr, with the commands that
remove it, and goes on; it does not remove it, since it cannot tell it from a run still going.

It creates the Worker Deployment kp-check-routing-<run id> with one task queue,
<deployment>.orchestration, serving a Pinned workflow and its Activity. Build r1 polls and
becomes current by the promoter's call, retried until Temporal has the version; a workflow runs.
Build r2 polls beside it and becomes current; the check reads the deployment until the state is
COMPLETED, for at most 60 s; another workflow runs. PASS: the first workflow ran on r1, the
state read COMPLETED within the limit with r2 current, the second workflow ran on r2.

Then it deletes what it made: its two workflows; with its workers stopped, it sets the
deployment unversioned, deletes each version, skipping drainage (no workflow of it is open), and
deletes the deployment. Temporal refuses a version's deletion until it forgets the version's
pollers (matching.PollerHistoryTTL, 5 minutes by default), so this takes minutes; it gives up
after 10. When it gives up, or the clean-up stops (an error, Ctrl-C), it still prints the
verdict, and on stderr "left behind in <namespace>: Worker Deployment <name> ..." with what may
be left.
"""

import argparse
import asyncio
import os
import sys
import time
from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any

from temporalio import activity, workflow
from temporalio.api.deployment.v1 import WorkerDeploymentVersion as VersionMessage
from temporalio.api.enums.v1 import RoutingConfigUpdateState
from temporalio.api.workflowservice.v1 import (
    DeleteWorkerDeploymentRequest,
    DeleteWorkerDeploymentVersionRequest,
    DescribeWorkerDeploymentRequest,
    ListWorkerDeploymentsRequest,
    SetWorkerDeploymentCurrentVersionRequest,
)
from temporalio.client import Client
from temporalio.common import VersioningBehavior, WorkerDeploymentVersion
from temporalio.service import RPCError, RPCStatusCode
from temporalio.worker import UnsandboxedWorkflowRunner, Worker, WorkerDeploymentConfig

from tools.temporal_checks import (
    cannot_start,
    connection,
    delete_workflows,
    missing_namespace,
    new_run_id,
    why,
)

PREFIX = "kp-check-routing-"
BUILDS = ("r1", "r2")
COMPLETED = RoutingConfigUpdateState.ROUTING_CONFIG_UPDATE_STATE_COMPLETED
LIMIT_S = 60.0  # each wait of the check
CLEANUP_S = 600.0


@workflow.defn(name="kp-check-routing", versioning_behavior=VersioningBehavior.PINNED)
class Which:
    @workflow.run
    async def run(self) -> str:
        # No task_queue: the Activity runs on the workflow's queue, as Orchestration's do.
        return await workflow.execute_activity(
            "kp-check-routing-build", start_to_close_timeout=timedelta(seconds=60)
        )


def names(run: str) -> tuple[str, str]:
    """(Worker Deployment, its task queue)."""
    deployment = PREFIX + run
    return deployment, f"{deployment}.orchestration"


def workflow_ids(run: str) -> list[str]:
    """The workflow run before the switch, and the one after it."""
    return workflow_ids_of(names(run)[0])


def workflow_ids_of(deployment: str) -> list[str]:
    return [f"{deployment}-before", f"{deployment}-after"]


def foreign(deployments: Sequence[str]) -> list[str]:
    """The Worker Deployments this check did not make."""
    return [d for d in deployments if not d.startswith(PREFIX)]


def removal(deployment: str) -> list[str]:
    """The CLI commands that remove what a run of this check left (TEMPORAL_ADDRESS and
    TEMPORAL_NAMESPACE give the CLI its connection, as they give the check)."""
    name = f"--deployment-name {deployment}"
    return [
        *(f"temporal workflow delete --workflow-id {w} --yes" for w in workflow_ids_of(deployment)),
        f"temporal worker deployment set-current-version {name} --unversioned --yes",
        *(
            f"temporal worker deployment delete-version {name} --build-id {b} --skip-drainage"
            for b in BUILDS
        ),
        f"temporal worker deployment delete --name {deployment}",
    ]


def failures(readings: Mapping[str, Any]) -> list[str]:
    """One line per reading that fails, each starting with the reading's name."""
    out = []
    if readings["before"] != "r1":
        out.append(f"before: the workflow before the switch ran on {readings['before']}, not r1")
    if readings["completed_s"] is None:
        out.append(
            f"state: routingConfigUpdateState read {readings.get('state')} for {LIMIT_S:.0f} s "
            "after the switch, never COMPLETED"
        )
    if readings["current"] != "r2":
        out.append(f"current: the current build read {readings['current']}, not r2")
    if readings["after"] != "r2":
        out.append(f"after: the workflow after the switch ran on {readings['after']}, not r2")
    return out


def worker(client: Client, run: str, build: str) -> Worker:
    deployment, queue = names(run)

    @activity.defn(name="kp-check-routing-build")
    async def which_build() -> str:
        return build

    return Worker(
        client,
        task_queue=queue,
        workflows=[Which],
        activities=[which_build],
        workflow_runner=UnsandboxedWorkflowRunner(),
        deployment_config=WorkerDeploymentConfig(
            WorkerDeploymentVersion(deployment, build),
            use_worker_versioning=True,
            default_versioning_behavior=VersioningBehavior.PINNED,
        ),
    )


async def set_current(client: Client, deployment: str, build: str) -> None:
    """The promoter's call (an empty build sets the deployment unversioned), retried while
    Temporal does not have the build's version yet; the last refusal after LIMIT_S."""
    deadline = time.monotonic() + LIMIT_S
    while True:
        try:
            await client.workflow_service.set_worker_deployment_current_version(
                SetWorkerDeploymentCurrentVersionRequest(
                    namespace=client.namespace, deployment_name=deployment, build_id=build
                )
            )
            return
        except RPCError:
            if time.monotonic() > deadline:
                raise
            await asyncio.sleep(0.5)


async def describe(client: Client, deployment: str):
    described = await client.workflow_service.describe_worker_deployment(
        DescribeWorkerDeploymentRequest(namespace=client.namespace, deployment_name=deployment)
    )
    return described.worker_deployment_info


async def listed(client: Client) -> list[str]:
    found, token = [], b""
    while True:
        page = await client.workflow_service.list_worker_deployments(
            ListWorkerDeploymentsRequest(namespace=client.namespace, next_page_token=token)
        )
        found += [d.name for d in page.worker_deployments]
        token = page.next_page_token
        if not token:
            return found


async def measure(client: Client, run: str, readings: dict[str, Any]) -> None:
    deployment, queue = names(run)
    before, after = workflow_ids(run)
    timeout = timedelta(seconds=LIMIT_S)
    async with worker(client, run, "r1"):
        await set_current(client, deployment, "r1")
        readings["before"] = await client.execute_workflow(
            Which.run, id=before, task_queue=queue, execution_timeout=timeout
        )
        async with worker(client, run, "r2"):
            await set_current(client, deployment, "r2")
            switched = time.monotonic()
            while time.monotonic() - switched <= LIMIT_S:
                info = await describe(client, deployment)
                readings["current"] = info.routing_config.current_deployment_version.build_id
                state = RoutingConfigUpdateState.Name(info.routing_config_update_state)
                readings["state"] = state.removeprefix("ROUTING_CONFIG_UPDATE_STATE_")
                if info.routing_config_update_state == COMPLETED:
                    readings["completed_s"] = round(time.monotonic() - switched, 1)
                    break
                await asyncio.sleep(0.2)
            readings["after"] = await client.execute_workflow(
                Which.run, id=after, task_queue=queue, execution_timeout=timeout
            )


async def clean_up(client: Client, run: str, left: dict[str, str]) -> None:
    """Deletes the workflows, the versions and the deployment. `left` names what may still be
    there after each step, so a clean-up that stops or gives up reports it."""
    deployment, _ = names(run)
    left["deployment"] = f"Worker Deployment {deployment}"
    left["workflows"] = f"workflows {workflow_ids(run)}"
    refused = await delete_workflows(client, workflow_ids(run))
    if refused:
        left["workflows"] = f"workflows {refused}"
    else:
        del left["workflows"]
    try:
        info = await describe(client, deployment)
    except RPCError as missing:
        if missing.status == RPCStatusCode.NOT_FOUND:
            del left["deployment"]
            return
        raise
    builds = {v.deployment_version.build_id for v in info.version_summaries}
    left["deployment"] = f"Worker Deployment {deployment} with versions {sorted(builds)}"
    if info.routing_config.current_deployment_version.build_id:
        await set_current(client, deployment, "")
    print(
        f"cleaning up {deployment}: Temporal deletes a version once it forgets its pollers "
        "(matching.PollerHistoryTTL, 5 minutes by default)",
        file=sys.stderr,
    )
    deadline = time.monotonic() + CLEANUP_S
    while time.monotonic() < deadline:
        for build in sorted(builds):
            try:
                await client.workflow_service.delete_worker_deployment_version(
                    DeleteWorkerDeploymentVersionRequest(
                        namespace=client.namespace,
                        deployment_version=VersionMessage(
                            deployment_name=deployment, build_id=build
                        ),
                        skip_drainage=True,
                    )
                )
            except RPCError as refusal:
                if refusal.status != RPCStatusCode.FAILED_PRECONDITION:
                    raise
                continue
            builds.discard(build)
            left["deployment"] = f"Worker Deployment {deployment} with versions {sorted(builds)}"
        if not builds:
            await client.workflow_service.delete_worker_deployment(
                DeleteWorkerDeploymentRequest(
                    namespace=client.namespace, deployment_name=deployment
                )
            )
            del left["deployment"]
            return
        await asyncio.sleep(5)


async def run(client: Client, run_id: str | None = None) -> int:
    if line := await missing_namespace(client):
        print(line, file=sys.stderr)
        return 2
    run = run_id or new_run_id()
    deployments = await listed(client)
    others = foreign(deployments)
    if others:
        print(
            f"refused: namespace {client.namespace} holds Worker Deployments {others}. The "
            "platform's promoter retires every Worker Deployment not on `profiles`; run this "
            "check in a namespace of its own",
            file=sys.stderr,
        )
        return 2
    for earlier in deployments:
        print(
            f"an earlier run left {earlier} in {client.namespace}; once no run of this check is "
            "going, these remove it (a version only 5 minutes after its worker stopped):\n  "
            + "\n  ".join(removal(earlier)),
            file=sys.stderr,
        )
    readings: dict[str, Any] = dict.fromkeys(("before", "after", "current", "completed_s", "state"))
    stopped = ""
    left: dict[str, str] = {}
    try:
        await measure(client, run, readings)
    except BaseException as error:  # any failure is the check's FAIL; Ctrl-C too, re-raised
        stopped = f"; stopped: {why(error)}"
        if not isinstance(error, Exception):
            raise
    finally:
        try:
            await clean_up(client, run, left)
        except BaseException as error:  # the verdict and what is left still print
            left["stopped"] = f"(clean-up stopped: {why(error)})"
            if not isinstance(error, Exception):
                raise
        finally:
            report(client, readings, stopped, left)
    return 1 if failures(readings) or stopped else 0


def report(client: Client, readings: Mapping[str, Any], stopped: str, left: dict[str, str]) -> None:
    failed = failures(readings)
    print(
        f"{'FAIL' if failed or stopped else 'PASS'} routing: before the switch ran on "
        f"{readings['before']}, after it on {readings['after']}; current {readings['current']}, "
        f"routingConfigUpdateState {readings['state']} {readings['completed_s']} s after the "
        f"switch; namespace {client.namespace} at {client.service_client.config.target_host}"
        + "".join(f"; {f}" for f in failed)
        + stopped
    )
    if left:
        what = ", ".join(v for k, v in left.items() if k != "stopped")
        stopped_by = f" {left['stopped']}" if "stopped" in left else ""
        print(f"left behind in {client.namespace}: {what}{stopped_by}", file=sys.stderr)


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] = os.environ) -> int:
    argparse.ArgumentParser(
        prog="python -m tools.temporal_checks.routing",
        description="Does a Worker Deployment's routing state read COMPLETED after a switch? "
        "(#569) Run it in a namespace of its own.",
    ).parse_args(argv)
    try:
        address, namespace = connection(environ)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    try:
        return asyncio.run(_main(address, namespace))
    except KeyboardInterrupt:  # the verdict is printed
        return 130


async def _main(address: str, namespace: str) -> int:
    try:
        client = await Client.connect(address, namespace=namespace)
    except RuntimeError as error:
        print(f"FAIL routing: cannot connect to {address}: {error}")
        return 1
    try:
        return await run(client)
    except RPCError as error:  # refused before the check made anything
        print(cannot_start(error, client), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
