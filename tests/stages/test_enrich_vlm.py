"""Seam A: the VLM enrichment Activity (#133) with real docling and the in-process VLM fake:
receipts, the retry matrix, the stage budget, the request cap, concurrency, the methods, the
per-field enrichments and the request failure a missing result gives; V7 over hung transports
and V9 receipt overhead."""

import asyncio
import base64
import dataclasses
import hashlib
import io
import json
import logging
import os
import re
import statistics
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image

from kp_canonicalization.methods import (
    InvalidOutput,
    InventoryItem,
    code,
    formula,
    picture_interpretation,
)
from kp_canonicalization.ports.clock import FakeClock
from kp_canonicalization.ports.inference import (
    Completion,
    FakeInference,
    OpenAIChat,
    RequestRejected,
    ServiceUnavailable,
    completion,
)
from kp_canonicalization.ports.object_store import DictObjectStore, S3ObjectStore
from kp_canonicalization.profile import ProcessingProfile
from kp_canonicalization.stages import (
    EnrichInput,
    FinalizeInput,
    InventoryRef,
    ProcessingFailure,
    enrich_local,
    enrich_vlm,
    finalize,
)
from tests.pdfs import Page, write_pdf
from tests.ports.test_inference import Hang
from tests.stages.conftest import with_runtime
from tests.stages.test_enrich_local import (
    CODE,
    PICTURE_WORDS,
    checked,
    enriched_paper,
    items_of,
    native,
    records,
    with_items,
)
from tests.summary import summarize_all
from tests.vlm import CANNED, canned, images, schema_name

BODY = [f"Line {i} of the method section describes the approach in plain prose." for i in range(4)]
EQUATION = "                    L = 2 x + 3 y - 7 = 0                    (1)"
EMPTY_BOX = {"l": 300.0, "t": 780.0, "r": 500.0, "b": 760.0, "coord_origin": "BOTTOMLEFT"}
VLM_METHODS = ("picture-interpretation", "formula", "code")


def one_picture_paper() -> bytes:
    return write_pdf([Page(lines=["1 Architecture", *BODY], picture=True,
                          picture_text=PICTURE_WORDS)])  # fmt: skip


def two_picture_paper() -> bytes:
    return write_pdf([Page(lines=["1 Architecture", *BODY], picture=True,
                          picture_text=PICTURE_WORDS),
                      Page(lines=["2 Results", *BODY], picture=True)])  # fmt: skip


def formula_paper(equation: str | list[tuple[str, str]] = EQUATION) -> bytes:
    """docling labels the equation line `formula` (probed 2026-10-31); its box holds "(1)"."""
    return write_pdf(
        [Page(lines=["2 Method", *BODY, "", equation, "", "Line after the equation continues."])]
    )


def styled_equation(calligraphic: str, blackboard: str) -> list[tuple[str, str]]:
    """EQUATION's line with its L in the font `calligraphic` and an added E in `blackboard`."""
    return [("", " " * 20), (calligraphic, "L"), ("", " = 2 x + 3 y - 7 + "), (blackboard, "E"),
            ("", " = 0" + " " * 20 + "(1)")]  # fmt: skip


def answers(*script: Any) -> FakeInference:
    """Answer each request with the next entry: a Completion, an exception, "BAD" (not JSON),
    "EMPTY" (blank content) or "REFUSE"; after the script, the canned answer."""
    queue = list(script)

    def answer(request: dict) -> Completion | Exception:
        if not queue:
            return canned(request)
        entry = queue.pop(0)
        if entry == "BAD":
            return completion("{not json")
        if entry == "EMPTY":
            return completion("")
        if entry == "REFUSE":
            return completion(None, refusal="I can't help with that.")
        return entry

    return FakeInference(answer)


def unavailable(reason: str = "TIMEOUT") -> ServiceUnavailable:
    return ServiceUnavailable(reason)  # type: ignore[arg-type]


async def run_vlm(
    ports, runtime, inv: InventoryRef, request_id="req_1", run_id="run_1", document_uid="doc_1"
):
    input = EnrichInput(document_uid, inv, request_id, run_id)
    return await enrich_vlm.run(input, ports, runtime)


async def finalized(ports, runtime, input: FinalizeInput, outcomes) -> dict:
    """finalize with the local and summary outcomes and the given VLM outcomes; the Processing
    Result."""
    item_input = EnrichInput("doc_1", input.inventory, "req_1", "run_1")
    local = await enrich_local.run(item_input, ports, runtime)
    local += await summarize_all(ports, runtime, item_input)
    final = dataclasses.replace(input, outcomes=[*local, *outcomes])
    ref = (await finalize.run(await checked(ports, runtime, final), ports, runtime)).ref
    return json.loads(await ports.store.get(ref))


async def failure_of(ports, runtime, input: FinalizeInput, outcomes) -> ProcessingFailure:
    """finalized()'s run for VLM outcomes with a failed item: the failure finalize raises
    (#276), with no Processing Result."""
    with pytest.raises(ProcessingFailure) as caught:
        await finalized(ports, runtime, input, outcomes)
    assert caught.value.reason == "ENRICHMENT_INCOMPLETE"
    assert await ports.store.head("requests/req_1/result.json") is None
    return caught.value


async def receipts(ports, item_id: str, request_id="req_1", run_id="run_1") -> list[dict]:
    prefix = f"requests/{request_id}/attempts/{run_id}/receipts/{item_id}/"
    keys = await ports.store.list_prefix(prefix)
    return [json.loads(await ports.store.get(f"{prefix}{n}.json")) for n in range(1, len(keys) + 1)]


async def vlm_items(ports, inv: InventoryRef) -> list[dict]:
    return [i for i in await items_of(ports, inv) if i["method"] in VLM_METHODS]


async def clones(ports, inv: InventoryRef, count: int) -> InventoryRef:
    """An inventory of `count` picture-interpretation items cloned from the first picture."""
    (item,) = [i for i in await vlm_items(ports, inv) if i["method"] == "picture-interpretation"]
    copies = [{**item, "item_id": f"picture-interpretation:#/pictures/{n}",
               "target_ref": f"#/pictures/{n}"} for n in range(count)]  # fmt: skip
    return await with_items(ports, inv, copies)


def decoded(url: str) -> bytes:
    prefix = "data:image/png;base64,"
    assert url.startswith(prefix)
    return base64.b64decode(url[len(prefix) :])


def size(png: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(png)) as image:
        return image.size


# --- the methods, through the Activity -----------------------------------------------------


async def test_each_picture_is_one_request_with_the_page_and_the_crop(ports, runtime):
    input = await native(ports, runtime, enriched_paper())

    await run_vlm(ports, runtime, input.inventory)

    pictures = [i for i in await vlm_items(ports, input.inventory)
                if i["method"] == "picture-interpretation"]  # fmt: skip
    requests = ports.vlm.requests
    assert [schema_name(r) for r in requests] == ["picture-interpretation"] * 2
    for item, request in zip(pictures, requests, strict=True):
        assert "model" not in request
        response_format = request["response_format"]
        assert response_format["type"] == "json_schema"
        assert response_format["json_schema"]["strict"] is True
        page, crop = map(decoded, images(request))
        page_ref, picture_ref = item["input_refs"][1], item["input_refs"][0]
        assert size(page) == size(await ports.store.get(page_ref["ref"]))
        assert size(crop) == size(await ports.store.get(picture_ref["ref"]))


async def test_code_with_a_text_layer_sends_nothing(ports, runtime):
    input = await native(ports, runtime, enriched_paper())

    outcomes = await run_vlm(ports, runtime, input.inventory)

    assert "code" not in [schema_name(r) for r in ports.vlm.requests]
    (listing,) = [r for i, r in (await records(ports, outcomes)).items() if i.startswith("code:")]
    assert listing["content"] == "\n".join(CODE)
    assert listing["signals"] == {"indent_quantized": True}


async def test_code_without_a_text_layer_is_read_by_the_vlm(ports, runtime):
    input = await native(ports, runtime, enriched_paper())
    items = await vlm_items(ports, input.inventory)
    (item,) = [i for i in items if i["method"] == "code"]
    inv = await with_items(ports, input.inventory, [{**item, "bbox": EMPTY_BOX}])
    ports = dataclasses.replace(
        ports, vlm=answers(completion(json.dumps({"code": "def f():\n    return 1  \n\n"})))
    )

    (outcome,) = await run_vlm(ports, runtime, inv)

    (request,) = ports.vlm.requests
    assert schema_name(request) == "code"
    (crop,) = map(decoded, images(request))
    record = (await records(ports, [outcome]))[outcome.item_id]
    assert (record["outcome"], record["content"]) == ("success", "def f():\n    return 1")
    assert record["signals"] == {"vlm_fallback": True}
    (evidence,) = record["evidence_refs"]
    assert await ports.store.get(evidence) == crop


async def test_picture_interpretation_fields_are_recorded_one_by_one(ports, runtime):
    input = await native(ports, runtime, one_picture_paper())

    (outcome,) = await run_vlm(ports, runtime, input.inventory)

    record = (await records(ports, [outcome]))[outcome.item_id]
    assert record["origin"] == "interpretation"
    assert record["outcome"] == "success"
    expected = CANNED["picture-interpretation"]
    assert set(record["fields"]) == set(picture_interpretation.FIELDS)
    for name, field in record["fields"].items():
        assert (field["outcome"], field["reason"], field["content"]) == (
            "success",
            None,
            expected[name],
        )
        assert field["contradictions"] == []
    (answer,) = [canned(r) for r in ports.vlm.requests]
    assert await ports.store.get(record["provider_artifact_ref"]) == answer.body


async def test_a_blank_field_fails_alone_and_fails_the_request(ports, runtime):
    input = await native(ports, runtime, one_picture_paper())
    blank = {**CANNED["picture-interpretation"], "caption": "  "}
    ports = dataclasses.replace(ports, vlm=answers(completion(json.dumps(blank))))

    outcomes = await run_vlm(ports, runtime, input.inventory)
    failure = await failure_of(ports, runtime, input, outcomes)

    fields = (await records(ports, outcomes))[outcomes[0].item_id]["fields"]
    assert {name: (f["outcome"], f["reason"]) for name, f in fields.items()} == {
        "caption": ("failed", "EMPTY_OUTPUT"),
        "chart_values": ("success", None),
        "description": ("success", None),
        "figure_type": ("success", None),
    }
    assert fields["description"]["content"] == blank["description"]
    # Rule per field: the one blank field is the one missing result.
    assert failure.metadata == {
        "failed": "1", "not_run": "0", "item_id": "picture-interpretation:#/pictures/0/caption",
    }  # fmt: skip
    assert failure.retryable is False


async def test_a_refused_picture_fails_every_field(ports, runtime):
    input = await native(ports, runtime, one_picture_paper())
    ports = dataclasses.replace(ports, vlm=answers("REFUSE"))

    outcomes = await run_vlm(ports, runtime, input.inventory)
    failure = await failure_of(ports, runtime, input, outcomes)

    fields = (await records(ports, outcomes))[outcomes[0].item_id]["fields"]
    assert [(f["outcome"], f["reason"]) for f in fields.values()] == [
        ("failed", "MODEL_REFUSAL")
    ] * 4
    assert (failure.metadata["failed"], failure.retryable) == ("4", False)


@pytest.mark.parametrize(
    ("latex", "status"),
    [
        ("L = 2x + 3y - 7 = 0", ("unverified", None)),
        (r"L = 2x + 3y - 7 = 0 \tag{1}", ("unverified", None)),
        ("L = 2x + 5y - 7 = 0", ("disputed", "FORMULA_NATIVE_MISMATCH")),  # a number differs
        ("L = 2x - 3y - 7 = 0", ("disputed", "FORMULA_NATIVE_MISMATCH")),  # an operator differs
        ("L = 2x + 3y - 7 = 0 = 0", ("disputed", "FORMULA_NATIVE_MISMATCH")),  # one too many
        (r"\mathcal{L} = 2x + 3y - 7 = 0", ("disputed", "FORMULA_NATIVE_MISMATCH")),  # a style
    ],
)
async def test_a_formula_that_contradicts_the_text_layer_is_disputed(ports, runtime, latex, status):
    input = await native(ports, runtime, formula_paper())
    ports = dataclasses.replace(ports, vlm=answers(completion(json.dumps({"latex": latex}))))

    outcomes = await run_vlm(ports, runtime, input.inventory)
    result = await finalized(ports, runtime, input, outcomes)

    (request,) = ports.vlm.requests
    assert schema_name(request) == "formula"
    (enrichment,) = [e for e in result["enrichments"] if e["method_ref"]["id"] == "formula"]
    assert (enrichment["status"], enrichment["status_reason"]) == status
    assert enrichment["content"] == latex
    assert "2 x + 3 y - 7 = 0" in enrichment["signals"]["native_text"]
    (crop_ref,) = enrichment["evidence_refs"]
    crop = await ports.store.get(crop_ref)
    assert decoded(images(request)[0]) == crop
    item = next(i for i in await items_of(ports, input.inventory) if i["method"] == "formula")
    box = item["bbox"]
    width, height = size(crop)
    # The page image has 2.0 pixels per PDF point.
    assert 0.8 * 2 * (box["r"] - box["l"]) <= width <= 1.2 * 2 * (box["r"] - box["l"])
    assert 0.8 * 2 * abs(box["t"] - box["b"]) <= height <= 1.2 * 2 * abs(box["t"] - box["b"])


async def test_a_formula_without_a_text_layer_has_nothing_to_contradict(ports, runtime):
    input = await native(ports, runtime, formula_paper())
    item = next(i for i in await items_of(ports, input.inventory) if i["method"] == "formula")
    inputs = [await ports.store.get(source["ref"]) for source in item["input_refs"]]
    blank: InventoryItem = {**item, "bbox": EMPTY_BOX}  # type: ignore[typeddict-item]

    output = formula.parse(blank, inputs, json.dumps({"latex": "x = 1"}))

    assert (output.outcome, output.content, output.contradictions) == ("success", "x = 1", [])
    assert output.signals == {"native_text": ""}


@pytest.mark.parametrize(
    ("native", "latex", "expected"),
    [
        ("a ≤ 2b", r"a \leq 2b", False),
        ("a ≥ 2 ≠ b", r"a \ge 2 \ne b", False),
        ("x ≈ 0.5 − y", r"x \approx 0.5 - y \tag{2.1a}", False),
        ("a ≤ 2b", "a < 2b", True),
        ("αβ", r"\alpha\beta = 1", False),  # nothing to compare on the native side
    ],
)
def test_text_layer_signs_compare_like_their_latex_commands(native, latex, expected):
    assert formula.mismatch(native, latex) is expected


@pytest.mark.parametrize(
    ("native", "latex", "expected"),
    [
        ("ℒ(θ) = 𝔼[x]", r"\mathcal{L}(\theta) = \mathbb{E}[x]", False),
        ("ℒ(θ) = 𝔼[x]", r"\mathscr L(\theta) = \mathbb E[x]", False),  # unbraced, script
        ("𝒜ℬ ⊂ ℝ", r"\mathcal{AB} \subset \mathbb{R}", False),  # a group of letters
        ("ℒ", r"\mathcal{\bar{L}}", False),  # a command and a nested group inside
        ("ℒ(θ) = 𝔼[x]", r"L(\theta) = \mathbb{E}[x]", True),  # calligraphic lost
        ("ℒ(θ) = 𝔼[x]", r"\mathcal{L}(\theta) = E[x]", True),  # blackboard lost
        ("L(θ) = E[x]", r"\mathcal{L}(\theta) = E[x]", True),  # calligraphic added
        ("ℒ(θ) = 𝔼[x]", r"\mathcal{L}(\theta) = \mathcal{E}[x]", True),  # the other style
        ("αβ", r"\mathcal{A}\beta", False),  # no capital letter on the native side
        ("ℒ = 1", r"\mathcal{L} = 2", True),  # digits still compared
    ],
)
def test_calligraphic_and_blackboard_capitals_compare_with_their_latex_styles(
    native, latex, expected
):
    assert formula.mismatch(native, latex) is expected


async def styled_formula(
    ports, runtime, calligraphic: str, blackboard: str
) -> tuple[InventoryItem, list[bytes]]:
    """formula_paper's formula item, widened to the page, with the source swapped for the
    styled_equation paper; the item and its inputs."""
    input = await native(ports, runtime, formula_paper())
    item = next(i for i in await items_of(ports, input.inventory) if i["method"] == "formula")
    inputs = [await ports.store.get(source["ref"]) for source in item["input_refs"]]
    inputs[1] = formula_paper(styled_equation(calligraphic, blackboard))
    # The styled fonts are not embedded, so their widths may move the line sideways.
    return {**item, "bbox": {**item["bbox"], "l": 0.0, "r": 612.0}}, inputs  # type: ignore[typeddict-item]


@pytest.mark.parametrize(
    ("calligraphic", "blackboard"),
    [
        ("CMSY10", "MSBM10"),
        ("ABCDEF+txsys", "GHIJKL+PazoMathBlackboardBold"),  # subset prefixes
        ("LMMathSymbols8-Regular", "MSBM7"),
    ],
)
async def test_the_text_layer_font_gives_a_capital_its_style(
    ports, runtime, calligraphic, blackboard
):
    wide, inputs = await styled_formula(ports, runtime, calligraphic, blackboard)

    kept = formula.parse(
        wide, inputs, json.dumps({"latex": r"\mathcal{L} = 2x + 3y - 7 + \mathbb{E} = 0"})
    )
    lost = formula.parse(wide, inputs, json.dumps({"latex": "L = 2x + 3y - 7 + E = 0"}))

    assert "ℒ = 2 x + 3 y - 7 + 𝔼 = 0" in kept.signals["native_text"]
    assert (kept.contradictions, lost.contradictions) == ([], ["FORMULA_NATIVE_MISMATCH"])


async def test_a_capital_in_a_text_or_math_italic_font_has_no_style(ports, runtime):
    wide, inputs = await styled_formula(ports, runtime, "CMMI10", "CMR10")

    output = formula.parse(wide, inputs, json.dumps({"latex": "L = 2x + 3y - 7 + E = 0"}))

    assert "L = 2 x + 3 y - 7 + E = 0" in output.signals["native_text"]
    assert output.contradictions == []


def test_a_method_runs_where_its_package_shape_says(runtime):
    # A new method needs only its package and a profile entry: request/parse means the VLM
    # Activity, run means the local one.
    item_methods = [m for m in runtime.profile.methods.values() if hasattr(m.package, "TARGET")]

    assert {m.id for m in item_methods if m.service == "vlm"} == set(VLM_METHODS)
    assert {m.id for m in item_methods if m.service is None} == {"picture-ocr", "table-status"}


def test_the_model_is_the_shared_vlm_component(runtime):
    assert enrich_vlm.model(runtime.profile) == "gpt-6-luna"


def test_vlm_methods_that_disagree_on_the_model_are_refused(runtime):
    methods = dict(runtime.profile.methods)
    methods["formula"] = dataclasses.replace(methods["formula"], components=("openai/other",))
    profile: ProcessingProfile = dataclasses.replace(runtime.profile, methods=methods)

    with pytest.raises(ValueError):
        enrich_vlm.model(profile)


# --- receipts --------------------------------------------------------------------------------


async def test_every_send_has_a_complete_receipt(ports, runtime):
    input = await native(ports, runtime, one_picture_paper())

    (outcome,) = await run_vlm(ports, runtime, input.inventory)

    (request,) = ports.vlm.requests
    answer = canned(request)
    (receipt,) = await receipts(ports, outcome.item_id)
    method = runtime.profile.methods["picture-interpretation"]
    params = json.dumps(request, sort_keys=True, separators=(",", ":")).encode()
    assert {k: receipt[k] for k in ("item_id", "method", "attempt", "params_digest")} == {
        "item_id": outcome.item_id,
        "method": method.ref,
        "attempt": 1,
        "params_digest": hashlib.sha256(params).hexdigest(),
    }
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z", receipt["sent_at"])
    assert (receipt["result"], receipt["reason"]) == ("ok", None)
    assert receipt["result_digest"] == hashlib.sha256(answer.body).hexdigest()
    assert (receipt["model"], receipt["system_fingerprint"]) == (answer.model, None)
    assert receipt["usage"] == answer.usage
    assert 0 <= receipt["latency_ms"] < 60_000


async def test_a_receipt_is_written_before_its_request_is_sent(ports, runtime):
    input = await native(ports, runtime, one_picture_paper())
    item_id = "picture-interpretation:#/pictures/0"
    seen = []

    async def answer(request: dict) -> Completion:
        seen.append(await receipts(ports, item_id))
        return canned(request)

    ports = dataclasses.replace(ports, vlm=FakeInference(answer))

    await run_vlm(ports, runtime, input.inventory)

    ((receipt,),) = seen
    assert receipt["attempt"] == 1
    assert "result" not in receipt


async def test_receipts_left_by_a_killed_worker_count_as_attempts(ports, runtime):
    input = await native(ports, runtime, one_picture_paper())
    item_id = "picture-interpretation:#/pictures/0"
    for n in (1, 2):  # sent, then the worker died before completing the receipt
        sent = {"item_id": item_id, "method": "picture-interpretation@1", "attempt": n,
                "params_digest": "0" * 64, "sent_at": "2026-10-31T00:00:00Z"}  # fmt: skip
        await ports.store.put(
            f"requests/req_1/attempts/run_1/receipts/{item_id}/{n}.json", json.dumps(sent).encode()
        )
    ports = dataclasses.replace(ports, vlm=answers(unavailable(), unavailable()))

    (outcome,) = await run_vlm(ports, runtime, input.inventory)

    assert len(ports.vlm.requests) == 1
    assert [r["attempt"] for r in await receipts(ports, item_id)] == [1, 2, 3]
    record = (await records(ports, [outcome]))[item_id]
    assert (record["outcome"], record["reason"]) == ("failed", "SERVICE_UNAVAILABLE")


async def test_an_invalid_answer_from_an_earlier_attempt_is_remembered(ports, runtime):
    input = await native(ports, runtime, one_picture_paper())
    item_id = "picture-interpretation:#/pictures/0"
    first = {"item_id": item_id, "method": "picture-interpretation@1", "attempt": 1,
             "params_digest": "0" * 64, "sent_at": "2026-10-31T00:00:00Z", "result": "invalid",
             "reason": "SCHEMA_INVALID", "latency_ms": 900, "usage": {}, "result_digest": None,
             "model": "fake", "system_fingerprint": None}  # fmt: skip
    await ports.store.put(
        f"requests/req_1/attempts/run_1/receipts/{item_id}/1.json", json.dumps(first).encode()
    )
    ports = dataclasses.replace(ports, vlm=answers("BAD"))

    (outcome,) = await run_vlm(ports, runtime, input.inventory)

    assert len(ports.vlm.requests) == 1
    record = (await records(ports, [outcome]))[item_id]
    assert (record["outcome"], record["reason"]) == ("failed", "SCHEMA_INVALID")


# --- the retry matrix (#93 §3.4) -------------------------------------------------------------

OK = "OK"


@pytest.mark.parametrize(
    ("script", "results", "outcome", "sleeps"),
    [
        ([unavailable()] * 3, ["unavailable"] * 3, ("failed", "SERVICE_UNAVAILABLE"),
         [(1, 2), (2, 4)]),
        ([unavailable("CONNECTION"), OK], ["unavailable", "ok"], ("success", None), [(1, 2)]),
        ([unavailable("HTTP_5XX"), unavailable("HTTP_429"), OK], ["unavailable"] * 2 + ["ok"],
         ("success", None), [(1, 2), (2, 4)]),
        (["BAD", OK], ["invalid", "ok"], ("success", None), []),
        (["BAD", "BAD"], ["invalid"] * 2, ("failed", "SCHEMA_INVALID"), []),
        (["EMPTY", "EMPTY"], ["invalid"] * 2, ("failed", "EMPTY_OUTPUT"), []),
        (["REFUSE"], ["refused"], ("failed", "MODEL_REFUSAL"), []),
        (["BAD", unavailable(), unavailable()], ["invalid"] + ["unavailable"] * 2,
         ("failed", "SERVICE_UNAVAILABLE"), [(1, 2)]),
        ([unavailable(), "BAD", "BAD"], ["unavailable"] + ["invalid"] * 2,
         ("failed", "SCHEMA_INVALID"), [(1, 2)]),
    ],
    ids=["timeouts", "connect-then-ok", "5xx-429-ok", "invalid-then-ok", "invalid-twice",
         "empty-twice", "refusal", "invalid-then-timeouts", "timeout-then-invalid-twice"],
)  # fmt: skip
async def test_the_retry_matrix(ports, runtime, script, results, outcome, sleeps):
    input = await native(ports, runtime, one_picture_paper())
    script = [s for s in script if s != OK]  # after the script, answers are canned (ok)
    ports = dataclasses.replace(ports, vlm=answers(*script))
    item_id = "picture-interpretation:#/pictures/0"

    (ref,) = await run_vlm(ports, runtime, input.inventory)

    assert len(ports.vlm.requests) == len(results)
    assert [r["result"] for r in await receipts(ports, item_id)] == results
    record = (await records(ports, [ref]))[item_id]
    assert (record["outcome"], record["reason"]) == outcome
    clock = ports.clock
    assert isinstance(clock, FakeClock)
    assert len(clock.sleeps) == len(sleeps)
    for slept, (low, high) in zip(clock.sleeps, sleeps, strict=True):
        assert low <= slept <= high


async def test_no_send_is_scheduled_past_the_stage_budget(ports, runtime):
    runtime = with_runtime(runtime, enrichment_stage_budget_s={"hard": 0.9})
    input = await native(ports, runtime, one_picture_paper())
    ports = dataclasses.replace(ports, vlm=answers(*[unavailable()] * 3))

    (ref,) = await run_vlm(ports, runtime, input.inventory)

    assert len(ports.vlm.requests) == 1
    assert ports.clock.sleeps == []  # type: ignore[attr-defined]
    record = (await records(ports, [ref]))[ref.item_id]
    assert (record["outcome"], record["reason"]) == ("failed", "SERVICE_UNAVAILABLE")


async def test_the_stage_budget_bounds_first_sends_too(ports, runtime):
    runtime = with_runtime(runtime, vlm_concurrency_per_document=1)
    input = await native(ports, runtime, two_picture_paper())
    clock = ports.clock
    assert isinstance(clock, FakeClock)

    def slow(request: dict) -> Completion:
        clock.now += 300  # longer than the hard budget of 240 s
        return canned(request)

    ports = dataclasses.replace(ports, vlm=FakeInference(slow))

    outcomes = await run_vlm(ports, runtime, input.inventory)

    assert len(ports.vlm.requests) == 1
    by_id = await records(ports, outcomes)
    assert [(r["outcome"], r["reason"]) for r in by_id.values()] == [
        ("success", None),
        ("failed", "SERVICE_UNAVAILABLE"),
    ]


# --- what fails the document -----------------------------------------------------------------


@pytest.mark.parametrize("earlier", [0, 1])
async def test_a_send_past_the_request_cap_fails_the_document(ports, runtime, earlier):
    runtime = with_runtime(
        runtime, request_cap={"per_item": 0, "extra": 1}, vlm_concurrency_per_document=1
    )
    input = await native(ports, runtime, two_picture_paper())
    for n in range(earlier):  # a send of another vlm Activity of this attempt
        await ports.store.put(f"requests/req_1/attempts/run_1/receipts/code:#/x/{n}/1.json", b"{}")

    with pytest.raises(ProcessingFailure) as caught:
        await run_vlm(ports, runtime, input.inventory)

    failure = caught.value
    assert (failure.cause, failure.category, failure.reason) == (
        "platform",
        "configuration",
        "REQUEST_CAP_EXCEEDED",
    )
    assert failure.metadata["limit"] == "1"
    assert failure.metadata["item_id"].startswith("picture-interpretation:")
    # A chain stays within the cap by itself, so passing it is a defect a rerun meets again.
    assert failure.retryable is False
    assert len(ports.vlm.requests) == 1 - earlier


# 401, 403, 404, 3xx: a deployment fix lets a rerun pass; other statuses reject the content.
@pytest.mark.parametrize(
    "status, retryable",
    [(301, True), (307, True), (401, True), (403, True), (404, True),
     (400, False), (413, False), (422, False)],
)  # fmt: skip
async def test_a_rejected_request_fails_the_document(ports, runtime, status, retryable):
    input = await native(ports, runtime, one_picture_paper())
    ports = dataclasses.replace(ports, vlm=answers(RequestRejected(status)))

    with pytest.raises(ProcessingFailure) as caught:
        await run_vlm(ports, runtime, input.inventory)

    failure = caught.value
    assert (failure.cause, failure.category, failure.reason) == (
        "platform",
        "configuration",
        "INFERENCE_REQUEST_REJECTED",
    )
    assert failure.metadata == {
        "item_id": "picture-interpretation:#/pictures/0", "status": str(status),
    }  # fmt: skip
    assert failure.retryable is retryable


async def test_a_worker_without_a_transport_fails_before_any_receipt(ports, runtime):
    input = await native(ports, runtime, one_picture_paper())
    ports = dataclasses.replace(ports, vlm=None)

    with pytest.raises(ProcessingFailure) as caught:
        await run_vlm(ports, runtime, input.inventory)

    failure = caught.value
    assert (failure.category, failure.reason) == ("configuration", "METHOD_UNAVAILABLE")
    assert failure.retryable is True
    assert await receipts(ports, "picture-interpretation:#/pictures/0") == []


class TakenReceipts(DictObjectStore):
    """A store where every receipt number is already taken, as when another worker sends the
    same chain in this attempt."""

    async def put_if_absent(self, key: str, data: bytes) -> bool:
        if "/receipts/" in key:
            self.objects[key] = b"{}"  # the other worker's receipt
            return False
        return await super().put_if_absent(key, data)


async def test_a_receipt_another_worker_took_fails_the_document_retryably(ports, runtime):
    ports = dataclasses.replace(ports, store=TakenReceipts())
    input = await native(ports, runtime, one_picture_paper())

    with pytest.raises(ProcessingFailure) as caught:
        await run_vlm(ports, runtime, input.inventory)

    failure = caught.value
    assert (failure.category, failure.reason, failure.retryable) == (
        "integrity", "RECEIPT_CONFLICT", True,
    )  # fmt: skip
    assert len(ports.vlm.requests) == 0


# --- reuse, concurrency, heartbeat -----------------------------------------------------------


async def test_a_second_run_sends_nothing(ports, runtime):
    input = await native(ports, runtime, enriched_paper())
    first = await run_vlm(ports, runtime, input.inventory)
    sent = len(ports.vlm.requests)
    objects = dict(ports.store.objects)  # type: ignore[attr-defined]

    again = await run_vlm(ports, runtime, input.inventory, "req_2", "run_2")

    assert sent == 2
    assert len(ports.vlm.requests) == sent  # V3: no VLM call the second time
    assert again == [dataclasses.replace(o, reused=True) for o in first]
    assert ports.store.objects == objects  # type: ignore[attr-defined]


async def test_v3_bumping_one_vlm_method_recomputes_only_its_items(ports, runtime):
    """#135 V3: a profile that lists picture-interpretation@2 (new version, new package digest)
    reuses every parse group, the assembly, the OCR and the formula; only the picture goes to
    the VLM again, and the inventory, whose key holds the method identities, is rebuilt."""
    pdf = write_pdf([
        Page(lines=["1 Architecture", *BODY], picture=True, picture_text=PICTURE_WORDS),
        Page(lines=["2 Method", *BODY, "", EQUATION, "", "Line after the equation continues."]),
    ])  # fmt: skip
    first = await native(ports, runtime, pdf)
    await enrich_local.run(EnrichInput("doc_1", first.inventory, "req_1", "run_1"), ports, runtime)
    await run_vlm(ports, runtime, first.inventory)
    assert len(ports.vlm.requests) == 2  # the picture and the formula

    picture = runtime.profile.methods["picture-interpretation"]
    bumped = dataclasses.replace(picture, version=2, module_digest="0" * 64)
    methods = {**runtime.profile.methods, "picture-interpretation": bumped}
    upgraded = dataclasses.replace(
        runtime, profile=dataclasses.replace(runtime.profile, methods=methods)
    )

    again = await native(ports, upgraded, pdf, request_id="req_2")
    local = await enrich_local.run(
        EnrichInput("doc_1", again.inventory, "req_2", "run_2"), ports, upgraded
    )
    vlm = await run_vlm(ports, upgraded, again.inventory, "req_2", "run_2")

    assert all(group.reused for group in again.groups) and again.assembly.reused
    assert not again.inventory.reused
    assert all(outcome.reused for outcome in local)
    assert len(ports.vlm.requests) == 3
    assert {o.item_id.split(":")[0]: o.reused for o in vlm} == {
        "picture-interpretation": False,
        "formula": True,
    }


async def test_items_run_four_at_a_time(ports, runtime):
    input = await native(ports, runtime, one_picture_paper())
    inv = await clones(ports, input.inventory, 6)
    flight = {"now": 0, "max": 0}

    async def answer(request: dict) -> Completion:
        flight["now"] += 1
        flight["max"] = max(flight["max"], flight["now"])
        await asyncio.sleep(0.05)
        flight["now"] -= 1
        return canned(request)

    ports = dataclasses.replace(ports, vlm=FakeInference(answer))

    outcomes = await run_vlm(ports, runtime, inv)

    assert flight["max"] == runtime.settings["vlm_concurrency_per_document"] == 4
    assert [o.item_id for o in outcomes] == [f"picture-interpretation:#/pictures/{n}"
                                             for n in range(6)]  # fmt: skip


async def test_every_item_run_or_reused_sends_a_heartbeat(ports, runtime):
    beats = []
    ports = dataclasses.replace(ports, heartbeat=lambda: beats.append(1))
    input = await native(ports, runtime, enriched_paper())

    outcomes = await run_vlm(ports, runtime, input.inventory)
    await run_vlm(ports, runtime, input.inventory)

    assert len(beats) == 2 * len(outcomes) == 6


# --- SERVICE_UNAVAILABLE and reruns ---------------------------------------------------------


async def test_service_unavailable_is_never_registered_and_fails_the_request_retryably(
    ports, runtime
):
    input = await native(ports, runtime, one_picture_paper())
    ports = dataclasses.replace(ports, vlm=answers(*[unavailable()] * 3))

    (outcome,) = await run_vlm(ports, runtime, input.inventory)
    failure = await failure_of(ports, runtime, input, [outcome])

    assert outcome.ref.startswith("requests/req_1/attempts/run_1/outcomes/")
    assert (failure.category, failure.retryable) == ("platform", True)
    assert failure.metadata["item_id"] == "picture-interpretation:#/pictures/0/caption"


async def test_a_rerun_sends_again_instead_of_reusing_the_failure(ports, runtime):
    input = await native(ports, runtime, one_picture_paper())
    down = dataclasses.replace(ports, vlm=answers(*[unavailable()] * 3))
    await run_vlm(down, runtime, input.inventory)

    (outcome,) = await run_vlm(ports, runtime, input.inventory, "req_2", "run_2")

    assert len(ports.vlm.requests) == 1
    assert not outcome.reused
    assert outcome.ref.startswith("documents/doc_1/items/")
    record = (await records(ports, [outcome]))[outcome.item_id]
    assert record["outcome"] == "success"


async def test_a_rerun_registers_its_own_answer_not_the_failed_attempts(ports, runtime):
    input = await native(ports, runtime, one_picture_paper())
    down = dataclasses.replace(ports, vlm=answers("BAD", unavailable(), unavailable()))
    (failed,) = await run_vlm(down, runtime, input.inventory)
    failed_record = (await records(ports, [failed]))[failed.item_id]

    (outcome,) = await run_vlm(ports, runtime, input.inventory, "req_2", "run_2")

    assert failed_record["provider_artifact_ref"].startswith(
        "requests/req_1/attempts/run_1/outcomes/"
    )
    # The last Completion of the failed chain was the invalid one; the timeouts brought none.
    assert await ports.store.get(failed_record["provider_artifact_ref"]) == (
        completion("{not json").body
    )
    record = (await records(ports, [outcome]))[outcome.item_id]
    (request,) = ports.vlm.requests
    assert record["provider_artifact_ref"].startswith("documents/doc_1/items/")
    assert await ports.store.get(record["provider_artifact_ref"]) == canned(request).body


# --- V7: hung transports under the real adapter ----------------------------------------------


@pytest.mark.parametrize("variant", ["silent", "headers", "drip"])
async def test_v7_a_hung_service_ends_the_item_and_fails_the_request_retryably(
    ports, runtime, variant
):
    total_s = 0.3
    hang = Hang(variant)
    chat = OpenAIChat(httpx.AsyncClient(transport=hang), "http://vlm.test/v1", {}, "gpt-6-luna",
                      connect_s=5, total_s=total_s)  # fmt: skip
    input = await native(ports, runtime, one_picture_paper())
    ports = dataclasses.replace(ports, vlm=chat)
    item_id = "picture-interpretation:#/pictures/0"

    (outcome,) = await run_vlm(ports, runtime, input.inventory)
    failure = await failure_of(ports, runtime, input, [outcome])

    sent = await receipts(ports, item_id)
    assert [(r["result"], r["reason"]) for r in sent] == [("unavailable", "TIMEOUT")] * 3
    assert all(total_s * 1000 <= r["latency_ms"] <= (total_s + 5) * 1000 for r in sent)
    assert hang.ended() == 3
    record = (await records(ports, [outcome]))[item_id]
    assert (record["outcome"], record["reason"]) == ("failed", "SERVICE_UNAVAILABLE")
    assert failure.retryable is True


# --- #202: configured headers stay out of receipts and logs -----------------------------------

SECRET = "hdr-s3cr3t-value"


@pytest.mark.parametrize("status", [200, 401])
async def test_a_configured_header_is_sent_and_stays_out_of_receipts_and_logs(
    ports, runtime, caplog, status
):
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.headers["x-policy-token"])
        if status != 200:
            return httpx.Response(status, content=b"unauthorized")
        return httpx.Response(200, content=canned(json.loads(request.content)).body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    chat = OpenAIChat(client, "http://vlm.test/v1", {"X-Policy-Token": SECRET}, "gpt-6-luna",
                      connect_s=5, total_s=60)  # fmt: skip
    input = await native(ports, runtime, one_picture_paper())
    ports = dataclasses.replace(ports, vlm=chat)
    caplog.set_level(logging.DEBUG)

    if status == 200:
        await run_vlm(ports, runtime, input.inventory)
    else:
        with pytest.raises(ProcessingFailure) as caught:
            await run_vlm(ports, runtime, input.inventory)
        assert SECRET not in repr(caught.value) + repr(caught.value.__cause__)

    assert sent and set(sent) == {SECRET}
    keys = await ports.store.list_prefix("")
    assert any("/receipts/" in key for key in keys)
    stored = [await ports.store.get(key) for key in keys]
    assert all(SECRET.encode() not in body for body in stored)
    assert caplog.records and SECRET not in caplog.text


# --- V9: receipt overhead --------------------------------------------------------------------


class TimingStore:
    """Wraps a store and records each call on an attempt's receipts and request-cap entries
    as (method, key, seconds),
    under the task that made it: the stage's own task, or the task that sends one item."""

    def __init__(self, store) -> None:
        self.store = store
        self.per_task: dict[asyncio.Task | None, list[tuple[str, str, float]]] = {}

    def __getattr__(self, name: str):
        call = getattr(self.store, name)

        async def timed(key: str, *args):
            started = time.perf_counter()
            try:
                return await call(key, *args)
            finally:
                if "/receipts" in key or "/request-cap/" in key:
                    taken = time.perf_counter() - started
                    self.per_task.setdefault(asyncio.current_task(), []).append((name, key, taken))

        return timed


@pytest.fixture(params=["dict", pytest.param("s3", marks=pytest.mark.s3)])
async def v9_store(request):
    if request.param == "dict":
        return DictObjectStore()
    if not os.environ.get("KP_S3_ENDPOINT"):
        pytest.skip("KP_S3_ENDPOINT not set; start tests/s3/compose.yaml")
    store = S3ObjectStore.from_env()
    if not store.client.list_buckets()["Buckets"]:
        store.client.create_bucket(Bucket=store.bucket)
    return store


async def receipt_calls(ports, runtime, store):
    """One document's 30 requests on `store`, one per item: the calls TimingStore recorded in
    the stage's own task, and those in each item's task."""
    input = await native(ports, runtime, one_picture_paper())
    inv = await clones(ports, input.inventory, 30)
    for key, data in ports.store.objects.items():  # type: ignore[attr-defined]
        await store.put(key, data)
    timing = TimingStore(store)
    ports = dataclasses.replace(ports, store=timing)

    # A fresh document and attempt, so that nothing in a shared store is reused.
    fresh = uuid.uuid4().hex
    await run_vlm(ports, runtime, inv, run_id=f"run_{fresh}", document_uid=f"doc_{fresh}")

    assert len(ports.vlm.requests) == 30
    stage = timing.per_task.pop(asyncio.current_task())
    return stage, list(timing.per_task.values())


async def test_v9_each_request_claims_a_cap_entry_and_writes_its_own_receipt_twice(
    ports, runtime, v9_store
):
    """What the pull request gate holds of V9: the calls, whose number no runner changes."""
    stage, sends = await receipt_calls(ports, runtime, v9_store)

    # Once, when the stage starts: its receipts, then a probe that finds no claimed cap entry.
    assert [method for method, _, _ in stage] == ["list_prefix", "head"]
    for calls in sends:  # the cap entry, then its receipt written before the send and after
        assert [method for method, _, _ in calls] == ["put_if_absent", "put_if_absent", "put"]
        assert "/request-cap/vlm/" in calls[0][1]
        assert calls[1][1] == calls[2][1]
    assert len(sends) == len({calls[0][1] for calls in sends}) == 30
    assert len({calls[1][1] for calls in sends}) == 30


@pytest.mark.skipif(
    not os.environ.get("KP_WALLCLOCK"),
    reason="asserts wall-clock time: docs/validation/80/t4-receipt-overhead says when to run it",
)
async def test_v9_receipts_add_under_100_ms_per_request_at_p95(ports, runtime, v9_store):
    _, sends = await receipt_calls(ports, runtime, v9_store)
    per_request = [sum(seconds for _, _, seconds in calls) for calls in sends]

    assert len(per_request) == 30
    p95 = statistics.quantiles(per_request, n=20)[-1]
    print(f"V9 p95 receipt overhead {p95 * 1000:.1f} ms over {len(per_request)} requests")
    assert 0 < p95 < 0.1


async def test_an_exception_inside_a_vlm_method_is_a_method_failure(ports, runtime, monkeypatch):
    input = await native(ports, runtime, enriched_paper())

    def broken(item, inputs):
        raise RuntimeError("bug")

    monkeypatch.setattr(code, "request", broken)

    with pytest.raises(ProcessingFailure) as caught:
        await run_vlm(ports, runtime, input.inventory)

    failure = caught.value
    assert (failure.cause, failure.category, failure.reason) == (
        "platform",
        "method",
        "METHOD_ERROR",
    )
    assert failure.metadata["item_id"].startswith("code:#/texts/")


RECORDED = Path(__file__).parents[1] / "fixtures" / "vlm"


def recorded(method: str) -> list[str]:
    """The message content of each response gpt-6-luna gave on the public corpus (t4-seam-b)."""
    return [json.loads(path.read_bytes())["choices"][0]["message"]["content"]
            for path in sorted((RECORDED / method).glob("*.json"))]  # fmt: skip


def test_chart_value_roles_are_defined_in_the_schema_and_the_prompt():
    request = picture_interpretation.request({}, [b"crop", b"page"])  # type: ignore[typeddict-item]

    schema = request["response_format"]["json_schema"]["schema"]
    properties = schema["$defs"]["ChartValue"]["properties"]
    assert properties["x"]["type"] == ["number", "null"]
    (system,) = [m["content"] for m in request["messages"] if m["role"] == "system"]
    for field in ("series", "category", "x"):
        assert properties[field]["description"] in system


def test_recorded_picture_interpretations_parse_field_by_field():
    contents = recorded("picture-interpretation")
    assert contents

    for content in contents:
        if any(isinstance(v["x"], str) for v in json.loads(content)["chart_values"]):
            # answered before #211, when x could hold a label
            with pytest.raises(InvalidOutput) as caught:
                picture_interpretation.parse({}, [], content)  # type: ignore[typeddict-item]
            assert caught.value.reason == "SCHEMA_INVALID"
            continue
        output = picture_interpretation.parse({}, [], content)  # type: ignore[typeddict-item]

        assert output.outcome == "success"
        assert tuple(output.fields) == picture_interpretation.FIELDS
        assert output.content["figure_type"] in picture_interpretation.FIGURE_TYPES
        for field in output.fields.values():
            assert (field.outcome, field.reason) in {("success", None), ("failed", "EMPTY_OUTPUT")}


async def test_recorded_formulas_parse_and_follow_the_status_rule(ports, runtime):
    contents = recorded("formula")
    assert contents
    input = await native(ports, runtime, formula_paper())
    item = next(i for i in await items_of(ports, input.inventory) if i["method"] == "formula")
    inputs = [await ports.store.get(source["ref"]) for source in item["input_refs"]]
    blank: InventoryItem = {**item, "bbox": EMPTY_BOX}  # type: ignore[typeddict-item]

    for content in contents:
        latex = json.loads(content)["latex"]
        if not latex.strip():  # the model sometimes answers {"latex": ""} (corpus paper 16)
            with pytest.raises(InvalidOutput) as caught:
                formula.parse(blank, inputs, content)
            assert caught.value.reason == "EMPTY_OUTPUT"
            continue
        empty = formula.parse(blank, inputs, content)
        assert (empty.outcome, empty.content, empty.contradictions) == ("success", latex, [])
