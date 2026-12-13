"""The paper-pdf family's Activities and its workers (#131). The wrapper base, which adds only
heartbeats, cancellation and the runtime, and the vlm and summary Activities are shared by every
family (kp_canonicalization.activities).

One worker serves one task queue of its Processing Profile version, so each queue scales as its
own Kubernetes Deployment: orchestration
runs the workflow and the light Activities, inference runs docling one call at a time and is
the only one that loads it, vlm sends the VLM requests, summary the Document Summary's and d3
the Quality Check's."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from temporalio import activity

from kp_canonicalization import memory, metrics, weights
from kp_canonicalization.activities import SUMMARY_SLOTS, VLM_SLOTS, Reporting, Summary, Vlm
from kp_canonicalization.activities import Activities as _Activities
from kp_canonicalization.activities import count_enriched as _count_enriched
from kp_canonicalization.activities import current_tier as _tier

# Their home moved to families (#344); tests and callers still import them from here.
from kp_canonicalization.families import WriteOnceUnsupported as WriteOnceUnsupported
from kp_canonicalization.families import check_write_once as check_write_once
from kp_canonicalization.families import make_worker as make_worker
from kp_canonicalization.stages import (
    AssembleInput,
    CheckInput,
    EnrichInput,
    Finalized,
    FinalizeInput,
    GroupInput,
    GroupRef,
    InventoryInput,
    InventoryRef,
    OutcomeRef,
    Plan,
    Ports,
    PrepareInput,
    Registered,
    Runtime,
    check,
    finalize,
    inventory,
    prepare,
)
from kp_canonicalization.workflow import SEARCH_ATTRIBUTES, PaperPdfWorkflow, SummaryChunksWorkflow

D3_SLOTS = 5  # documents in the Quality Check at once per worker, as VLM_SLOTS


class Orchestration(Reporting):
    @activity.defn(name="prepare")
    async def prepare(self, input: PrepareInput) -> Plan:
        start = input.start if isinstance(input.start, dict) else {}
        correlation = {field: start.get(field) for field in SEARCH_ATTRIBUTES}
        activity.logger.info("preparing", extra={"correlation": correlation})
        return await self._run(prepare.run, input)

    @activity.defn(name="inventory")
    async def inventory(self, input: InventoryInput) -> InventoryRef:
        return await self._run(inventory.run, input)

    @activity.defn(name="finalize")
    async def finalize(self, input: FinalizeInput) -> Finalized:
        done = await self._run(finalize.run, input)
        metrics.document_outcomes.labels("complete", _tier(), "").inc()
        return done

    def all(self) -> list[Callable[..., Any]]:
        return [self.prepare, self.inventory, self.finalize, self.register_failure, self.report]


class Inference(_Activities):
    def __init__(self, ports: Ports, runtime: Runtime) -> None:
        super().__init__(ports, runtime)
        # Load docling and RapidOCR here, so that the orchestration worker stays light.
        from kp_canonicalization.stages import enrich_local, parse

        self.parse = parse
        self.enrich_local_stage = enrich_local

    async def _run[T](self, body: Callable[..., Awaitable[T]], input: Any) -> T:
        try:
            return await super()._run(body, input)
        finally:
            memory.release()  # #580: glibc keeps what docling frees; the worker grew to its limit

    @activity.defn(name="parse_group")
    async def parse_group(self, input: GroupInput) -> GroupRef:
        group = await self._run(self.parse.run_group, input)
        if not group.reused:
            first, last = group.pages
            metrics.stage_work.labels("parse_group", _tier()).inc(last - first + 1)
        return group

    @activity.defn(name="assemble")
    async def assemble(self, input: AssembleInput) -> Registered:
        return await self._run(self.parse.run_assemble, input)

    @activity.defn(name="enrich_local")
    async def enrich_local(self, input: EnrichInput) -> list[OutcomeRef]:
        return _count_enriched(await self._run(self.enrich_local_stage.run, input))

    def all(self) -> list[Callable[..., Any]]:
        return [self.parse_group, self.assemble, self.enrich_local]


class D3(_Activities):
    @activity.defn(name="check")
    async def check(self, input: CheckInput) -> list[OutcomeRef]:
        return _count_enriched(await self._run(check.run, input))

    def all(self) -> list[Callable[..., Any]]:
        return [self.check]


async def worker_options(queue: str, ports: Ports, runtime: Runtime) -> dict[str, Any]:
    """The paper-pdf family's Worker arguments for one queue (families.make_worker). The
    inference worker refuses to start when its profile's model weights differ from the
    manifest."""
    if queue == "vlm":
        return {"activities": Vlm(ports, runtime).all(), "max_concurrent_activities": VLM_SLOTS}
    if queue == "summary":
        return {
            "activities": Summary(ports, runtime).all(),
            "max_concurrent_activities": SUMMARY_SLOTS,
        }
    if queue == "d3":
        return {"activities": D3(ports, runtime).all(), "max_concurrent_activities": D3_SLOTS}
    if queue == "inference":
        components = [c for method in runtime.profile.methods.values() for c in method.components]
        await asyncio.to_thread(weights.verify, components, weights.root())
        # One slot: the worker polls only when its parser is free, so waiting work stays in
        # Temporal, visible as backlog, open to other workers and ordered by priority.
        return {"activities": Inference(ports, runtime).all(), "max_concurrent_activities": 1}
    return {
        "workflows": [PaperPdfWorkflow, SummaryChunksWorkflow],
        "activities": Orchestration(ports, runtime).all(),
        # Eager Activities skip matching: they would carry no priority and no queue age.
        "disable_eager_activity_execution": True,
    }
