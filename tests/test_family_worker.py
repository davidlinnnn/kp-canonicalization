"""A worker of a second Processing Profile family (#344): the family's workflow and Activities,
its declared queues, the deployment-name check, and only the family's modules loaded."""

import json
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from kp_canonicalization import cli
from kp_canonicalization.cli import main
from kp_canonicalization.families import make_worker
from kp_canonicalization.profile import load_profile
from kp_canonicalization.stages import Runtime
from kp_canonicalization.workflow import task_queue
from tests import demo_family
from tests.dev_settings import dev_settings


@pytest.fixture
def demo(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("KP_ADMISSION_URL", "http://admission.invalid")
    return demo_family.install(monkeypatch, tmp_path)


@pytest.mark.network
async def test_the_orchestration_worker_registers_its_familys_workflow(client, ports, demo):
    runtime = Runtime(
        profile=load_profile(demo),
        build_id="test-r1",
        custody_bucket="kp-dev",
        settings=dev_settings("demo"),
    )

    async with await make_worker(client, ports, runtime, "orchestration"):
        result = await client.execute_workflow(
            "demo", "hello", id=f"demo-{uuid.uuid4().hex[:8]}", task_queue=task_queue("demo@1")
        )

    assert result == "demo saw hello"


def test_a_worker_whose_profile_is_another_deployments_still_exits_2(demo, monkeypatch, capsys):
    monkeypatch.setenv("TEMPORAL_DEPLOYMENT_NAME", "paper-pdf-1")

    assert main(["worker", "--queue", "orchestration", "--profile", str(demo)]) == 2
    assert "paper-pdf-1, but this worker loads demo@1" in capsys.readouterr().err


def test_without_a_profile_path_the_worker_loads_its_deployments_family(demo, monkeypatch, capsys):
    # demo-0 is older than the image's newest demo file, so the worker refuses: it loaded demo@1.
    monkeypatch.setenv("TEMPORAL_DEPLOYMENT_NAME", "demo-0")

    assert main(["worker", "--queue", "orchestration"]) == 2
    assert "demo-0, but this worker loads demo@1" in capsys.readouterr().err


def test_a_deployment_of_a_family_the_image_lacks_exits_2(demo, monkeypatch, capsys):
    monkeypatch.setenv("TEMPORAL_DEPLOYMENT_NAME", "markdown-1")

    assert main(["worker", "--queue", "orchestration"]) == 2
    assert "no markdown@<N>.yaml" in capsys.readouterr().err


def test_a_queue_the_profile_does_not_declare_exits_2(demo, monkeypatch, capsys):
    monkeypatch.setenv("KP_D3_BASE_URL", "http://d3.invalid")

    assert main(["worker", "--queue", "d3", "--profile", str(demo)]) == 2
    assert "demo@1 declares no d3 queue" in capsys.readouterr().err


def test_a_worker_with_a_setting_its_family_does_not_have_exits_2(demo, monkeypatch, capsys):
    monkeypatch.setenv("KP_CANONICALIZATION_SETTINGS", '{"preflight": {"max_pages": 100}}')

    assert main(["worker", "--queue", "orchestration", "--profile", str(demo)]) == 2
    assert "KP_CANONICALIZATION_SETTINGS: unknown key preflight" in capsys.readouterr().err


def test_a_deployments_override_reaches_the_worker(demo, monkeypatch, root_logging):
    """The worker the command builds runs on the family's defaults with the variable's values."""
    monkeypatch.setenv("KP_CANONICALIZATION_SETTINGS", '{"heartbeat_interval_s": 9}')
    monkeypatch.setattr(cli.S3ObjectStore, "from_env", lambda: SimpleNamespace(bucket="kp-dev"))
    built = {}

    def stop_at_the_runtime(**fields):
        built.update(fields)
        raise RuntimeError("built")

    monkeypatch.setattr(cli, "Runtime", stop_at_the_runtime)

    with pytest.raises(RuntimeError, match="built"):
        main(["worker", "--queue", "orchestration", "--profile", str(demo)])

    assert built["settings"] == {**demo_family.DEFAULTS, "heartbeat_interval_s": 9}


IMPORTS = """
import asyncio, json, sys
from pathlib import Path
from kp_canonicalization import cli, families, profile  # what the worker command imports
sys.modules["kp_canonicalization.families.demo"] = __import__("tests.demo_family").demo_family
loaded = profile.load_profile(Path(sys.argv[1]))
try:
    asyncio.run(profile.family_code(loaded.family).worker_options("vlm", None, None))
except Exception:
    pass  # the imports are what is measured; paper-pdf's Activities need real ports
print(json.dumps(sorted({m.split(".")[0] for m in sys.modules} | set(sys.modules))))
"""


@pytest.mark.parametrize(
    "path, loads_pdf",
    [
        (Path(demo_family.__file__).parent / "profiles/paper-pdf-dev.yaml", True),  # control
        (None, False),
    ],
)
def test_a_worker_loads_only_its_familys_modules(tmp_path, path, loads_pdf):
    if path is None:
        path = tmp_path / "demo@1.yaml"
        path.write_text(demo_family.PROFILE)
    repo = Path(__file__).parents[1]
    run = subprocess.run(
        [sys.executable, "-c", IMPORTS, str(path)], cwd=repo, capture_output=True, text=True
    )
    assert run.returncode == 0, run.stderr
    modules = set(json.loads(run.stdout))

    pdf = {"kp_canonicalization.worker", "kp_canonicalization.stages.prepare", "pypdfium2"}
    assert (pdf & modules) == (pdf if loads_pdf else set())
