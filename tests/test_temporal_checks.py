"""The on-site Temporal checks (#569): the priority check (#137, deployment document § 2
"Temporal") and the routing check (#178's P8). What needs no server, then each program against a
Temporal dev server: what it reports and that it leaves nothing behind."""

import asyncio
import shutil
from types import SimpleNamespace
from typing import Any

import pytest
from temporalio.api.workflowservice.v1 import DescribeWorkerDeploymentRequest
from temporalio.client import Client
from temporalio.common import VersioningBehavior, WorkerDeploymentVersion
from temporalio.service import RPCError, RPCStatusCode
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import UnsandboxedWorkflowRunner, Worker, WorkerDeploymentConfig

from kp_canonicalization.workflow import priority as platform_priority
from tools.temporal_checks import connection, priority, routing

ENV = {"TEMPORAL_ADDRESS": "temporal.example:7233", "TEMPORAL_NAMESPACE": "platform-test"}
ONE_PARTITION = [
    "matching.numTaskqueueReadPartitions=1",
    "matching.numTaskqueueWritePartitions=1",
]
FAST = [  # the defaults are minutes (profiles/README.md § Patch)
    'matching.wv.VersionDrainageStatusRefreshInterval="2s"',
    'matching.wv.VersionDrainageStatusVisibilityGracePeriod="2s"',
    'matching.PollerHistoryTTL="5s"',
]


def test_the_connection_comes_from_the_two_variables():
    assert connection(ENV) == ("temporal.example:7233", "platform-test")


@pytest.mark.parametrize("missing", [{}, {"TEMPORAL_ADDRESS": ""}, {"TEMPORAL_NAMESPACE": ""}])
def test_a_missing_variable_is_named_and_nothing_defaults_to_a_local_server(missing):
    with pytest.raises(ValueError) as refused:
        connection({**ENV, **missing} if missing else {})

    absent = [k for k in ENV if not ({**ENV, **missing} if missing else {}).get(k)]
    assert all(name in str(refused.value) for name in absent)


@pytest.mark.parametrize("program", [priority, routing])
def test_either_program_exits_2_without_the_connection(program, capsys):
    assert program.main([], {}) == 2
    err = capsys.readouterr().err
    assert "TEMPORAL_ADDRESS" in err and "TEMPORAL_NAMESPACE" in err


@pytest.mark.parametrize("trials", ["0", "-1", "x"])
def test_the_priority_check_refuses_a_trial_count_below_one(trials):
    with pytest.raises(SystemExit) as refused:
        priority.main(["--trials", trials], ENV)
    assert refused.value.code == 2


def test_the_priority_check_names_everything_it_creates_after_its_run():
    queue, bulk, normal = priority.names("ab12cd34")

    assert queue == "kp-check-priority-ab12cd34"
    assert len(bulk) == priority.BULK and len(normal) == priority.NORMAL
    assert all(w.startswith(f"{queue}-") for w in bulk + normal)
    assert len(set(bulk + normal)) == len(bulk) + len(normal)
    assert priority.names("ef56ab78")[0] != queue


def test_the_positions_of_the_normal_activities_in_run_order():
    order = ["b0", "n0", "b1", "n1", "b2"]

    assert priority.positions(order, ["n0", "n1"]) == [1, 3]
    assert priority.positions(order, ["n0", "n9"]) == [1, None]


@pytest.mark.parametrize(
    ("trials", "passed"),
    [
        ([[1, 2], [1, 2], [1, 2]], True),
        ([[1, 2], [2, 3], [1, 2]], False),  # #131: one trial of three on the default partitions
        ([[1, None]], False),  # a normal Activity that never ran
        ([[2, 1]], True),  # the normal ones share a priority: either may go first
        ([[1, 3]], False),
        ([], False),  # no trial is no evidence
    ],
)
def test_the_priority_verdict_needs_every_normal_activity_first_in_every_trial(trials, passed):
    assert priority.verdict(trials, normal=2) is passed


@pytest.mark.parametrize(
    ("trials", "listed", "failed"),
    [
        ([[1, 2], [2, 1]], 1, []),
        ([[1, 2], [2, 1]], 4, ["partitions"]),  # in order by chance: the queue has 4 partitions
        ([[1, 3]], 1, ["trials"]),
        ([[1, 3]], 4, ["partitions", "trials"]),
        ([[1, 2]], "unknown (Request unauthorized.)", ["partitions"]),
        ([], 1, ["trials"]),
    ],
)
def test_the_priority_check_passes_only_on_one_listed_partition_with_every_trial_held(
    trials, listed, failed
):
    assert [f.split(":")[0] for f in priority.failures(trials, listed)] == failed


def client_at(namespace: str = "platform-test") -> Any:
    """What the checks read of a client before they call Temporal."""
    return SimpleNamespace(
        namespace=namespace, service_client=SimpleNamespace(config=SimpleNamespace(
            target_host="temporal.example:7233"
        ))
    )  # fmt: skip


@pytest.fixture
def routing_offline(monkeypatch):
    """The routing check with Temporal's answers given: an existing namespace with no Worker
    Deployment, and a measurement that passes."""

    async def nothing_missing(client):
        return None

    async def none_listed(client):
        return []

    async def passing(client, run, readings):
        readings.update(before="r1", after="r2", current="r2", state="COMPLETED", completed_s=1.0)

    monkeypatch.setattr(routing, "missing_namespace", nothing_missing)
    monkeypatch.setattr(routing, "listed", none_listed)
    monkeypatch.setattr(routing, "measure", passing)
    return monkeypatch


@pytest.mark.parametrize(
    ("raised", "propagates"),
    [
        (RPCError("Request unauthorized.", RPCStatusCode.PERMISSION_DENIED, b""), False),
        (asyncio.CancelledError(), True),  # Ctrl-C
    ],
)
async def test_a_clean_up_that_stops_still_prints_the_verdict_and_what_it_left(
    routing_offline, capsys, raised, propagates
):
    async def no_workflow_left(client, workflow_ids):
        return []

    async def stops(client, deployment):
        raise raised

    routing_offline.setattr(routing, "delete_workflows", no_workflow_left)
    routing_offline.setattr(routing, "describe", stops)

    if propagates:
        with pytest.raises(type(raised)):
            await routing.run(client_at(), run_id="00aa11bb")
    else:
        assert await routing.run(client_at(), run_id="00aa11bb") == 0

    out, err = capsys.readouterr()
    assert [line.split(" ")[0] for line in out.splitlines()] == ["PASS"]
    left = [line for line in err.splitlines() if line.startswith("left behind")]
    assert left == [
        "left behind in platform-test: Worker Deployment kp-check-routing-00aa11bb "
        f"(clean-up stopped: {routing.why(raised)})"
    ]


async def test_an_interrupted_measurement_still_cleans_up_and_prints_a_fail(
    routing_offline, capsys
):
    cleaned = []

    async def interrupted(client, run, readings):
        readings.update(before="r1")
        raise asyncio.CancelledError()

    async def clean_up(client, run, left):
        cleaned.append(run)

    routing_offline.setattr(routing, "measure", interrupted)
    routing_offline.setattr(routing, "clean_up", clean_up)

    with pytest.raises(asyncio.CancelledError):
        await routing.run(client_at(), run_id="00aa11bb")

    assert cleaned == ["00aa11bb"]
    (verdict,) = capsys.readouterr().out.splitlines()
    assert verdict.startswith("FAIL routing: before the switch ran on r1,")
    assert verdict.endswith("; stopped: interrupted")


def test_the_commands_that_remove_an_earlier_runs_deployment():
    deployment = "kp-check-routing-ab12cd34"

    assert routing.removal(deployment) == [
        f"temporal workflow delete --workflow-id {deployment}-before --yes",
        f"temporal workflow delete --workflow-id {deployment}-after --yes",
        f"temporal worker deployment set-current-version --deployment-name {deployment} "
        "--unversioned --yes",
        f"temporal worker deployment delete-version --deployment-name {deployment} "
        "--build-id r1 --skip-drainage",
        f"temporal worker deployment delete-version --deployment-name {deployment} "
        "--build-id r2 --skip-drainage",
        f"temporal worker deployment delete --name {deployment}",
    ]


async def test_an_earlier_runs_deployment_is_named_with_its_removal_and_the_check_goes_on(
    routing_offline, capsys
):
    earlier = "kp-check-routing-ab12cd34"

    async def earlier_listed(client):
        return [earlier]

    async def clean_up(client, run, left):
        pass

    routing_offline.setattr(routing, "listed", earlier_listed)
    routing_offline.setattr(routing, "clean_up", clean_up)

    assert await routing.run(client_at(), run_id="00aa11bb") == 0

    out, err = capsys.readouterr()
    assert out.startswith("PASS routing:")
    assert earlier in err
    assert all(command in err for command in routing.removal(earlier))


def test_the_routing_check_names_its_own_deployment_and_queue():
    deployment, queue = routing.names("ab12cd34")

    assert deployment == "kp-check-routing-ab12cd34"
    assert queue == f"{deployment}.orchestration"


def test_the_routing_check_sees_every_deployment_that_is_not_its_own():
    assert routing.foreign(["paper-pdf-1", "kp-check-routing-0a1b2c3d", "markdown-1"]) == [
        "paper-pdf-1",
        "markdown-1",
    ]
    assert routing.foreign(["kp-check-routing-0a1b2c3d"]) == []


@pytest.mark.parametrize(
    ("readings", "failed"),
    [
        ({"before": "r1", "after": "r2", "current": "r2", "completed_s": 0.1}, []),
        ({"before": "r1", "after": "r2", "current": "r2", "completed_s": None}, ["state"]),
        ({"before": "r1", "after": "r1", "current": "r2", "completed_s": 0.1}, ["after"]),
        ({"before": None, "after": "r2", "current": "r2", "completed_s": 0.1}, ["before"]),
        ({"before": "r1", "after": "r2", "current": "r1", "completed_s": 0.1}, ["current"]),
    ],
)
def test_the_routing_verdict_names_each_reading_that_fails(readings, failed):
    assert [f.split(":")[0] for f in routing.failures(readings)] == failed


async def dev_server(*values: str):
    return await WorkflowEnvironment.start_local(
        dev_server_existing_path=shutil.which("temporal"),
        dev_server_extra_args=[a for v in values for a in ("--dynamic-config-value", v)],
    )


@pytest.fixture
def deleted(monkeypatch) -> list[str]:
    """Each workflow ID a check asked Temporal to delete and Temporal accepted. Temporal deletes a
    closed workflow asynchronously (30 s and more on the dev server), so this is the reading."""
    accepted: list[str] = []
    for program in (priority, routing):

        async def spy(client: Client, workflow_ids: list[str], real=program.delete_workflows):
            refused = await real(client, workflow_ids)
            accepted.extend(w for w in workflow_ids if not any(r.startswith(w) for r in refused))
            return refused

        monkeypatch.setattr(program, "delete_workflows", spy)
    return accepted


@pytest.mark.network
async def test_on_one_partition_the_priority_check_passes_and_deletes_its_workflows(
    capsys, deleted
):
    async with await dev_server(*ONE_PARTITION) as env:
        code = await priority.run(env.client, trials=2, run_id="00aa11bb")

        out = capsys.readouterr().out
        assert await routing.listed(env.client) == []  # unversioned: no promoter sees it

    assert code == 0, out
    lines = out.splitlines()
    assert lines[-1].startswith("PASS priority: 2 of 2 trials")
    assert "listed partitions 1" in lines[-1]
    started = [w for n in (1, 2) for w in sum(priority.names(f"00aa11bb-{n}")[1:], [])]
    assert sorted(deleted) == sorted(started)


@pytest.mark.network
async def test_on_one_partition_the_check_fails_when_the_normal_workflows_are_bulk_too(
    capsys, monkeypatch
):
    """The negative control: the same run with every workflow on the bulk key."""
    monkeypatch.setattr(priority, "priority", lambda _: platform_priority("low"))
    async with await dev_server(*ONE_PARTITION) as env:
        code = await priority.run(env.client, trials=1, run_id="00aa11bb")

    out = capsys.readouterr().out
    assert code == 1, out
    trial, verdict = out.splitlines()
    assert trial == f"trial 1: normal Activities ran at positions [8, 9] of {priority.BULK + 2}"
    assert verdict.startswith("FAIL priority: 0 of 1 trials") and "listed partitions 1" in verdict
    assert "; trials: " in verdict and "; partitions: " not in verdict


@pytest.mark.network
async def test_a_refused_call_mid_trial_stops_the_check_with_one_fail_line(
    capsys, monkeypatch, deleted
):
    async def refused(handle):
        raise RPCError("injected refusal", RPCStatusCode.UNAVAILABLE, b"")

    monkeypatch.setattr(priority, "scheduled", refused)
    async with await dev_server(*ONE_PARTITION) as env:
        code = await priority.run(env.client, trials=2, run_id="00aa11bb")

    out = capsys.readouterr().out
    assert code == 1, out
    (verdict,) = out.splitlines()
    assert verdict.startswith("FAIL priority: 0 of 2 trials")
    assert verdict.endswith("; stopped: trial 1: RPCError: injected refusal")
    assert sorted(deleted) == sorted(sum(priority.names("00aa11bb-1")[1:], []))


@pytest.mark.network
async def test_a_namespace_that_does_not_exist_is_one_line_and_exit_2(capsys):
    async with await dev_server() as env:
        address = env.client.service_client.config.target_host
        codes = [
            await priority._main(address, "absent", trials=1),
            await routing._main(address, "absent"),
        ]

    out, err = capsys.readouterr()
    assert codes == [2, 2]
    assert out == ""
    assert err.splitlines() == [f"namespace absent does not exist at {address}"] * 2


@pytest.mark.network
async def test_the_routing_check_passes_and_deletes_its_deployment(capsys, deleted):
    async with await dev_server(*FAST) as env:
        code = await routing.run(env.client, run_id="00aa11bb")

        out = capsys.readouterr().out
        left = await routing.listed(env.client)

    assert code == 0, out
    (verdict,) = [line for line in out.splitlines() if line.startswith(("PASS", "FAIL"))]
    assert verdict.startswith("PASS routing:") and "COMPLETED" in verdict
    assert left == []
    assert deleted == routing.workflow_ids("00aa11bb")


@pytest.mark.network
async def test_the_routing_check_refuses_a_namespace_that_holds_another_deployment(capsys):
    """The platform's promoter retires every Worker Deployment not on `profiles`."""
    async with await dev_server(*FAST) as env:
        config = WorkerDeploymentConfig(
            WorkerDeploymentVersion("paper-pdf-1", "b1"),
            use_worker_versioning=True,
            default_versioning_behavior=VersioningBehavior.PINNED,
        )
        async with Worker(
            env.client, task_queue="paper-pdf-1.orchestration", workflows=[routing.Which],
            workflow_runner=UnsandboxedWorkflowRunner(), deployment_config=config,
        ):  # fmt: skip
            for _ in range(100):
                if await routing.listed(env.client):
                    break
                await asyncio.sleep(0.1)
            code = await routing.run(env.client, run_id="00aa11bb")
        try:
            await env.client.workflow_service.describe_worker_deployment(
                DescribeWorkerDeploymentRequest(
                    namespace=env.client.namespace, deployment_name="kp-check-routing-00aa11bb"
                )
            )
            created = True
        except RPCError:
            created = False

    assert code == 2
    assert "paper-pdf-1" in capsys.readouterr().err
    assert not created


@pytest.mark.parametrize(("program", "args"), [(priority, ("a", "n", 1)), (routing, ("a", "n"))])
def test_a_call_temporal_refuses_before_a_check_starts_is_one_line_and_exit_2(
    program, args, monkeypatch, capsys
):
    async def connected(address, namespace):
        return client_at(namespace)

    async def denied(client):
        raise RPCError("permission denied", RPCStatusCode.PERMISSION_DENIED, b"")

    monkeypatch.setattr(Client, "connect", staticmethod(connected))
    monkeypatch.setattr(program, "missing_namespace", denied)

    assert asyncio.run(program._main(*args)) == 2
    printed = capsys.readouterr()
    assert printed.out == ""
    assert printed.err.splitlines() == [
        "cannot start in namespace n at temporal.example:7233: RPCError: permission denied"
    ]
