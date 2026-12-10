"""The settings of the tests and of local runs: a family's defaults with what DEV changes."""

import json
from typing import Any

from kp_canonicalization.settings import load_settings

# d3 runs on this machine's CPU (one request at a time, slowly); a status report that cannot be
# sent must not hold a test for a minute.
DEV = {
    "paper-pdf": {
        "d3_request_deadline_s": {"total": 120},
        "d3_concurrency_per_document": 1,
        "status_report_budget_s": 1,
    },
    "markdown": {"status_report_budget_s": 1},
}


def dev_settings(family: str) -> dict[str, Any]:
    return load_settings(family, json.dumps(DEV.get(family, {})))
