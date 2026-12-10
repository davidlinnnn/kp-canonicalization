"""finalize of the Markdown workflow (#349; content spec §1, Markdown profile design §6): the
Processing Result and the Canonical content of a Markdown request. The failure report is
stages.finalize.run_failure's, shared with paper-pdf.

The Markdown counterpart of stages.finalize: no page groups, no assembly and no Quality Check
(design B3), and the mapper is markdown-mapping. The join of inventory items with their outcome
records and the write-once order are copied from it: a change to either belongs in both. This
file decides the Canonical content with the mapper, so a Markdown profile names it in
`feeds_mapper` (content spec §8), together with status_rules/ and methods/canonical_mapping/,
whose incomplete() it calls.
"""

import importlib
import json
import platform
from dataclasses import dataclass
from functools import partial
from typing import Any

from kp_canonicalization import metrics
from kp_canonicalization.identity import canonical_json
from kp_canonicalization.methods import canonical_mapping, markdown_mapping
from kp_canonicalization.stages import (
    Finalized,
    InventoryRef,
    OutcomeRef,
    Ports,
    ProcessingFailure,
    Runtime,
    outcome_record_missing,
    read_verified,
    sha256,
)
from kp_canonicalization.stages.finalize import CONTENT_INLINE_MAX
from kp_canonicalization.stages.markdown import MEDIA_TYPE, SourceFile, read_source


@dataclass(frozen=True)
class MarkdownFinalizeInput:
    start: dict[str, Any]  # the start input prepare accepted
    inventory: InventoryRef  # run_inventory's result; names the parse record
    outcomes: list[OutcomeRef]  # from every enrichment Activity, in any order


async def run(input: MarkdownFinalizeInput, ports: Ports, runtime: Runtime) -> Finalized:
    """Apply the completeness rule and the status rule, map and validate with the profile's
    markdown-mapping, write the content object once (a retry keeps it, and the candidate is the
    stored object's sha256 and size), then requests/{request_id}/result.json once:

    schema       "markdown-processing-result/v1"
    request      request_id, document_uid, source_revision_id, adopted_version,
                 adoption_sequence, files[{role, custody_ref, sha256, size, media_type}]
    profile      id, status_rule, methods[{id, version, components[], module_digest}] in
                 profile order, runtime_identity{python, build_id} (no docling_slim, spec §8)
    outcome      "complete"
    native       parse_ref (the parse record, which holds the parsed document), images (its
                 registered attachment images, as the parse record lists them)
    inventory    ref, counts{<method_id>: {unverified, disputed, no_text}} for each method
                 with inventory items; an enrichment whose outcome is no_text counts there only
    enrichments  one per inventory item, in inventory order, as stages.finalize writes them,
                 except target_refs: the item's target_refs (every use of the image), or
                 [target_ref] for the Document Summary

    It has no limitations: the document's are the parse record's, which the mapper puts in the
    content.

    An outcome record with "fields" yields one enrichment per field, item_id
    "<item_id>/<field>". Every enrichment is counted by metrics.item_outcomes (method
    "<id>@<version>", status, status_reason or ""), a failed request's too.

    Failures, each a ProcessingFailure raised before anything is written unless noted:
    STATUS_RULE_UNKNOWN (platform, configuration); OUTCOME_RECORD_MISSING (platform,
    integrity, retryable, metadata item_id) for an item without an OutcomeRef or whose record
    is missing or differs from its digest; ENRICHMENT_INCOMPLETE (#57 B7: canonical-mapping's
    incomplete()) when an enrichment is failed, retryable exactly when every reason is
    SERVICE_UNAVAILABLE; SOURCE_NOT_FOUND or SOURCE_DIGEST_MISMATCH (platform, integrity) when
    the main file in custody is gone or changed; markdown-mapping's ARTIFACT_MISMATCH and
    CANONICAL_INVALID. Writing result.json can fail only after the content object is written.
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
    enrichments = []
    counts: dict[str, dict[str, int]] = {}
    for item in inventory["items"]:
        missing = partial(outcome_record_missing, item["item_id"])
        outcome = outcomes.get(item["item_id"])
        if outcome is None:
            raise missing()
        record = json.loads(await read_verified(ports.store, outcome.ref, outcome.digest, missing))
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
                    "target_refs": item.get("target_refs", [item["target_ref"]]),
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
            method_counts[bucket] = method_counts.get(bucket, 0) + 1  # failed never reaches it
    for e in enrichments:
        method = f"{e['method_ref']['id']}@{e['method_ref']['version']}"
        metrics.item_outcomes.labels(method, e["status"], e["status_reason"] or "").inc()
    failed = [(e["item_id"], e["status_reason"]) for e in enrichments if e["status"] == "failed"]
    if failure := canonical_mapping.incomplete(failed, []):
        raise failure
    start = input.start
    request = {
        key: start[key]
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
        for file in start["files"]
    ]
    parse = json.loads(await ports.store.get(inventory["parse_ref"]))
    result = {
        "schema": "markdown-processing-result/v1",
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
            "runtime_identity": {"python": platform.python_version(), "build_id": runtime.build_id},
        },
        "outcome": "complete",
        "native": {"parse_ref": inventory["parse_ref"], "images": parse["images"]},
        "inventory": {"ref": input.inventory.ref, "counts": counts},
        "enrichments": enrichments,
    }
    mapping = profile.methods[markdown_mapping.ID].package
    content = await mapping.build(result, parse, ports.store)
    (file,) = [f for f in start["files"] if f["role"] == "main"]
    # parse.json's main ref is the key prepare took from this file's custody_ref.
    main = SourceFile(file["path"], parse["main"]["ref"], file["sha256"], file["size"], MEDIA_TYPE)
    await mapping.validate(content, await read_source(ports.store, main), ports.store)
    key = canonical_mapping.content_key(request["document_uid"], request["request_id"])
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
