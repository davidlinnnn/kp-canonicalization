"""The Document Summary on the summary worker (#155): three Activities around the
document_summary package, which shapes the output; kp_canonicalization.summarize runs them from the
workflow under the summary budget.

    documents/{document_uid}/items/{key}/sections.json        summary_sections, write-once
    documents/{document_uid}/items/{key}/excerpts/{index}.json  summary_sections, write-once
    documents/{document_uid}/items/{key}/chunks/{index}.json  summary_chunk, write-once
    documents/{document_uid}/items/{key}/responses/{sha256}.json  every answer body, by digest
    documents/{document_uid}/items/{key}/record.json, outcome.json  summary_overview
"""

import asyncio
import dataclasses
import json
import math
from typing import Any, NoReturn

from kp_canonicalization.identity import canonical_json
from kp_canonicalization.methods import InvalidOutput, MethodOutput
from kp_canonicalization.ports.inference import Completion, chat_completion
from kp_canonicalization.ports.object_store import ObjectNotFound, ObjectStore
from kp_canonicalization.profile import Method
from kp_canonicalization.stages import (
    ChunkInput,
    EnrichInput,
    NoAnswer,
    OutcomeRef,
    OverviewInput,
    Ports,
    ProcessingFailure,
    Runtime,
    SummaryPlan,
    enrichment_inputs,
    enrichment_key,
    in_thread,
    item_prefix,
    method_failure,
    read_verified,
    register,
    register_enrichment,
    registered,
    sha256,
)
from kp_canonicalization.stages.enrich_vlm import Sends, register_transient

Steps = dict[str, dict[str, int]]
STORE_CALLS_IN_FLIGHT = 16  # excerpt writes, chunk-result or receipt reads at once, per Activity
# #374: a child workflow's chunk Activities, about 5 history events each (docs/validation/374):
# about 5,000 events a child, below Temporal's 10,240 warning, and at most 2 children in #402's
# 5 MB shapes (1,064 chunks the most).
CHUNKS_PER_CHILD = 1000
# #389: a progress report at most every 10 minutes while chunks complete, so that a running
# summary reports within canonical processing's update_interval_s (1800 s, admission spec §7.3).
REPORT_EVERY_S = 600.0


CHUNK_ROUNDS = 4  # a chunk's map, its verifies, the repairs and their verifies, one after another
# the overview's last requests, each waiting for the one before: its two last reduces and their
# checks (#396), the guide before the last, and a second opening with its checks (#401)
OVERVIEW_TAIL_ROUNDS = 2 * CHUNK_ROUNDS + 1 + CHUNK_ROUNDS


def rounds(runtime: dict[str, Any], chunks: int, chunk_requests: int) -> float:
    """At most how many request times the chunk Activities of a plan take one after another
    (#396), with n = summary_concurrency_per_document chunks at once sharing one worker's r =
    summary_requests_per_worker requests in flight, every request taking the same time:
    chunk_requests / r + CHUNK_ROUNDS x (chunks x (1 / n - 1 / r) + 1), the proof in
    docs/validation/396."""
    n, r = runtime["summary_concurrency_per_document"], runtime["summary_requests_per_worker"]
    return chunk_requests / r + CHUNK_ROUNDS * (chunks * max(0.0, 1 / n - 1 / r) + 1)


def budgets(
    runtime: dict[str, Any], chunks: int, chunk_requests: int, overview_requests: int
) -> tuple[float, float]:
    """(the summary's budget, the overview Activity's least share of it), in seconds, of a plan
    of chunks, chunk_requests and overview_requests (#372). With s = summary_s_per_request and n
    = summary_concurrency_per_document (a setting): the overview's share is (ceil(overview_requests
    / n) + OVERVIEW_TAIL_ROUNDS) x s, the second term for its last requests, which run with fewer
    than n requests in flight (#396, #401); the chunks' is rounds() x s; the budget is their
    sum, at least summary_budget_s."""
    s, n = runtime["summary_s_per_request"], runtime["summary_concurrency_per_document"]
    overview = (math.ceil(overview_requests / n) + OVERVIEW_TAIL_ROUNDS) * s
    chunks_s = rounds(runtime, chunks, chunk_requests) * s
    return max(runtime["summary_budget_s"], chunks_s + overview), overview


def _method(runtime: Runtime) -> Method:
    (method,) = [m for m in runtime.profile.methods.values() if m.service == "summary"]
    return method


async def run_sections(input: EnrichInput, ports: Ports, runtime: Runtime) -> SummaryPlan:
    """The plan of the inventory's Document Summary item: the item of the profile's one method
    whose service is "summary".

    With the reuse key and prefix of enrich_local: when {prefix}/outcome.json is registered, the
    plan carries it (reused) and nothing else. Otherwise the package's sections(item, inputs) of
    the verified inputs is registered write-once at {prefix}/sections.json (the first writer's
    wins) and the plan carries it, the number of its chunks and the package's planned(document)
    requests, with their budgets(), CHUNKS_PER_CHILD and REPORT_EVERY_S. The package's
    excerpt(document, index) of each chunk is written write-once at
    {prefix}/excerpts/{index}.json, also when sections.json was already there.

    Errors (ProcessingFailure, cause "platform", metadata {"item_id"}): an input missing or
    differing from its sha256, integrity INPUT_DIGEST_MISMATCH; any exception from the package,
    method_failure().
    """
    method = _method(runtime)
    inventory = json.loads(await ports.store.get(input.inventory.ref))
    (item,) = [item for item in inventory["items"] if item["method"] == method.id]
    item_id = item["item_id"]
    key = enrichment_key(input.document_uid, item, method)
    prefix = item_prefix(input.document_uid, key)
    if existing := await registered(ports.store, f"{prefix}/outcome.json"):
        return SummaryPlan(item_id, key, None, 0, OutcomeRef(item_id, existing.ref,
                                                             existing.digest, True))  # fmt: skip
    inputs = await enrichment_inputs(ports.store, item, {}, asyncio.Lock())
    try:
        document = await in_thread(method.package.sections, item, inputs)
    except Exception as exc:
        raise method_failure(item_id, exc) from exc
    sections = await register(ports.store, f"{prefix}/sections.json", canonical_json(document))
    if sections.reused:
        document = json.loads(await ports.store.get(sections.ref))
    gate = asyncio.Semaphore(STORE_CALLS_IN_FLIGHT)

    async def write(index: int) -> None:
        excerpt = canonical_json(method.package.excerpt(document, index))
        async with gate:
            await ports.store.put_if_absent(f"{prefix}/excerpts/{index}.json", excerpt)

    await asyncio.gather(*(write(index) for index in range(len(document["chunks"]))))
    chunk_requests, overview_requests = method.package.planned(document)
    chunks = len(document["chunks"])
    budget_s, overview_share_s = budgets(
        runtime.settings, chunks, chunk_requests, overview_requests
    )
    return SummaryPlan(item_id, key, sections, chunks, None, chunk_requests, overview_requests,
                       budget_s, overview_share_s, CHUNKS_PER_CHILD, REPORT_EVERY_S)  # fmt: skip


async def run_chunk(input: ChunkInput, ports: Ports, runtime: Runtime) -> None:
    """Write {prefix}/chunks/{index}.json, unless it exists: the package's chunk(excerpt, ask) of
    {prefix}/excerpts/{index}.json plus {"steps": {step: {"calls", "prompt_tokens",
    "completion_tokens"}}, "responses": [names under prefix]} of this call's answers.
    ask(step, request, parse) is _ask(): Sends.send in directory "{item_id}/c{index}" (no
    deadline: the workflow's budget cancels the Activity), storing each answer body at
    {prefix}/responses/{sha256}.json before it returns, unless an earlier attempt of this
    Activity was already answered for the request.

    The cap counts the summary method's sends in the attempt (Sends.start with the directory),
    limit request_cap.per_planned_request x (the plan's chunk and overview requests) +
    request_cap.extra.

    A chain that ended with MODEL_REFUSAL, EMPTY_OUTPUT or SCHEMA_INVALID, or a request the
    package would not send (REQUEST_SIZE_EXCEEDED, #441), writes {"failed": reason} with the steps
    and responses instead; one that ended with SERVICE_UNAVAILABLE raises
    NoAnswer, so that Temporal retries the Activity, and writes nothing.

    Errors: Sends.send's; the excerpt missing, integrity SECTIONS_MISSING; any other exception
    from the package, method_failure().
    """
    plan = input.plan
    prefix = item_prefix(input.enrich.document_uid, plan.key)
    ref = f"{prefix}/chunks/{input.index}.json"
    if await ports.store.head(ref) is not None:
        return
    method = _method(runtime)
    try:
        excerpt = json.loads(await ports.store.get(f"{prefix}/excerpts/{input.index}.json"))
    except ObjectNotFound as exc:
        raise _missing(plan) from exc
    directory = f"{plan.item_id}/c{input.index}"
    sends = await _sends(ports, runtime, input.enrich, plan, math.inf, directory)
    steps: Steps = {}
    responses: list[str] = []
    earlier = await _earlier(ports.store, sends, directory)
    ask = _ask(ports.store, sends, plan, method, directory, prefix, steps, responses, earlier)
    try:
        result = await method.package.chunk(excerpt, ask)
    except Exception as exc:
        error = _leaf(exc)
        if not isinstance(error, NoAnswer) or error.reason == "SERVICE_UNAVAILABLE":
            _raise(plan.item_id, error, exc)
        result = {"failed": error.reason}
    record = {**result, "steps": steps, "responses": responses}
    await ports.store.put_if_absent(ref, canonical_json(record))


async def run_overview(input: OverviewInput, ports: Ports, runtime: Runtime) -> OutcomeRef:
    """The Document Summary's outcome record, from every chunk's result.

    When input.complete is False, a failed SERVICE_UNAVAILABLE outcome is written by
    register_transient (requests/{request_id}/attempts/{run_id}/outcomes/{key}) without a call.
    The chunks' results are read STORE_CALLS_IN_FLIGHT at a time. When a chunk's result is
    {"failed": reason}, outcome failed with that reason is registered.
    Otherwise the package's overview(document, chunks, ask) runs, ask as in run_chunk with
    directory "{item_id}/overview", at most summary_concurrency_per_document (a setting) asks at
    once, and no send starting later than input.budget_s after this call started. At the first
    ask answered plan.report_every_s or more after the workflow's last report (input.since_s
    before this call started) or after this call last told ports.progress (none when 0),
    ports.progress gets the number of asks this call has answered (#396). Its output is
    registered at the prefix with record.json: the package's record plus {"schema":
    "document-summary-record/v1", "steps": the chunks' and this call's summed, "responses":
    theirs and this call's}, named as provider_artifact_ref.

    A chain that ended with SERVICE_UNAVAILABLE makes the outcome transient, as above; one that
    ended otherwise registers outcome failed with its reason. Errors are run_chunk's.
    """
    started = ports.clock.monotonic()
    plan, enrich = input.plan, input.enrich
    prefix = item_prefix(enrich.document_uid, plan.key)
    transient = f"requests/{enrich.request_id}/attempts/{enrich.run_id}/outcomes/{plan.key}"
    method, document = await _document(ports.store, runtime, plan)
    unavailable = MethodOutput(outcome="failed", reason="SERVICE_UNAVAILABLE")
    if not input.complete:
        return await register_transient(ports.store, plan.item_id, method, transient, unavailable)
    gate = asyncio.Semaphore(STORE_CALLS_IN_FLIGHT)

    async def read(index: int) -> dict[str, Any]:
        async with gate:
            return json.loads(await ports.store.get(f"{prefix}/chunks/{index}.json"))

    chunks = await asyncio.gather(*(read(index) for index in range(plan.chunks)))
    if failed := next((c["failed"] for c in chunks if "failed" in c), None):
        output = MethodOutput(outcome="failed", reason=failed)
        return await register_enrichment(ports.store, plan.item_id, method, prefix, output)
    directory = f"{plan.item_id}/overview"
    sends = await _sends(ports, runtime, enrich, plan, started + input.budget_s, directory)
    steps: Steps = {}
    responses: list[str] = []
    for result in chunks:
        _add(steps, result["steps"])
        responses += result["responses"]
    earlier = await _earlier(ports.store, sends, directory)
    send = _ask(ports.store, sends, plan, method, directory, prefix, steps, responses, earlier)
    gate = asyncio.Semaphore(runtime.settings["summary_concurrency_per_document"])
    answered, told = 0, started - input.since_s

    async def ask(step: str, request: dict[str, Any], parse: Any) -> Any:
        nonlocal answered, told
        async with gate:
            value = await send(step, request, parse)
        answered += 1
        if plan.report_every_s and ports.clock.monotonic() - told >= plan.report_every_s:
            told = ports.clock.monotonic()
            await ports.progress(answered)
        return value

    try:
        output, record = await method.package.overview(document, chunks, ask)
    except Exception as exc:
        error = _leaf(exc)
        if not isinstance(error, NoAnswer):
            _raise(plan.item_id, error, exc)
        if error.reason == "SERVICE_UNAVAILABLE":
            return await register_transient(
                ports.store, plan.item_id, method, transient, unavailable
            )
        output = MethodOutput(outcome="failed", reason=error.reason)
        return await register_enrichment(ports.store, plan.item_id, method, prefix, output)
    record = {"schema": "document-summary-record/v1", **record, "steps": steps,
              "responses": responses}  # fmt: skip
    output = dataclasses.replace(
        output, files={"record.json": canonical_json(record)}, provider_artifact="record.json"
    )
    return await register_enrichment(ports.store, plan.item_id, method, prefix, output)


async def _document(
    store: ObjectStore, runtime: Runtime, plan: SummaryPlan
) -> tuple[Method, dict[str, Any]]:
    method = _method(runtime)
    assert plan.sections is not None  # run_sections planned this call
    data = await read_verified(
        store, plan.sections.ref, plan.sections.digest, lambda: _missing(plan)
    )
    return method, json.loads(data)


def _missing(plan: SummaryPlan) -> ProcessingFailure:
    return ProcessingFailure(
        "platform",
        "integrity",
        "SECTIONS_MISSING",
        "Summary sections are missing or differ from their declared digest",
        metadata={"item_id": plan.item_id},
    )


async def _sends(
    ports: Ports,
    runtime: Runtime,
    enrich: EnrichInput,
    plan: SummaryPlan,
    deadline: float,
    directory: str,
) -> Sends:
    cap = runtime.settings["request_cap"]
    planned = plan.chunk_requests + plan.overview_requests
    limit = cap["per_planned_request"] * planned + cap["extra"]
    attempt = f"requests/{enrich.request_id}/attempts/{enrich.run_id}"
    return await Sends.start(ports, runtime, "summary", attempt, limit, deadline, directory)


async def _earlier(store: ObjectStore, sends: Sends, directory: str) -> dict[str, list[str]]:
    """What an earlier attempt of this Activity was answered, by request: params_digest -> the
    result_digest of each of its receipts in directory that has an answer (result ok or
    invalid), in send order. Empty on a first attempt."""
    keys = sorted(
        sends.receipts(directory), key=lambda key: int(key.rsplit("/", 1)[1].removesuffix(".json"))
    )
    gate = asyncio.Semaphore(STORE_CALLS_IN_FLIGHT)

    async def read(key: str) -> dict[str, Any]:
        async with gate:
            return json.loads(await store.get(key))

    earlier: dict[str, list[str]] = {}
    for receipt in await asyncio.gather(*(read(key) for key in keys)):
        if receipt.get("result") in ("ok", "invalid") and receipt.get("result_digest"):
            earlier.setdefault(receipt["params_digest"], []).append(receipt["result_digest"])
    return earlier


def _ask(
    store: ObjectStore,
    sends: Sends,
    plan: SummaryPlan,
    method: Method,
    directory: str,
    prefix: str,
    steps: Steps,
    responses: list[str],
    earlier: dict[str, list[str]],
):
    """ask(step, request, parse): parse of the answers earlier stored for the same request, in
    order, the first that parses (a retried Activity sends nothing it was already answered);
    otherwise Sends.send. Either way each answer is counted in steps and named in responses."""

    def count(step: str, completion: Completion) -> None:
        responses.append(f"responses/{sha256(completion.body)}.json")
        usage = completion.usage
        counts = {
            "calls": 1,
            "prompt_tokens": usage.get("prompt_tokens") or 0,
            "completion_tokens": usage.get("completion_tokens") or 0,
        }
        _add(steps, {step: counts})

    async def ask(step: str, request: dict[str, Any], parse: Any) -> Any:
        for digest in earlier.pop(sha256(canonical_json(request)), []):
            try:
                completion = chat_completion(await store.get(f"{prefix}/responses/{digest}.json"))
            except ObjectNotFound:  # the worker stopped before storing it
                break
            count(step, completion)
            try:
                return parse(completion.content or "")
            except InvalidOutput:
                continue
        sent = await sends.send(plan.item_id, method.ref, directory, request, parse)
        for completion in sent.completions:
            await store.put_if_absent(f"{prefix}/responses/{sha256(completion.body)}.json",
                                      completion.body)  # fmt: skip
            count(step, completion)
        if sent.value is None:
            raise NoAnswer(sent.reason or "SERVICE_UNAVAILABLE")
        return sent.value

    return ask


def _add(steps: Steps, more: Steps) -> None:
    for step, counts in more.items():
        entry = steps.setdefault(step, {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0})
        for name, value in counts.items():
            entry[name] += value


def _leaf(error: BaseException) -> BaseException:
    """The first exception inside nested task-group exception groups."""
    while isinstance(error, BaseExceptionGroup):
        error = error.exceptions[0]
    return error


def _raise(item_id: str, error: BaseException, original: Exception) -> NoReturn:
    if isinstance(error, ProcessingFailure | NoAnswer):
        raise error from None
    raise method_failure(item_id, error if isinstance(error, Exception) else original) from original
