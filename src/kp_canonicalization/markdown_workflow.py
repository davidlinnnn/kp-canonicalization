"""The markdown workflow (#350; Markdown profile design §6): prepare -> parse -> inventory ->
{Picture OCR, Picture Interpretation, Document Summary} -> finalize, reporting the four admission
stages as the paper-pdf workflow does, whose reporting it inherits. parse has no progress unit.
Activities are addressed by name, so that this module, which the workflow sandbox re-imports,
stays free of the stages' libraries."""

import asyncio
from typing import Any

from temporalio import workflow
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from kp_canonicalization.ports.status_reporter import Progress, Stage
    from kp_canonicalization.stages import (
        EnrichInput,
        FailureInput,
        Finalized,
        InventoryRef,
        OutcomeRef,
        PrepareInput,
        Registered,
        error_block,
    )
    from kp_canonicalization.stages.markdown import (
        MarkdownInventoryInput,
        MarkdownPlan,
        ParseInput,
    )
    from kp_canonicalization.stages.markdown_finalize import MarkdownFinalizeInput
    from kp_canonicalization.summarize import summarize
    from kp_canonicalization.workflow import (
        _BOOTSTRAP,
        PaperPdfWorkflow,
        _failure_details,
        _rfc3339,
        activity_options,
    )

WORKFLOW = "markdown"  # the family: the workflow type admission starts for markdown@<N>


@workflow.defn(name=WORKFLOW)
class MarkdownWorkflow(PaperPdfWorkflow):
    @workflow.run
    async def run(self, start: Any) -> dict[str, Any]:
        """Returns what the paper-pdf workflow returns: {"outcome": "complete" | "failed",
        "manifest_ref"}, with "candidate" when complete and "error" when failed."""
        info = workflow.info()
        self._start = start
        stage: Stage = "prepare"
        inventory: InventoryRef | None = None
        orchestration = _BOOTSTRAP
        try:
            self._report("prepare", "running")
            prepare_input = PrepareInput(start, info.run_id)
            plan = await self._call("prepare", prepare_input, MarkdownPlan, orchestration)
            self._report("prepare", "succeeded")
            # The queues of the version this workflow started on, whatever its input says.
            deployment = info.task_queue.rpartition(".")[0]
            options = activity_options(plan.runtime, deployment)
            orchestration = options["orchestration"]

            stage = "parse"
            uid = start["document_uid"]
            self._report("parse", "running")
            parsed = await self._call("parse", ParseInput(uid, plan), Registered, orchestration)
            self._report("parse", "succeeded")

            stage = "enrich"
            inventory_input = MarkdownInventoryInput(uid, parsed)
            inventory = await self._call("inventory", inventory_input, InventoryRef, orchestration)
            self._report("enrich", "running")  # items done are counted only as enrich ends (#636)
            # #108 screening goes here, before any enrichment.
            enrich_input = EnrichInput(uid, inventory, info.workflow_id, info.run_id)
            external = activity_options(plan.runtime, deployment, inventory.items)
            local, vlm, summary = await asyncio.gather(
                self._call("enrich_local", enrich_input, list[OutcomeRef], options["inference"]),
                self._call("enrich_vlm", enrich_input, list[OutcomeRef], external["vlm"]),
                summarize(enrich_input, plan.runtime, external["summary"], self._progress),
            )
            outcomes = local + vlm + summary
            self._report("enrich", "succeeded", Progress(len(outcomes), inventory.items, "items"))

            stage = "finalize"
            self._report("finalize", "running")
            finalize_input = MarkdownFinalizeInput(start, inventory, outcomes)
            done = await self._call("finalize", finalize_input, Finalized, orchestration)
            self._report("finalize", "succeeded", manifest_ref=done.ref, candidate=done.candidate)
            outcome = {"outcome": "complete", "manifest_ref": done.ref, "candidate": done.candidate}
        except ActivityError as err:  # as paper-pdf's
            self._progress.stop()
            details = _failure_details(err)
            error = error_block(
                details,
                occurred_at=_rfc3339(workflow.now()),
                support_ref=f"temporal:{info.workflow_id}/{info.run_id}",
            )
            failure = FailureInput(
                info.workflow_id, start, stage, details["cause"], error,
                inventory.ref if inventory else None,
            )  # fmt: skip
            ref = await self._call("register_failure", failure, str, orchestration)
            self._report(stage, "failed", manifest_ref=ref, error=error)
            outcome = {"outcome": "failed", "manifest_ref": ref, "error": error}
        if self._sending:
            await self._sending
        return outcome
