"""The markdown family (#350; Markdown profile design §6): the workflow of
kp_canonicalization.markdown_workflow and the workers of kp_canonicalization.markdown_worker,
on four queues (orchestration, inference, vlm, summary)."""

from typing import Any

from kp_canonicalization.profile import Queue
from kp_canonicalization.stages import Ports, Runtime

# The settings markdown's code reads (kp_canonicalization.settings), each a number. What each
# one does and where its value comes from: profiles/README.md § Settings.
DEFAULTS: dict[str, Any] = {
    "vlm_request_deadline_s": {"connect": 5, "total": 60},
    "summary_request_deadline_s": {"connect": 5, "total": 120},
    "heartbeat_interval_s": 15,
    # docs/validation/350: Picture OCR heartbeats off the event loop, so 30 s finds a killed
    # inference worker sooner; 900 s start-to-close is about 3x 100 images at the pixel limit.
    "heartbeat_timeout_s": {"inference": 30, "vlm": 90, "summary": 60},
    "start_to_close_s": {"orchestration": 120, "inference": 900},
    "activity_retry": {
        "orchestration": {"initial_s": 2, "multiplier": 2, "cap_s": 30, "max_attempts": 5},
        "inference": {"initial_s": 1, "multiplier": 2, "cap_s": 100, "max_attempts": 3},
        "vlm": {"initial_s": 2, "multiplier": 2, "cap_s": 30, "max_attempts": 3},
        "summary": {"initial_s": 2, "multiplier": 2, "cap_s": 30, "max_attempts": 3},
    },
    "external_start_to_close_slack_s": 300,
    "retry": {"initial_s": 2, "multiplier": 2, "cap_s": 30, "max_attempts": 3},
    "vlm_concurrency_per_document": 4,
    "summary_budget_s": 900,
    "summary_concurrency_per_document": 4,
    "summary_requests_per_worker": 16,
    # #396: the p90 latency of one summary request on the DEV model; a deployment sets its own.
    "summary_s_per_request": 4.3,
    "request_cap": {"per_item": 3, "per_planned_request": 18, "extra": 20},
    "enrichment_stage_budget_s": {"hard": 240},
    "preflight": {"max_bytes": 5242880, "max_images": 100, "max_image_pixels": 20000000},
    "status_report_budget_s": 60,
}


async def worker_options(queue: Queue, ports: Ports, runtime: Runtime) -> dict[str, Any]:
    from kp_canonicalization import markdown_worker

    return await markdown_worker.worker_options(queue, ports, runtime)
