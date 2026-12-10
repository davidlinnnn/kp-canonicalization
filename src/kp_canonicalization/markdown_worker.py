"""The markdown family's Activities and workers (#350; Markdown profile design §6, §6.1).

orchestration runs the workflow, prepare, parse, inventory, finalize and the reports, at most
ORCHESTRATION_SLOTS Activities at once, so that parses beyond the cap wait in Temporal as
backlog; inference runs Picture OCR one document at a time and loads only the OCR weights; vlm
and summary are the shared Activities. No worker imports docling, torch or pypdfium."""

import asyncio
from collections.abc import Callable
from typing import Any

from temporalio import activity

from kp_canonicalization import metrics, weights
from kp_canonicalization.activities import (
    SUMMARY_SLOTS,
    VLM_SLOTS,
    Activities,
    Reporting,
    Summary,
    Vlm,
    count_enriched,
    current_tier,
)
from kp_canonicalization.markdown_workflow import MarkdownWorkflow
from kp_canonicalization.stages import (
    EnrichInput,
    Finalized,
    InventoryRef,
    OutcomeRef,
    Ports,
    PrepareInput,
    Registered,
    Runtime,
    enrich_local,
    markdown,
    markdown_finalize,
)
from kp_canonicalization.workflow import SEARCH_ATTRIBUTES, SummaryChunksWorkflow

# Design §6.1: a 5 MB main takes about 0.35 GiB above idle in parse or finalize; four need about
# 1.6 GiB, the pod has 7 GiB (#402)
ORCHESTRATION_SLOTS = 4


class Orchestration(Reporting):
    @activity.defn(name="prepare")
    async def prepare(self, input: PrepareInput) -> markdown.MarkdownPlan:
        start = input.start if isinstance(input.start, dict) else {}
        correlation = {field: start.get(field) for field in SEARCH_ATTRIBUTES}
        activity.logger.info("preparing", extra={"correlation": correlation})
        return await self._run(markdown.run_prepare, input)

    @activity.defn(name="parse")
    async def parse(self, input: markdown.ParseInput) -> Registered:
        return await self._run(markdown.run_parse, input)

    @activity.defn(name="inventory")
    async def inventory(self, input: markdown.MarkdownInventoryInput) -> InventoryRef:
        return await self._run(markdown.run_inventory, input)

    @activity.defn(name="finalize")
    async def finalize(self, input: markdown_finalize.MarkdownFinalizeInput) -> Finalized:
        done = await self._run(markdown_finalize.run, input)
        metrics.document_outcomes.labels("complete", current_tier(), "").inc()
        return done

    def all(self) -> list[Callable[..., Any]]:
        return [self.prepare, self.parse, self.inventory, self.finalize,
                self.register_failure, self.report]  # fmt: skip


class Inference(Activities):
    @activity.defn(name="enrich_local")
    async def enrich_local(self, input: EnrichInput) -> list[OutcomeRef]:
        return count_enriched(await self._run(enrich_local.run, input))


async def worker_options(queue: str, ports: Ports, runtime: Runtime) -> dict[str, Any]:
    """The markdown family's Worker arguments for one queue (families.make_worker). The
    inference worker refuses to start when its profile's model weights differ from the
    manifest."""
    if queue == "vlm":
        return {"activities": Vlm(ports, runtime).all(), "max_concurrent_activities": VLM_SLOTS}
    if queue == "summary":
        return {
            "activities": Summary(ports, runtime).all(),
            "max_concurrent_activities": SUMMARY_SLOTS,
        }
    if queue == "inference":
        components = [c for method in runtime.profile.methods.values() for c in method.components]
        await asyncio.to_thread(weights.verify, components, weights.root())
        # One slot, as paper-pdf's: waiting OCR stays in Temporal as backlog.
        activities = [Inference(ports, runtime).enrich_local]
        return {"activities": activities, "max_concurrent_activities": 1}
    return {
        "workflows": [MarkdownWorkflow, SummaryChunksWorkflow],
        "activities": Orchestration(ports, runtime).all(),
        "max_concurrent_activities": ORCHESTRATION_SLOTS,
        # Eager Activities skip matching: they would carry no priority and no queue age.
        "disable_eager_activity_execution": True,
    }
