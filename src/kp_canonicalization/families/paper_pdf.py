"""The paper-pdf family: the workflow, stages and workers of kp_canonicalization.workflow and
kp_canonicalization.worker."""

from typing import Any

from kp_canonicalization.profile import Queue
from kp_canonicalization.stages import Ports, Runtime

# The settings paper-pdf's code reads (kp_canonicalization.settings), each a number: the #93 §7
# initial parameters. What each one does: profiles/README.md § Settings.
DEFAULTS: dict[str, Any] = {
    "vlm_request_deadline_s": {"connect": 5, "total": 60},
    "d3_request_deadline_s": {"connect": 5, "total": 30},
    "summary_request_deadline_s": {"connect": 5, "total": 120},
    "heartbeat_interval_s": 15,
    "heartbeat_timeout_s": {"inference": 60, "vlm": 90, "summary": 60, "d3": 60},
    "start_to_close_s": {"orchestration": 120, "inference": 900},
    "activity_retry": {
        "orchestration": {"initial_s": 2, "multiplier": 2, "cap_s": 30, "max_attempts": 5},
        "inference": {"initial_s": 1, "multiplier": 2, "cap_s": 100, "max_attempts": 3},
        "vlm": {"initial_s": 2, "multiplier": 2, "cap_s": 30, "max_attempts": 3},
        "summary": {"initial_s": 2, "multiplier": 2, "cap_s": 30, "max_attempts": 3},
        "d3": {"initial_s": 2, "multiplier": 2, "cap_s": 30, "max_attempts": 3},
    },
    "external_start_to_close_slack_s": 300,
    "retry": {"initial_s": 2, "multiplier": 2, "cap_s": 30, "max_attempts": 3},
    "vlm_concurrency_per_document": 4,
    # d3-mini answers in about 135 ms (model card): 5 documents x 4 wait about 3 s at worst.
    "d3_concurrency_per_document": 4,
    "summary_budget_s": 900,
    "summary_concurrency_per_document": 4,
    "summary_requests_per_worker": 16,
    # #396: the p90 latency of one summary request on the DEV model; a deployment sets its own.
    "summary_s_per_request": 4.3,
    "request_cap": {"per_item": 3, "per_planned_request": 18, "extra": 20},
    "enrichment_stage_budget_s": {"hard": 240},
    "parse_group_pages": 5,
    "preflight": {"max_pages": 64, "max_bytes": 104857600, "max_page_pixels": 20000000},
    "status_report_budget_s": 60,
}


async def worker_options(queue: Queue, ports: Ports, runtime: Runtime) -> dict[str, Any]:
    from kp_canonicalization import worker  # loads docling and pypdfium: paper-pdf workers only

    return await worker.worker_options(queue, ports, runtime)
