import dataclasses
import functools
import hashlib
import json
import logging
import re
import sys
from types import SimpleNamespace

import httpx
import pytest

from kp_canonicalization import cli, families
from kp_canonicalization.cli import JsonFormatter, main, service_headers
from kp_canonicalization.identity import canonical_json
from kp_canonicalization.methods import InventoryItem, d3_check
from kp_canonicalization.ports.inference import RequestRejected, completion
from kp_canonicalization.ports.object_store import DictObjectStore
from kp_canonicalization.profile import latest_profile, load_profile
from kp_canonicalization.stages import EnrichInput, InventoryRef, OutcomeRef
from kp_canonicalization.stages.enrich_vlm import send_items
from tests import summary, test_d3_check
from tests.d3 import system_one
from tests.vlm import CANNED


def test_profile_prints_every_method_identity(capsys):
    assert main(["profile"]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 9
    assert re.fullmatch(
        r"docling-parse@1  module_digest=[0-9a-f]{64}  components="
        r"docling-slim@2\.132\.0,layout-heron@8f39ad3c,tableformer-accurate@v1,rapidocr-ppocrv6-small",
        lines[0],
    )
    assert re.fullmatch(r"table-status@1  module_digest=[0-9a-f]{64}  components=", lines[5])
    assert re.fullmatch(r"canonical-mapping@1  module_digest=[0-9a-f]{64}  components=", lines[8])


def test_profile_takes_a_path(capsys):
    assert main(["profile", str(latest_profile())]) == 0
    assert len(capsys.readouterr().out.splitlines()) == 9


def test_a_bad_profile_exits_1_with_the_reason_on_stderr(tmp_path, capsys):
    bad = tmp_path / "bad.yaml"
    bad.write_text(latest_profile().read_text().replace("code@1:", "code@9:"))

    assert main(["profile", str(bad)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "code" in captured.err


def test_the_summary_worker_needs_the_summary_url(monkeypatch, capsys):
    monkeypatch.delenv("KP_SUMMARY_BASE_URL", raising=False)

    assert main(["worker", "--queue", "summary"]) == 2
    assert "KP_SUMMARY_BASE_URL" in capsys.readouterr().err


def test_the_d3_worker_needs_the_d3_url(monkeypatch, capsys):
    monkeypatch.delenv("KP_D3_BASE_URL", raising=False)

    assert main(["worker", "--queue", "d3"]) == 2
    assert "KP_D3_BASE_URL is required for the d3 worker" in capsys.readouterr().err


def test_an_authorization_in_the_headers_is_sent_exactly(monkeypatch):
    monkeypatch.setenv("KP_VLM_HEADERS", '{"Authorization": "Bearer sk-vlm"}')

    assert dict(service_headers("vlm")) == {"authorization": "Bearer sk-vlm"}


@pytest.mark.parametrize("service", ["vlm", "summary", "d3"])
def test_the_removed_api_key_variable_is_not_read(monkeypatch, service):
    """#574: KP_<SERVICE>_API_KEY is gone; a credential goes in KP_<SERVICE>_HEADERS."""
    monkeypatch.setenv(f"KP_{service.upper()}_API_KEY", "sk-left-over")
    monkeypatch.delenv(f"KP_{service.upper()}_HEADERS", raising=False)

    assert dict(service_headers(service)) == {}


def test_configured_headers_are_all_sent(monkeypatch):
    monkeypatch.setenv(
        "KP_SUMMARY_HEADERS", '{"authorization": "Token gw-1", "X-Policy-Id": "p-7"}'
    )

    assert dict(service_headers("summary")) == {
        "authorization": "Token gw-1",
        "x-policy-id": "p-7",
    }


@pytest.mark.parametrize(
    "value",
    [
        "not json s3cr3t",
        '["s3cr3t"]',
        '{"X-Policy": 7}',
        '{"X Policy": "s3cr3t"}',
        '{"X-Policy": "s3cr3t\\r\\nHost: evil"}',
        '{"X-Policy": "s3cr3t\u00e9"}',
    ],
)
def test_malformed_headers_name_the_variable_and_never_the_value(monkeypatch, value):
    monkeypatch.setenv("KP_VLM_HEADERS", value)

    with pytest.raises(ValueError) as caught:
        service_headers("vlm")

    assert "KP_VLM_HEADERS" in str(caught.value)
    assert "s3cr3t" not in str(caught.value) and caught.value.__cause__ is None


def test_a_worker_with_malformed_headers_refuses_to_start(monkeypatch, capsys):
    monkeypatch.setenv("KP_D3_BASE_URL", "http://d3.invalid")
    monkeypatch.setenv("KP_D3_HEADERS", '{"X-Policy": ["s3cr3t"]}')

    assert main(["worker", "--queue", "d3"]) == 2
    err = capsys.readouterr().err
    assert "KP_D3_HEADERS" in err and "s3cr3t" not in err


def test_the_orchestration_worker_needs_the_admission_url(monkeypatch, capsys):
    monkeypatch.delenv("KP_ADMISSION_URL", raising=False)

    assert main(["worker", "--queue", "orchestration"]) == 2
    assert "KP_ADMISSION_URL" in capsys.readouterr().err


def test_a_worker_listed_under_another_profile_versions_deployment_refuses_to_start(
    monkeypatch, capsys
):
    monkeypatch.setenv("KP_ADMISSION_URL", "http://admission.invalid")
    monkeypatch.setenv("TEMPORAL_DEPLOYMENT_NAME", "paper-pdf-2")

    assert main(["worker", "--queue", "orchestration"]) == 2
    assert "paper-pdf-2, but this worker loads paper-pdf@1" in capsys.readouterr().err


def test_a_start_input_without_an_adopted_version_exits_2(tmp_path, capsys):
    start = tmp_path / "start.json"
    start.write_text(json.dumps({"request_id": "req_1", "priority": "normal"}))

    assert main(["start-request", str(start)]) == 2
    assert "adopted_version" in capsys.readouterr().err


def test_the_promoter_refuses_deployment_values_without_a_profile(tmp_path, capsys, root_logging):
    values = tmp_path / "values.yaml"
    values.write_text("profiles: {}\n")

    assert main(["promote", str(values)]) == 2
    line = json.loads(capsys.readouterr().err)
    assert (line["level"], line["message"]) == ("ERROR", "no profiles in the deployment values")


def test_a_logged_exception_keeps_its_types_and_frames_and_drops_every_message():
    cell, answer = "Q3 revenue 4.2M", "the patient is ..."

    def parse():
        raise ValueError(f"cell text: {cell}")

    try:
        try:
            parse()
        except ValueError as cause:
            raise RuntimeError(f"model answered: {answer}") from cause
    except RuntimeError:
        record = logging.LogRecord(
            "temporalio.activity", logging.WARNING, __file__, 1, "Completing activity as failed",
            None, sys.exc_info(),
        )  # fmt: skip

    line = json.loads(JsonFormatter().format(record))

    assert re.fullmatch(
        r'RuntimeError\n  File ".*test_cli.py", line \d+, in test_a_logged_.*\n.*\n'
        r'caused by ValueError\n  File ".*test_cli.py", line \d+, in test_a_logged_.*\n.*\n'
        r'  File ".*test_cli.py", line \d+, in parse\n.*\n',
        line["exception"],
    )
    assert "revenue" not in json.dumps(line) and "patient" not in json.dumps(line)


def test_worker_logs_are_json_lines_that_carry_the_request_id():
    record = logging.LogRecord(
        "temporalio.activity", logging.WARNING, __file__, 1, "%s: refused", ("PASSWORD_REQUIRED",),
        None,
    )  # fmt: skip
    record.created = 1793620800.25  # 2026-11-02T12:00:00.250Z
    record.temporal_activity = {
        "workflow_id": "req_1", "workflow_run_id": "run_1", "activity_type": "prepare",
    }  # fmt: skip

    assert json.loads(JsonFormatter().format(record)) == {
        "time": "2026-11-02T12:00:00.250Z",
        "level": "WARNING",
        "logger": "temporalio.activity",
        "message": "PASSWORD_REQUIRED: refused",
        "request_id": "req_1",
        "attempt_id": "run_1",
        "activity": "prepare",
    }


def test_a_log_line_outside_an_activity_has_no_correlation_fields():
    record = logging.LogRecord(
        "kp_canonicalization", logging.INFO, __file__, 1, "worker up", None, None
    )

    assert set(json.loads(JsonFormatter().format(record))) == {"time", "level", "logger", "message"}


def test_workflow_logs_carry_the_request_id_and_extra_correlation_ids():
    record = logging.LogRecord("temporalio.workflow", logging.INFO, __file__, 1, "x", None, None)
    record.temporal_workflow = {"workflow_id": "req_1", "run_id": "run_1"}
    record.correlation = {"document_uid": "doc_1", "trace_id": "4bf92f3577b34da6"}

    line = json.loads(JsonFormatter().format(record))

    assert {k: line[k] for k in ("request_id", "attempt_id", "document_uid", "trace_id")} == {
        "request_id": "req_1", "attempt_id": "run_1",
        "document_uid": "doc_1", "trace_id": "4bf92f3577b34da6",
    }  # fmt: skip


# --- #562: the model name each service is sent -------------------------------------------------

SERVED = "<served model name>"
PROFILE_NAMES = {"vlm": "Qwen3.8-27B", "summary": "Qwen3.8-27B", "d3": d3_check.MODEL}
COMPONENTS = {
    "vlm": "company-vlm/Qwen3.8-27B",
    "summary": "company-vlm/Qwen3.8-27B",
    "d3": "company-d3/vllm-sr/d3-mini@bd0090dd",
}
CHAT = {"messages": [{"role": "user", "content": "Summarize."}]}


class Stop(Exception):
    """Ends the worker command where it would start polling."""


def d3_request() -> dict:
    """The body d3-check@1 builds for a formula's check item."""
    return d3_check.request(
        test_d3_check.ITEM, [test_d3_check.png(), test_d3_check.record("formula@1")]
    )


def endpoint(accepts: str, seen: list[httpx.Request]) -> httpx.MockTransport:
    """A model service that serves only the model named accepts: 404, as vLLM answers an unknown
    model, for any other; the chat answer fits the request's schema when it names a method."""

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = json.loads(request.content)
        if body.get("model") != accepts:
            return httpx.Response(404, json={"error": {"message": "model not found"}})
        if request.url.path.endswith("/v1/systemone"):
            return httpx.Response(200, content=system_one(body, 0.9).body)
        schema = body.get("response_format", {}).get("json_schema", {}).get("name")
        if schema and request.url.host == "summary.test":  # the DEV fake answers each step
            return httpx.Response(200, content=completion(json.dumps(summary.answer(body))).body)
        return httpx.Response(200, content=completion(json.dumps(CANNED.get(schema, {}))).body)

    return httpx.MockTransport(handle)


def in_worker(
    monkeypatch, queue, model, accepts, use, deployment=None, headers=None
) -> list[httpx.Request]:
    """Run `kp-canonicalization worker --queue <queue>` on the bundled profile of deployment
    (paper-pdf@1 when None), with KP_<SERVICE>_MODEL set to model and KP_<SERVICE>_HEADERS to
    headers (each unset when None), up to its Temporal worker; there run
    use(ports, runtime), the ports and runtime the command built, instead of polling. Its model
    service accepts only the name accepts. Returns the requests that service saw."""
    variable = f"KP_{queue.upper()}"
    for name in ("MODEL", "HEADERS"):
        monkeypatch.delenv(f"{variable}_{name}", raising=False)
    monkeypatch.delenv("TEMPORAL_DEPLOYMENT_NAME", raising=False)
    if deployment:
        monkeypatch.setenv("TEMPORAL_DEPLOYMENT_NAME", deployment)
    monkeypatch.delenv("KP_CANONICALIZATION_SETTINGS", raising=False)
    monkeypatch.setenv(f"{variable}_BASE_URL", f"http://{queue}.test/v1")
    if model is not None:
        monkeypatch.setenv(f"{variable}_MODEL", model)
    if headers is not None:
        monkeypatch.setenv(f"{variable}_HEADERS", headers)
    seen: list[httpx.Request] = []
    client = functools.partial(httpx.AsyncClient, transport=endpoint(accepts, seen))
    monkeypatch.setattr(httpx, "AsyncClient", client)
    monkeypatch.setattr(cli.S3ObjectStore, "from_env", lambda: SimpleNamespace(bucket="kp-dev"))

    async def connect(*args, **kwargs):
        return None

    async def make_worker(client, ports, runtime, *args, **kwargs):
        await use(ports, runtime)
        raise Stop

    monkeypatch.setattr(cli, "connect", connect)
    monkeypatch.setattr(families, "make_worker", make_worker)
    with pytest.raises(Stop):
        main(["worker", "--queue", queue])
    return seen


def request_for(queue: str) -> dict:
    return d3_request() if queue == "d3" else CHAT


async def send_one(queue: str, ports) -> None:
    await getattr(ports, queue).complete(request_for(queue))


@pytest.mark.parametrize("queue", ["vlm", "summary", "d3"])
@pytest.mark.parametrize("model", [SERVED, None, ""])
def test_each_service_sends_the_deployments_model_name_or_else_todays_request(
    monkeypatch, root_logging, queue, model
):
    """Set, every request carries the deployment's name; unset or empty, the bytes of today's
    request: the profile's name added to a chat request, d3-check's request as it built it."""
    accepts = model or PROFILE_NAMES[queue]

    (sent,) = in_worker(
        monkeypatch, queue, model, accepts, lambda ports, runtime: send_one(queue, ports)
    )

    request = request_for(queue)
    expected = request if queue == "d3" and not model else {**request, "model": accepts}
    assert sent.content == httpx.Request("POST", sent.url, json=expected).content
    assert json.loads(sent.content)["model"] == accepts


@pytest.mark.parametrize("queue", ["vlm", "summary"])
@pytest.mark.parametrize("model", [SERVED, None])
def test_a_markdown_worker_sends_the_deployments_model_name_or_else_the_profiles(
    monkeypatch, root_logging, queue, model
):
    """markdown@1's vlm and summary workers take the variable the same way (#562)."""
    accepts = model or PROFILE_NAMES[queue]
    loaded = []

    async def use(ports, runtime):
        loaded.append(runtime.profile.id)
        await send_one(queue, ports)

    seen = in_worker(monkeypatch, queue, model, accepts, use, "markdown-1")

    assert loaded == ["markdown@1"]
    assert [json.loads(sent.content)["model"] for sent in seen] == [accepts]


@pytest.mark.parametrize("queue", ["vlm", "summary", "d3"])
def test_a_service_that_serves_only_the_profiles_name_rejects_the_deployments(
    monkeypatch, root_logging, queue
):
    """Negative control: the stand-in service sees a name it does not serve."""
    with pytest.raises(RequestRejected) as caught:
        in_worker(monkeypatch, queue, SERVED, PROFILE_NAMES[queue],
                  lambda ports, runtime: send_one(queue, ports))  # fmt: skip

    assert caught.value.status == 404


@pytest.mark.parametrize("queue", ["vlm", "summary", "d3"])
@pytest.mark.parametrize("model", [SERVED, None])
def test_the_worker_logs_the_name_it_sends_and_where_it_comes_from(
    monkeypatch, root_logging, capsys, queue, model
):
    async def nothing(ports, runtime):
        pass

    in_worker(monkeypatch, queue, model, "", nothing)

    lines = [json.loads(line) for line in capsys.readouterr().err.splitlines()]
    (line,) = [line for line in lines if line["message"].startswith("model name sent to")]
    assert {k: line[k] for k in ("service", "model", "model_source", "component")} == {
        "service": queue,
        "model": model or PROFILE_NAMES[queue],
        "model_source": "deployment" if model else "profile",
        "component": COMPONENTS[queue],
    }
    assert line["message"] == f"model name sent to {queue}: {model or PROFILE_NAMES[queue]}"


@pytest.mark.parametrize("queue", ["vlm", "summary", "d3"])
@pytest.mark.parametrize(
    ("headers", "names"),
    [
        (None, []),
        ('{"Authorization": "Bearer s3cr3t", "X-Tenant": "t-9"}', ["authorization", "x-tenant"]),
    ],
)
def test_the_worker_logs_the_names_of_the_headers_it_sends_never_their_values(
    monkeypatch, root_logging, capsys, queue, headers, names
):
    """#574: a Secret whose credential is still under api-key, which nothing reads now, shows
    at start as a service line without authorization."""

    async def nothing(ports, runtime):
        pass

    in_worker(monkeypatch, queue, None, "", nothing, headers=headers)

    err = capsys.readouterr().err
    (line,) = [json.loads(e) for e in err.splitlines() if "model name sent to" in e]
    assert line["headers"] == names
    assert "s3cr3t" not in err and "t-9" not in err


@pytest.mark.parametrize(
    "value",
    [" name", "name\n", " ", "na\tme", "na　me", "name ", "​name"],
    ids=["space", "newline", "blank", "tab", "full-width-space", "no-break-space", "zero-width"],
)
def test_a_served_model_name_with_surrounding_whitespace_or_a_non_printable_character_exits_2(
    monkeypatch, capsys, value
):
    monkeypatch.setenv("KP_VLM_BASE_URL", "http://vlm.invalid")
    monkeypatch.setenv("KP_VLM_MODEL", value)

    assert main(["worker", "--queue", "vlm"]) == 2
    assert "KP_VLM_MODEL" in capsys.readouterr().err


def test_another_services_model_name_is_not_read(monkeypatch, root_logging):
    monkeypatch.setenv("KP_D3_MODEL", " not read by the vlm worker")

    in_worker(monkeypatch, "vlm", None, PROFILE_NAMES["vlm"],
              lambda ports, runtime: send_one("vlm", ports))  # fmt: skip


async def put(store: DictObjectStore, name: str, data: bytes) -> dict[str, str]:
    await store.put_if_absent(name, data)
    return {"ref": name, "sha256": hashlib.sha256(data).hexdigest()}


BOX = {"l": 1.0, "t": 2.0, "r": 3.0, "b": 4.0, "coord_origin": "BOTTOMLEFT"}


async def one_item(queue: str, store: DictObjectStore) -> InventoryItem:
    """A picture-interpretation item (vlm) or a formula's d3-check item (d3), inputs in store."""
    if queue == "vlm":
        refs = [await put(store, f"in/{n}.png", test_d3_check.png(8 * n, 8)) for n in (1, 2)]
        method = "picture-interpretation"
        return {"item_id": f"{method}:#/pictures/0", "method": method, "target_ref": "#/pictures/0",
                "page": 1, "bbox": BOX, "input_refs": refs}  # fmt: skip
    refs = [await put(store, "in/crop.png", test_d3_check.png()),
            await put(store, "in/outcome.json", test_d3_check.record("formula@1"))]  # fmt: skip
    return {**test_d3_check.ITEM, "input_refs": refs}


async def summarized(store: DictObjectStore, ports, runtime) -> OutcomeRef:
    """The Document Summary of a two-section assembly (no PDF parse), through the summary
    Activities in workflow order."""
    sections = summary.outlined([(1, "Intro", 2000), (1, "Method", 2000)])
    assembly = await put(store, "in/assembly.json", sections)
    item = {**summary.ITEM, "input_refs": [assembly]}
    del item["document_uid"]
    inventory = canonical_json({"items": [item]})
    await store.put_if_absent("in/inventory", inventory)
    ref = InventoryRef("in/inventory", hashlib.sha256(inventory).hexdigest(), False, 1)
    (outcome,) = await summary.summarize_all(
        ports, runtime, EnrichInput("doc_1", ref, "req_1", "run_1")
    )
    return outcome


@pytest.mark.parametrize("queue", ["vlm", "summary", "d3"])
def test_the_setting_changes_no_reuse_key_component_or_d3_signal(monkeypatch, root_logging, queue):
    """One item through the worker's own ports and runtime, with the deployment's name and with
    the profile's: the same reuse key (the outcome's path), the same outcome record (the d3
    signal's model included) and the same method identities, which finalize writes into the
    Processing Result."""
    runs = []

    def run(model):
        async def use(ports, runtime):
            store = DictObjectStore()
            ports = dataclasses.replace(ports, store=store)
            if queue == "summary":
                outcome = await summarized(store, ports, runtime)
            else:
                item = await one_item(queue, store)
                input = EnrichInput(
                    "doc_1", InventoryRef("in/inventory", "0" * 64, False, 1), "req_1", "run_1"
                )
                (outcome,) = await send_items(input, ports, runtime, queue, [item], 1)
            methods = [
                (m.ref, m.components, m.module_digest) for m in runtime.profile.methods.values()
            ]
            runs.append((outcome.ref, outcome.digest, await store.get(outcome.ref), methods))

        in_worker(monkeypatch, queue, model, model or PROFILE_NAMES[queue], use)

    run(None)
    run(SERVED)

    assert runs[0] == runs[1]
    ref, _, record, methods = runs[0]
    assert ref.startswith("documents/doc_1/items/") and json.loads(record)["outcome"] == "success"
    bundled = load_profile(latest_profile()).methods.values()
    assert methods == [(m.ref, m.components, m.module_digest) for m in bundled]
    if queue == "d3":
        assert json.loads(record)["signals"]["d3"]["model"] == d3_check.MODEL
