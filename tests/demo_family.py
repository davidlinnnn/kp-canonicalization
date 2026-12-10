"""A second Processing Profile family for tests (#344): `demo`, with four queues and no d3.

`install` makes it the module kp_canonicalization.families.demo and writes `demo@1.yaml` (and an
older `demo@0.yaml`) into a profiles directory that replaces the bundled one."""

import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

from temporalio import activity, workflow
from temporalio.worker import UnsandboxedWorkflowRunner

DEFAULTS = {
    "heartbeat_interval_s": 5,
    "vlm_request_deadline_s": {"connect": 5, "total": 60},
    "summary_request_deadline_s": {"connect": 5, "total": 60},
    "summary_requests_per_worker": 4,
}
QUEUES = ["orchestration", "inference", "vlm", "summary"]
PROFILE = f"""\
profile: demo@1
status_rule: v1
queues: [{", ".join(QUEUES)}]
methods:
  picture-ocr@1:
    components: [rapidocr-ppocrv6-small]
feeds_mapper:
  picture-ocr: [src/kp_canonicalization/stages/demo_finalize.py]
"""


@activity.defn(name="demo_step")
async def demo_step(text: str) -> str:
    return f"demo saw {text}"


@workflow.defn(name="demo")
class DemoWorkflow:
    @workflow.run
    async def run(self, text: str) -> str:
        return await workflow.execute_activity(
            demo_step, text, start_to_close_timeout=timedelta(seconds=10)
        )


async def worker_options(queue: str, ports: Any, runtime: Any) -> dict[str, Any]:
    if queue == "orchestration":
        return {
            "workflows": [DemoWorkflow],
            "activities": [demo_step],
            "workflow_runner": UnsandboxedWorkflowRunner(),
        }
    return {"activities": [demo_step]}


def install(monkeypatch: Any, profiles: Path) -> Path:
    """Register the family and return the path of `demo@1.yaml` in `profiles`."""
    from kp_canonicalization import profile

    monkeypatch.setitem(sys.modules, "kp_canonicalization.families.demo", sys.modules[__name__])
    monkeypatch.setattr(profile, "PROFILES_DIR", profiles)
    (profiles / "demo@0.yaml").write_text(PROFILE.replace("demo@1", "demo@0"))
    path = profiles / "demo@1.yaml"
    path.write_text(PROFILE)
    return path
