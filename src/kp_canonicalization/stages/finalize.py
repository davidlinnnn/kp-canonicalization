"""finalize: register the Processing Result, or the failure report (#129, Processing Result
and failure report)."""

import importlib
import importlib.metadata
import json
import platform
from functools import partial

from kp_canonicalization import metrics
from kp_canonicalization.identity import canonical_json
from kp_canonicalization.stages import (
    FailureInput,
    Finalized,
    FinalizeInput,
    Ports,
    ProcessingFailure,
    Runtime,
    outcome_record_missing,
    read_verified,
    sha256,
)

CONTENT_INLINE_MAX = 16384  # bytes of compact JSON; larger content stays in the outcome record


async def run(input: FinalizeInput, ports: Ports, runtime: Runtime) -> Finalized:
    """Map, validate and write the Canonical content, then the Processing Result, and return
    Finalized(the result's key, the candidate). The order is the spec's §1
    (docs/design/knowledge-platform-canonical-content-spec.md): the completeness rule, then the
    profile's canonical-mapping build and validate (whose failures raise its ProcessingFailure),
    then the content object at its key, written once (a retry keeps it, and the candidate is the
    stored object's sha256 and size), then requests/{request_id}/result.json, written once:

    schema       "pdf-processing-result/v1"
    request      request_id, document_uid, source_revision_id, adopted_version,
                 adoption_sequence, files[{role, custody_ref, sha256, size, media_type}]
    profile      id, status_rule, methods[{id, version, components[], module_digest}] in
                 profile order, runtime_identity{python, docling_slim, build_id}
    outcome      "complete"
    native       assembly_ref, page_groups[{pages, ref}], page_images[{page, ref, sha256}]
                 in page order (read from the group objects), picture_images[{picture_id,
                 page, bbox, ref, sha256}] (read from the assembly object)
    inventory    ref, counts{<method_id>: {unverified, disputed, no_text}} for each method
                 with inventory items; buckets are disjoint, an item whose outcome is no_text
                 counts under no_text only
    enrichments  one per inventory item, in inventory order (see below)
    limitations  the document's (spec §3.5): when the plan lists any,
                 {code: "NO_TEXT_LAYER_PAGES", scope: "document",
                 detail: "no text layer on pages 3, 5"}; else []

    Each enrichment joins an inventory item with its outcome record and applies the status
    rule kp_canonicalization.status_rules.<profile status_rule>:

        item_id, result_ref (the outcome record), method_ref, scope, origin (from the record),
        target_refs [target_ref], input_refs [the item's input refs], content (the record's
        content when its compact JSON is at most CONTENT_INLINE_MAX bytes, else null: read
        result_ref; the mapping gets it whole), evidence_refs, status, status_reason (from the
        rule), signals, provider_artifact_ref, reused (from the OutcomeRef)

    An outcome record with "fields" yields one enrichment per field instead, in the record's
    key order: item_id "<item_id>/<field>", content, signals, status and status_reason from
    the field's entry (the rule applied to it), the rest from the record; counts count
    enrichments.

    When the profile lists a Quality Check (Method.checks, ADR-0011), each item of a method it
    judges whose outcome is success takes, before the status rule, the check's outcome record
    (the OutcomeRef "<check id>:<item_id>"): a successful check's contradictions go after the
    item's own and its signals are added to the item's; a failed one adds signals {<the
    package's SIGNAL>: {"state": "not_run", "reason": the check's}}, a missing result. Check
    items are not enrichments.

    Every enrichment is counted by metrics.item_outcomes (method "<id>@<version>", status,
    status_reason or ""), and each judgement under the check's method ref: status not_run,
    disputed (reason: its contradiction) or unverified; failed requests' too.

    Every item must have a result (#57 B7, B9: canonical-mapping's incomplete()). Before anything
    is written, an enrichment with
    status failed raises ProcessingFailure(platform, ENRICHMENT_INCOMPLETE), or else a check
    that did not run raises ProcessingFailure(platform, QUALITY_CHECK_INCOMPLETE), with
    metadata {"failed": enrichments failed, "not_run": checks not run, "item_id": the first
    of them}. It is retryable, category platform, when every missing result has reason
    SERVICE_UNAVAILABLE (never registered, so a rerun asks again); otherwise not retryable,
    category method (registered and reused, so a rerun of the version gives it again).

    An inventory item without an OutcomeRef, or whose outcome record is missing or differs
    from the OutcomeRef's digest, raises ProcessingFailure(platform, integrity,
    OUTCOME_RECORD_MISSING, metadata {"item_id"}); so does a judged item's check, under the
    check's item_id. A status rule that does not exist raises ProcessingFailure(platform,
    configuration, STATUS_RULE_UNKNOWN).
    """
    profile = runtime.profile
    rule_name = f"kp_canonicalization.status_rules.{profile.status_rule}"
    try:
        rule = importlib.import_module(rule_name)
    except ModuleNotFoundError as exc:
        if exc.name != rule_name:
            raise
        raise ProcessingFailure(
            "platform", "configuration", "STATUS_RULE_UNKNOWN", "Unknown Enrichment Status rule"
        ) from exc
    inventory = json.loads(await ports.store.get(input.inventory.ref))
    outcomes = {outcome.item_id: outcome for outcome in input.outcomes}
    quality = profile.quality_check
    unjudged: list[tuple[str, str]] = []  # (check item_id, reason) of each check without a verdict
    enrichments = []
    judgements: list[tuple[str, ...]] = []  # metrics.item_outcomes labels, one each
    counts: dict[str, dict[str, int]] = {}
    for item in inventory["items"]:
        missing = partial(outcome_record_missing, item["item_id"])
        outcome = outcomes.get(item["item_id"])
        if outcome is None:
            raise missing()
        record = json.loads(await read_verified(ports.store, outcome.ref, outcome.digest, missing))
        if (
            quality
            and record["outcome"] == "success"
            and profile.methods[item["method"]].ref in quality.checks
        ):
            absent = partial(outcome_record_missing, f"{quality.id}:{item['item_id']}")
            judgement = outcomes.get(f"{quality.id}:{item['item_id']}")
            if judgement is None:
                raise absent()
            check = json.loads(
                await read_verified(ports.store, judgement.ref, judgement.digest, absent)
            )
            codes = check["contradictions"]
            if check["outcome"] == "success":
                record["contradictions"] += codes
                record["signals"] |= check["signals"]
                verdict = ("disputed", codes[0]) if codes else ("unverified", "")
            else:
                not_run = {"state": "not_run", "reason": check["reason"]}
                record["signals"][quality.package.SIGNAL] = not_run
                unjudged.append((judgement.item_id, check["reason"]))
                verdict = ("not_run", check["reason"])
            judgements.append((quality.ref, *verdict))
        method_counts = counts.setdefault(
            item["method"], {"unverified": 0, "disputed": 0, "no_text": 0}
        )
        entries = record["fields"].items() if "fields" in record else [(None, record)]
        for name, field in entries:
            status, reason = rule.assign(field)
            enrichments.append(
                {
                    "item_id": f"{item['item_id']}/{name}" if name is not None else item["item_id"],
                    "result_ref": outcome.ref,
                    "method_ref": record["method_ref"],
                    "scope": record["scope"],
                    "origin": record["origin"],
                    "target_refs": [item["target_ref"]],
                    "input_refs": [source["ref"] for source in item["input_refs"]],
                    "content": field["content"],
                    "evidence_refs": record["evidence_refs"],
                    "status": status,
                    "status_reason": reason,
                    "signals": field["signals"],
                    "provider_artifact_ref": record["provider_artifact_ref"],
                    "reused": outcome.reused,
                }
            )
            bucket = "no_text" if field["outcome"] == "no_text" else status
            method_counts[bucket] = (
                method_counts.get(bucket, 0) + 1
            )  # failed never reaches the result
    # Counted before the rule, so that the items of a failed request count too (#276).
    for e in enrichments:
        method = f"{e['method_ref']['id']}@{e['method_ref']['version']}"
        metrics.item_outcomes.labels(method, e["status"], e["status_reason"] or "").inc()
    for labels in judgements:
        metrics.item_outcomes.labels(*labels).inc()
    mapping = profile.methods["canonical-mapping"].package
    if failure := mapping.incomplete(
        [(e["item_id"], e["status_reason"]) for e in enrichments if e["status"] == "failed"],
        unjudged,
    ):
        raise failure
    request = {
        key: input.start[key]
        for key in (
            "request_id",
            "document_uid",
            "source_revision_id",
            "adopted_version",
            "adoption_sequence",
        )
    }
    request["files"] = [
        {key: file[key] for key in ("role", "custody_ref", "sha256", "size", "media_type")}
        for file in input.start["files"]
    ]
    page_images = []
    for group in input.groups:
        page_images.extend(json.loads(await ports.store.get(group.ref))["page_images"])
    assembly = json.loads(await ports.store.get(input.assembly.ref))
    limitations = []
    if input.plan.no_text_layer_pages:
        limitations.append(
            {
                "code": "NO_TEXT_LAYER_PAGES",
                "scope": "document",
                "detail": "no text layer on pages "
                + ", ".join(map(str, input.plan.no_text_layer_pages)),
            }
        )
    result = {
        "schema": "pdf-processing-result/v1",
        "request": request,
        "profile": {
            "id": profile.id,
            "status_rule": profile.status_rule,
            "methods": [
                {
                    "id": method.id,
                    "version": method.version,
                    "components": list(method.components),
                    "module_digest": method.module_digest,
                }
                for method in profile.methods.values()
            ],
            "runtime_identity": {
                "python": platform.python_version(),
                "docling_slim": importlib.metadata.version("docling-slim"),
                "build_id": runtime.build_id,
            },
        },
        "outcome": "complete",
        "native": {
            "assembly_ref": input.assembly.ref,
            "page_groups": [{"pages": group.pages, "ref": group.ref} for group in input.groups],
            "page_images": page_images,
            "picture_images": assembly["picture_images"],
        },
        "inventory": {"ref": input.inventory.ref, "counts": counts},
        "enrichments": enrichments,
        "limitations": limitations,
    }
    document = assembly["document"]
    content = await mapping.build(result, document, ports.store)
    await mapping.validate(content, result, document, ports.store)
    key = mapping.content_key(request["document_uid"], request["request_id"])
    body = canonical_json(content)
    # Write-once: a retry keeps the stored object, and the candidate is that object's (#57).
    if not await ports.store.put_if_absent(key, body):
        body = await ports.store.get(key)
    # The inline copy of a large content is cut; the outcome record keeps it whole.
    result["enrichments"] = [
        {**e, "content": None} if len(canonical_json(e["content"])) > CONTENT_INLINE_MAX else e
        for e in enrichments
    ]
    ref = f"requests/{request['request_id']}/result.json"
    # Write-once: a retried finalize keeps the result already registered.
    await ports.store.put_if_absent(ref, canonical_json(result))
    return Finalized(ref, {"ref": key, "sha256": sha256(body), "size": len(body)})


async def run_failure(input: FailureInput, ports: Ports, runtime: Runtime) -> str:
    """Write requests/{request_id}/failure.json once (a retry keeps the first) and return its key:

    schema         "pdf-processing-failure/v1"
    request        request_id, document_uid, source_revision_id (null when absent)
    cause, stage, error
    inventory_ref  only when not None
    """
    start = input.start if isinstance(input.start, dict) else {}
    report = {
        "schema": "pdf-processing-failure/v1",
        "request": {
            "request_id": input.request_id,
            "document_uid": start.get("document_uid"),
            "source_revision_id": start.get("source_revision_id"),
        },
        "cause": input.cause,
        "stage": input.stage,
        "error": input.error,
    }
    if input.inventory_ref is not None:
        report["inventory_ref"] = input.inventory_ref
    ref = f"requests/{input.request_id}/failure.json"
    await ports.store.put_if_absent(ref, canonical_json(report))
    return ref
