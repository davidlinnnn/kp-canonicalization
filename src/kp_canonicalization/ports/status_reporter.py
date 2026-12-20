"""StatusReporter port: the sending side of the #31 round-3 status contract (#129, admission
integration). The receiver is admission's status report intake (#97, admission spec §7.3)."""

from dataclasses import asdict, dataclass
from typing import Any, Literal, Protocol

import httpx

Stage = Literal["prepare", "parse", "enrich", "finalize"]
State = Literal["pending", "running", "succeeded", "failed"]


@dataclass(frozen=True)
class Progress:
    done: int
    total: int
    # "pages" for parse, "items" for enrich, "chunks" while the summary's chunks run (#389),
    # "requests" while its overview runs (#396). A report without a count carries no Progress
    # (null), not 0: enrich's first report carries none (#636).
    unit: str


@dataclass(frozen=True)
class StatusReport:
    request_id: str
    attempt_id: str  # Temporal run ID
    seq: int  # per attempt, assigned by the caller, starts at 1
    stages_version: str
    stage: Stage
    state: State
    progress: Progress | None
    message: str
    method_version: str  # the adopted_version, e.g. "paper-pdf@1"
    manifest_ref: str | None
    observed_at: str  # RFC 3339 UTC
    error: dict[str, Any] | None  # AIP-193 block: domain, reason, message, ...
    # {"ref", "sha256", "size"} on the last success only (#81; admission spec §7.3)
    candidate: dict[str, Any] | None = None
    # RFC 3339 UTC: when the attempt's summary budget runs out, once planned (#389; spec §7.3)
    due_at: str | None = None

    def to_json(self) -> dict[str, Any]:
        """The twelve fields, nulls kept, progress as {done, total, unit} or null; and candidate
        and due_at only when set, so that an api that predates them still takes the reports
        without them."""
        body = asdict(self)
        for optional in ("candidate", "due_at"):
            if body[optional] is None:
                del body[optional]
        return body


@dataclass(frozen=True)
class Position:
    attempt_id: str
    seq: int


@dataclass(frozen=True)
class ReportOutcome:
    delivered: bool
    position: Position | None = None  # receiver's current position, read back on a 409
    error: str | None = None  # why it was not delivered


class StatusReporter(Protocol):
    async def report(self, report: StatusReport) -> ReportOutcome:
        """Never raises: a failed report must not fail processing."""
        ...


class RecordingStatusReporter:
    """In-process fake: keeps every report in order and accepts them all."""

    def __init__(self) -> None:
        self.reports: list[StatusReport] = []

    async def report(self, report: StatusReport) -> ReportOutcome:
        self.reports.append(report)
        return ReportOutcome(delivered=True)


class HttpStatusReporter:
    """POST {base_url}/report/v1/requests/{request_id}/status-reports with report.to_json(), with
    the headers of `client`, which carry the pipeline's credential (admission spec §7.3).
    2xx -> delivered. 409 -> not delivered; the body {"attempt_id", "seq"} is the receiver's
    current position. Anything else (other status, 503 before the receiver knows the attempt,
    transport error, timeout, unreadable 409 body) -> not delivered with an error string;
    nothing is raised."""

    def __init__(self, client: httpx.AsyncClient, base_url: str) -> None:
        self.client = client
        self.base_url = base_url.rstrip("/")

    async def report(self, report: StatusReport) -> ReportOutcome:
        try:
            response = await self.client.post(
                f"{self.base_url}/report/v1/requests/{report.request_id}/status-reports",
                json=report.to_json(),
            )
            if response.is_success:
                return ReportOutcome(delivered=True)
            if response.status_code == 409:
                body = response.json()
                attempt_id, seq = body["attempt_id"], body["seq"]
                if not isinstance(attempt_id, str) or type(seq) is not int:
                    raise ValueError("invalid 409 position")
                return ReportOutcome(delivered=False, position=Position(attempt_id, seq))
            return ReportOutcome(delivered=False, error=f"HTTP {response.status_code}")
        except Exception as exc:
            return ReportOutcome(delivered=False, error=f"{type(exc).__name__}: {exc}")
