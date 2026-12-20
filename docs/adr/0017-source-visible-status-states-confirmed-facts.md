# What a Source sees: one request through the projections, and a Document status that states only confirmed facts

A Source reads two things about its work: the request it sent and the Document
it sent it for. Both now state only what the platform has confirmed, in words
that mean the same on each.

- **A `process` request covers the projections.** It runs `queued`, then
  `processing` with a `phase` (`canonical`, then `projections`), and ends
  `succeeded`, `failed` or `cancelled`. It is `succeeded` when canonical
  processing has produced a Canonical Revision and every required projection
  has a final answer for it: the projection serves that Source Revision or a
  later one, or it has reported that it skips the Document. It is `failed` only
  when canonical processing fails (dated note below: and, from 2026-12-08, when
  the platform stops offering a required projection the Document). Each
  projection's result is a row on the
  request, with the stage and progress the projection last reported, for
  display. Before this decision the request ended when canonical processing
  ended, and a Source saw `succeeded` while no agent could find the Document.
- **A `delete` request runs `processing`, then `succeeded`.** `succeeded` and
  the Document's `deleted` are one judgment: the platform judged that no
  projection holds the Document any more. Until then the Document is
  `deleting`. Before, the Document showed `deleted` from the moment the
  deletion was recorded, while agents could still find it (ADR-0014 removed the
  serving-time block and left that word in place). (Dated note, 2026-12-08,
  #475: "holds" reads as "can still find"; a projection may keep the data
  marked for a limited time after `deleted`, specification §7.4 The owner's
  obligations, ADR-0018 C0's dated note.)
- **Readiness follows the order of the work.** `not_ready` (no Canonical
  Revision yet), `canonical_ready` (Canonical content exists, no required
  projection serves the Document), `partially_ready` (some serve it),
  `ready_stale`, `ready`, then `deleting` and `deleted`. Canonical content is
  itself something the platform serves (admission specification §5.9, ruling of
  2026-12-03), so its state has its own row beside the projections' rows.
- **Errors come from requests only.** The Document's `attention[]` list is
  removed. A request carries its own error and one per projection row; the
  Document's status repeats the error of its newest request and of its delete
  request, and nothing else. A list entry is flagged for the Source when the
  newest request, or one of its projection rows, carries an error the Source
  caused.
- **Two routes for a Document.** `GET /v1/documents/{document_id}` is the
  record the Source submitted (identifiers, Resource, title, URL, metadata) with
  the one-word readiness. `GET /v1/documents/{document_id}/status` is the
  status. One route returned both, and its path read as a fetch of the content.

Decided by the user on 2026-12-03, in a review of the handoff and status
design. The user's reasons: to a Source the platform is one processing scope,
so a request that ends before the projections misleads; `deleted` must mean
that the content cannot be found; a projection that finishes first should show
as serving without waiting for the others; and a status reader should not have
to learn a second list to find out why something failed.

Dated note, 2026-12-08 ([#479](https://github.com/davidlinnnn/data-ingestion/issues/479),
user ruling): `failed` has a second cause. A required projection that keeps
reporting `failed` for a target is stopped by the platform at its
`max_failed_reports`-th report (ADR-0018 B6, dated note); that row is `failed`
and final, and a request settled with it is `failed`, not `succeeded`. The
reason is this record's own definition: "It is `succeeded` when canonical
processing has produced a Canonical Revision and every required projection has
a final answer for it: the projection serves that Source Revision or a later
one, or it has reported that it skips the Document." A stopped `failed` is
neither answer, and showing it `succeeded` would bring back what this record
removed: a Source seeing `succeeded` while no agent can find the Document. Not
taken: `succeeded`; a new final state `partially_succeeded`. The stopped row
keeps the owner's `domain`, `reason` and `cause`, with `retryable` `false` and
a fixed message unless the cause is `source`. Not part of the ruling, decided
in the specification (§5.5, §12): the request's own error,
`PROJECTION_RETRIES_EXHAUSTED`.

Dated note, 2026-12-09 ([#507](https://github.com/davidlinnnn/data-ingestion/issues/507),
user ruling): the count is of offers of the write that end without success, a `failed`
report or silence, not of `failed` reports alone; a row stopped by silence shows
the platform's `PROGRESS_STALLED`, cause `platform`, instead of an owner's error.

## What this reverses

- **Admission design record Q8.2** (`attention[]` says who must act). Its
  conditions stay as the platform's own judgments and alerts; what a Source
  sees of them is an error on a request.
- **#55 B1, the readiness part** (a newly added projection does not count until
  its owner reports the Source's backfill complete). It counts at once, so the
  Source's Documents become `partially_ready` together. There is no backfill
  report (ADR-0018 E4).
- **ADR-0014**, the consequence "the status shows `deleted`" at `applied`.
  ADR-0014's decision itself stands: content stops being served through
  projection cleanup, with no serving-time block.
- **The `applied` response of `DELETE`** (#98, 2026-11-24) and the state names
  `applied` and `enforced` as a Source sees them: admission design record Q9.4
  and Q10.5, which made readiness `deleted` once the deletion is applied.
- **Q8.1 and P07** (a request's `succeeded` means that processing completed).
  A Source now sees `succeeded` only after the projections have answered, and
  `failed` when processing completed without a Canonical Revision.
- **Q9.8 and Q10.4** (a deleted Document is `404`, and its content purged, 30
  days after the deletion is applied). The purge still counts from there; the
  `404` counts from the judgment.
- **Q8.5 and R10**, the shape of the status responses.

Q10.3 (a deletion cancels no running request) stands: `cancelled` is what a
Source is shown, and the workflow runs on. D1 of the canonical consumption
record also stands: a projection turned off for a Source removes what it wrote.
`not_ready` keeps its name and narrows: it meant that some required projection
serves nothing, and now means that there is no Canonical content yet.

Readiness still gates nothing (Q8.2c): a projection that has written a
Document serves it, whatever the Document's readiness says.

## Consequences

- A request can stay `processing` for as long as a projection has no final
  answer. The rules inside admission that read a request's state (one active
  request per Source Revision, dispatch, the reconciler, the scan, the resend
  rule) keep reading the state canonical processing left, so a slow projection
  holds up none of them. The specification states the mapping in one table
  (§5.5).
- A request, a batch and a deleted Document leave the API 30 days after they
  end. One that has not ended does not leave: an unfinished deletion stays
  visible until it is judged complete. The platform's own copy is still purged
  30 days after the deletion was recorded (`purge_at`).
- Two kinds of problem show nothing to a Source, because no request owns them:
  a projection that has stopped reporting, and a projection added later that
  never writes, or skips, an existing Document. The Document shows the last
  known facts and the platform's alerts cover the cause. The user accepted this
  cost.
- When a Source adds a projection, a dashboard that treats "not `ready`" as a
  warning lights up for every Document. The flag `needs_source_action` is the
  warning condition.
- A projection that will not process a Document has to report `skipped` for
  it, or the Source's request never ends. (Dated note, 2026-12-08, #479: it
  never ends `succeeded`; reporting `failed` instead ends it `failed` once the
  platform stops offering the Document, see the dated note above.) Serving a revision needs no extra
  report: the acknowledgement is the answer (wording updated 2026-12-07:
  [ADR-0018](0018-platform-holds-handoff-state-thin-projection-side.md)).
- `deleted` is as true as the projections' reports: the platform judges from
  their handoff records and does not search their stores (wording updated
  2026-12-07: ADR-0018).

## Decided by the main line, not by the user

The review of the ruled model found cases it did not cover. The specification
answers them as follows; each can be changed without touching the model. Points
1 and 3 qualify the user's wording ("`failed` only for a canonical failure",
"the set is fixed when canonical processing completes").

1. A request whose canonical processing succeeded but formed no Canonical
   Revision shows `failed` with `NO_CANONICAL_REVISION`, because no projection
   can ever answer for it. (Dated note, 2026-12-08, #479: a request settled
   with a stopped `failed` row also shows `failed`, with
   `PROJECTION_RETRIES_EXHAUSTED`; the two are told apart by the rows recorded
   at the settling, none for the first.)
2. A projection's answer for a later Source Revision settles the rows of the
   earlier requests that still wait for it.
3. A projection the Source removes from its Knowledge Profile leaves the
   request's set; one added after canonical processing ended does not join it.
4. A request that is not finished can carry an error when it is past a time
   limit (`PROGRESS_STALLED` in the canonical phase, `DELETION_STALLED`); a
   stalled projection shows on its row.
5. A batch item follows the state its request shows, so a batch stays visible
   while one of its requests waits for a projection.
6. A projection makes no backfill report: the platform knows the fill from
   the acknowledgements
   (reversed by #408 after
   [ADR-0018](0018-platform-holds-handoff-state-thin-projection-side.md) E4).
7. A row is computed from the reports until the request is final, so an answer
   can be lost again before settling: after a rebind, or when a new target
   follows a `skipped` (specification §5.5; wording updated 2026-12-07:
   ADR-0018).
8. A request that ended before the change is built keeps what it showed.
9. A `delete` request's rows and the Document's `held_by` are recorded at the
   judgment and change no more. A report taken afterwards shows nothing to
   the Source (wording updated 2026-12-07: ADR-0018).
10. A projection reports `failed` for a failure its owner will resolve, and
    `skipped` when it decides not to write the Document. (Dated note,
    2026-12-08, #479: after the projection's `max_failed_reports` `failed`
    reports of one target, 8 by default, the platform stops offering it and the
    row is final.)
11. Of a projection's error a Source is shown `domain`, `reason`, `message`,
    `retryable`, `metadata.cause` and `occurred_at`; the message is the
    reporter's only when the cause is `source`.
12. Settling is checked when canonical processing ends, in the readiness
    recompute, and by the scan every 5 minutes as the backstop.

## Open

- The length of the time limit for the `projections` phase. Until it is set,
  a required projection that reports nothing for a Document
  keeps the request `processing` with no error.
- Answered on 2026-12-07: the limit for a newly added projection to read a
  Source's existing Documents. ADR-0018 C5: bulk work "carries no promise of
  when it ends", and the specification's §7.4 offers the fill as `bulk`.
- Answered on 2026-12-07: whether the platform refuses a fact a projection
  reports for a Document after its deletion was judged complete. Under §7.4
  such a report is not taken: an unconfirmed `done` is `refused`
  `UNCONFIRMED`, a lower or equal `seq` is `ignored`, and a removal cannot be
  `skipped`.
- Whether a Document's status points to an earlier generation of the same
  `document_id` that is still `deleting`.
- Field names and error reasons introduced here may still change; each is
  settled when its implementation ticket starts.
