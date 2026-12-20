# Keep the handoff state on the platform and offer a Document again until the projection acknowledges it

The handoff between the platform and a projection is redesigned around one
record that the platform keeps: for each projection and each Document, the
revision the projection last acknowledged. (#406 keys the record by
projection, Document and Resource, so that a Document moved between two
Resources is removed from one and written to the other; "record" below means
that.) A Document whose current revision is not acknowledged is owed to that
projection and is offered to it again.
The protocol built before this record (the protocol as built, below) put the
bookkeeping that keeps that state correct on the projection's side: a
registration and a numbered fact for every write, a count and digest
heartbeat, repair views, Builds with switch gates, and recovery orders after a
lost write. The user judged that side too thick.

This record states what was ruled. The protocol that carries it out was
designed and simulated in
[#406](https://github.com/davidlinnnn/data-ingestion/issues/406), closed on
2026-12-06 as "holds, with conditions": the three groups required to pass do
so on 1,000 seeds each, and a restore that is not declared does not converge
([conclusion](https://github.com/davidlinnnn/data-ingestion/issues/406#issuecomment-7456996192),
[report](https://github.com/davidlinnnn/data-ingestion/blob/prototype/406-handoff-ack-simulation/docs/research/canonical-consumption-validation-2026-10-26/round3-platform-ack/REPORT.md)).
**It is written into the specification and built (#412 to #415, 2026-12-07).**
[#408](https://github.com/davidlinnnn/data-ingestion/issues/408) wrote it into
the specification on 2026-12-06 and opened the tickets that built it; #415
removed the protocol as built from the code and the documents.

The documents of the replaced protocol:

- the canonical consumption design record was deleted on 2026-12-06, on the
  user's ruling that the documents of a replaced decision are deleted and not
  kept beside the new one; the "DR" references in this record point to
  [its last text](https://github.com/davidlinnnn/data-ingestion/blob/3c264f06c0ee40b0e96de4be2de38cdef91a8a2f/docs/design/knowledge-platform-canonical-consumption.md);
- the projection owner guide was withdrawn on 2026-12-06, so that no owner
  builds from the replaced protocol, and rewritten for this record's protocol
  on 2026-12-07 (#416): the
  [new guide](../design/knowledge-platform-projection-owner-guide.md) is the
  owners' entry document. The "owner guide §" references in this record point
  to [the old guide's last full text](https://github.com/davidlinnnn/data-ingestion/blob/15cbfb73df25484e26f1f03273a03db898c6726e/docs/design/knowledge-platform-projection-owner-guide.md);
- [ADR-0009](0009-no-broker-between-platform-and-projections.md) keeps only its decision
  against a broker and its revisit triggers (#415).

[CONTEXT.md](../../CONTEXT.md) carries the new terms, and the persistence
record's scenarios carry a dated note (#408), and the
[design index](../design/README.md) points from the deleted design record's
entry to this record.

The specification's §7.4 states the new protocol; the protocol as built was
[§7.4 as it read before](https://github.com/davidlinnnn/data-ingestion/blob/15cbfb73df25484e26f1f03273a03db898c6726e/docs/design/knowledge-platform-admission-spec.md#74-projection-reports), and the owner guide's last full text.

**The goal**

- **The whole projection side is thin** (A1). That means the owner's code and
  the consumer SDK together. A mechanism moves to the platform or goes.
- **"Only once"** (A2) means: one processing of a Document at a time, a result
  equal to a single processing, and a repeated offer that costs one read. One
  accepted case: a crash after the costly work and before the store write is
  durable; that work is done once more. The simulation gives "one at a time"
  its range: it holds for writes, not for computation (Consequences). That is
  the simulation's result; the user was not asked to rule on it.
  Dated note, 2026-12-09 ([#485](https://github.com/davidlinnnn/data-ingestion/issues/485), #519; built by #520). A2 stands under the
  kept offer (F1's note of the same date): a record still has one offer and
  one write window at a time, and the later revision waits until the kept
  offer ends.
- **No broker** (A3). The platform keeps the state in its own database.
  [ADR-0009](0009-no-broker-between-platform-and-projections.md)'s decision against a
  broker stands; E3 below replaces its one-reader rule.
- **What a Source sees does not change** (A4).
  [ADR-0017](0017-source-visible-status-states-confirmed-facts.md) is not
  reopened, and registration before a write stays; F1 below gives it its
  form.
- **The unit and the parallelism are the projection's.** The SDK hands
  Documents over one by one, each with its Resource. How many a projection
  works on at once, what its unit of work is, and whether it batches are its
  own choices.

**When something goes wrong**

- **An unacknowledged Document is offered again** (B4). The platform compares
  the Document's current revision with the projection's last status for it;
  the status report is the acknowledgement. The unit is the Document, not the
  event. The projection's own durable execution layer retries first; the
  platform's new offer is the path that remains when that fails.
- **No periodic check** (B1′). The acknowledgement is taken as what the
  projection's store holds. The platform does not ask the projection to list
  its store and does not compare a digest. A mismatch caused by a program
  error is repaired by fixing the program; a declaration then has everything
  offered again. (The ruling of 2026-12-05 said operations declare it; F7
  below says who declares: the team, for its own projection. The rulings
  named "redo everything" as that declaration. Under #406's mechanics a
  declared redo offers no removal again, so F8 below names the declaration
  that repairs an acknowledgement that was untrue: the one that treats
  acknowledgements as lost.)
- **The wait is registered by each projection** (B5). A projection registers
  how long the platform waits for an offered Document before it offers it
  again. A "still working" report keeps the wait from running out; only
  silence past the limit leads to a new offer.
  Dated note, 2026-12-09 ([#485](https://github.com/davidlinnnn/data-ingestion/issues/485), #519; built by #520): a "still working"
  report moves a kept offer's due time no later than its keep end, the first
  keep plus the registered wait (F1's note). For an offer that is not kept,
  B5 stands.
- **A Document that never succeeds keeps being offered** (B6), at growing
  intervals and with an alert to the projection's team. There is no count
  limit. A Source sees what ADR-0017 says: the request stays `processing` and
  that projection's row shows `failed`, which is not a final answer.
  Dated note, 2026-12-08 ([#479](https://github.com/davidlinnnn/data-ingestion/issues/479),
  built 2026-12-09). User ruling: the platform sets a count limit, 8 by
  default; only `failed` reports the owner sends count, silence does not; at
  the limit the platform stops offering the Document, the row is `failed` and
  final, and the request settles `failed` (ADR-0017's dated note); a Document
  stopped by an outage is recovered with a Reset. Like NATS JetStream's
  `MaxDeliver`, "the limit on attempts. It caps how many times the server will
  deliver one message"
  ([NATS, Acknowledgment](https://docs.nats.io/learn/jetstream/acknowledgment)),
  it caps a count; here the count is of the `failed` reports the platform
  takes, and an offer that ends unanswered is not counted. Decided in the
  specification (§7.4 Reports), not ruled: the limit is registered per
  projection as `max_failed_reports`, 1 to 50; the count is anchored to the
  record's generation and `seq`, so whatever gives the record a new one
  restarts it from 0 (a new revision, a platform rerun, a Redo, a rebind, a
  Reset, and a Knowledge Profile change only when it changes the record's
  target: the projection dropped and walked to a removal, then added back; one
  dropped and added back within one `declare` cycle leaves the record
  stopped); a removal has no limit.
  Dated note, 2026-12-09 ([#507](https://github.com/davidlinnnn/data-ingestion/issues/507)).
  User ruling, replacing "silence does not" of the 2026-12-08 note: silence
  counts toward the limit, and a record whose last offer ended in silence
  shows the platform's error (`PROGRESS_STALLED`, cause `platform`) on its
  stopped row; one whose last offer reported `failed` shows that report's.
  Decided in the specification (§7.4 Reports), not ruled: the count is of
  offers of the write that end without success, each `take` of the write one
  however often a token confirms again, which is `MaxDeliver`'s own count; the
  take that reaches the limit marks its offer as the stopping offer, whose
  first end without success stops the record (a `failed` report, or its wait
  or write window passing), whichever token holds it; the registered value is
  compared at the take. The name `max_failed_reports` is kept.
- **A projection that does not pull holds back only what it holds** (B2). The
  Documents it still holds stay `deleting`; a Document it never held is judged
  as usual. The platform alerts.
- **A restore is declared by a person** (B3′), whether it is the platform's
  database or a projection's. Every acknowledgement of the affected projections
  is treated as lost and every Document is offered again; a store that already
  holds the current revision only acknowledges again. Until a Document is
  acknowledged again, its deletion judgment waits for that projection. A
  restored projection keeps its query side closed meanwhile; the query side
  is one per projection, and when it may reopen is under Open. (As first
  ruled on 2026-12-05, deletion judgments paused as a whole after a platform
  restore, and a projection's own restore only closed its query side. F5
  below sets the scope: per Document, nothing platform-wide, and the
  per-Document wait applies after a projection's own restore too.)

**Rebuilding and changing over**

- **The platform knows the projection, not the copies of its data** (C0). It
  does not know how many copies of its data a projection holds. No call names
  a copy of its data, and there is no switch, retention or retire call. An
  acknowledged removal means that every copy of its data the team holds is
  cleared: a copy of its data kept for going back is either kept cleared of
  removed Documents or dropped, as the team's obligation. The changeover and
  the way back are the team's own.
  Dated note, 2026-12-08 ([#474](https://github.com/davidlinnnn/data-ingestion/issues/474)
  A3, written into the specification by
  [#475](https://github.com/davidlinnnn/data-ingestion/issues/475)). User
  ruling: an acknowledged removal no longer means that every copy is cleared
  at once. The team may mark the data first and delete it later, on three
  conditions that the
  [specification's §7.4](../design/knowledge-platform-admission-spec.md#74-projection-reports)
  (The owner's obligations) states:
  - from the `done`, nothing the projection serves finds the Document under
    that Resource or cites it, a copy kept for going back included;
  - data kept marked is deleted for good within 30 days of the `done`
    (provisional). This binds the team's online store, not its backups, and
    the Document's catalog fields and Source Metadata fall under the same
    conditions;
  - marked data is used again only after a new offer of that Document is
    confirmed with `write`.

  The ruling answered an owner team's request (#474 A3), which came with a
  guarantee that nothing finds the Document after its report. The reason for
  putting it to the user, from #475: the platform too keeps its own copy after
  a Source sees `deleted`, until `purge_at` (specification §8, #267). Where
  this record speaks of a kept copy that still holds a removed Document (F8,
  Consequences), read: one in which it can still be found. Decided in the
  specification, not ruled:
  - the `done` asserts the first condition only;
  - deleting marked data for good needs no offer and no confirmation;
  - the limit counts from the `done` that acknowledged the marking.
- **A projection may keep serving old data while it builds new data** (C1).
- **"Redo everything" is a declaration** (C6). A team declares it for its own
  projection. The platform offers every Document again, as bulk work. While it
  runs a Source sees no change and deletions are judged as usual. It serves a
  compatible change redone in place and the fill of a new copy of its data. It
  is not the declaration that treats acknowledgements as lost (B3′, F8), and
  it offers no removal again.
- **The platform records no approval and no validation evidence** of a method
  change (C4). Those stay the team's own process.
- **Order of offers** (C5): removals, then day-to-day changes, then bulk work.
  Bulk work never delays the first two and carries no promise of when it ends.

**A product made of several Documents**

The user's fact: a Resource holds many Documents and yields many Wiki pages,
and one Document may feed several pages.

- **Wiki acknowledges per run of a Resource** (D1): only when that run is
  wholly complete.
- **Each Document's report is true for that Document** (D1′). A Document is
  acknowledged only when the published pages reflect its current revision.
  The Documents a run wrote are acknowledged together when it completes. When
  one fails, the Wiki chooses between publishing the rest (it acknowledges
  them, reports the failed one `failed` and keeps its old content, D2) and
  holding the whole run (it acknowledges none). The contract does not choose.
  Acknowledging a Document that did not make it into the pages is never
  allowed.
- **A failing Document keeps its old content on the page** (D2). While a
  Document's new revision keeps failing, a page regenerated for another
  Document's change keeps the content of the revision the Wiki already holds,
  taken from the Wiki's own store, and the Wiki's row for it stays `failed` or
  `waiting`. This never applies to a removed Document.
- **The platform does not know whether a projection batches** (D3). A Document
  waiting in the team's own queue shows `waiting`, which needs no report. The
  registered wait covers the batch window, or the team reports "still
  working". A removal does not wait for a batch.
  Dated note, 2026-12-09 ([#485](https://github.com/davidlinnnn/data-ingestion/issues/485), #519; built by #520): for a kept offer
  (F1's note) the "or" does not hold. The registered wait is a condition of
  the keep: it covers the team's queue plus its longest round, and "still
  working" does not stand in for it, since it does not move the keep end. No
  ruling stood behind preferring "still working" to a longer wait; the
  projection owner guide's advice to that effect is withdrawn (#519).
- **Whether a Resource's pages change together** is the Wiki team's own choice
  (D4). The contract says nothing about it.

**What the owner team writes and deploys**

- **The SDK is a library** (E2): a Python library the team calls from its own
  Temporal activities. It brings no process to deploy; the team deploys only
  its own workers.
- **Several workers may pull at once** (E3). A Document is with one of them at
  a time, which the platform ensures; with no acknowledgement it is offered
  again after the registered wait (B5).
- **The platform knows the fill of a newly added projection** (E4) from the
  acknowledgements. The team does not report that a Source has been read.
- **The platform decides what a projection should have** (E5). It offers a
  projection only the Documents it should have, and offers the removal when
  the Source no longer wants the projection. The team does not read the
  Source's Knowledge Profile.

**The mechanics** (ruled 2026-12-06, F1 to F8)

#406 proposed the mechanics, marked each rule the user had not ruled on, and
simulated them, except three: who declares and the form of a declaration (F7,
F7a), the separate wait for removals (F6), and the count before a redo (F6).
The user ruled on those rules one by one, as F1 to F7a; F1 was ruled shortly
before the simulation's conclusion, the others after it. F8 came from the
independent review of this record, which found that the remedy named for a
wrong acknowledgement did not fit the mechanics.

- **A confirmation before every store write** (F1). After its own work and
  before it writes to its own store, the owner asks the platform once whether
  this update or removal may still land. The platform answers one of three:
  go ahead, expired (drop it), or already done. After a go-ahead the owner
  writes, and reports when the write is done; that report is the
  acknowledgement. The platform answers this one question only: what the
  owner does after a refusal (drop, generate again, merge pages) is its own,
  and the platform manages no conflict inside the projection's store. After a
  go-ahead the write lands within the registered write window or is
  abandoned, as the owner's obligation. Updates and removals follow the same
  flow, and a run of a Resource asks and reports for its Documents together
  (D1, D1′). This is the registration before a write that A4 keeps. Two costs
  were shown to the user and accepted: an answer of "expired" means that
  costly work was wasted, and while a write is in its window the platform
  does not offer that Document's removal, so a removal waits at most one
  write window.
  Dated note, 2026-12-09 ([#485](https://github.com/davidlinnnn/data-ingestion/issues/485), user rulings; written into the
  [specification's §7.4](../design/knowledge-platform-admission-spec.md#74-projection-reports), Kept offers, by #519; built by #520). One case of "expired" is
  replaced: a later Source Revision of the same Document under the same
  Resource no longer ends an offer that is not yet confirmed. The offer is
  kept, its confirmation may still answer go-ahead until its due time, which
  "still working" moves no later than the keep end (the first keep plus the
  registered wait), and the later revision is offered when the kept offer
  ends. Every other change ends such an offer as before, a kept one included:
  a platform refresh, the scan's redo of a withdrawn version's revision, a
  Redo, a deletion, a rebind, a Knowledge Profile change, a Reset and a
  restore. For those, the accepted cost "costly work was wasted" stands. The
  reason for the limit to a later Source Revision: a platform refresh, a Redo
  and the scan's redo of a withdrawn version's revision are one-time events,
  which do not keep a Document from ever being written; and the raise that
  would first keep an offer of a revision that a withdrawn method version
  made ends it instead, so no first keep extends the life of such an offer.
  A version withdrawn during a keep changes nothing. That does not say that
  nothing a withdrawn version made lands after the withdrawal: the handoff is
  not told of a withdrawal, and such a revision is offered and confirmed, as
  before, until its redo is accepted. The removal's cost gains
  one case: a removal also waits at most one write window behind a kept
  offer's write that was let through, which before was answered "expired".
  Costs shown to the user and accepted (#485, B1 and C2): a Source is shown
  the earlier revision first and the later one a round later, at worst the
  keep end plus one write window plus one round (the specification's The
  bound adds the premise: the registered wait unchanged during the keep). One more cost, stated in
  #485's handoff to #474 and accepted by the user on 2026-12-10 as the result
  of #485's A2: every round lands, so a Document changed often costs one
  round for each version.
  Evidence: for safety,
  [#478's conclusion](https://github.com/davidlinnnn/data-ingestion/issues/478#issuecomment-7516097457); for what a Source is shown, [#514's conclusion](https://github.com/davidlinnnn/data-ingestion/issues/514#issuecomment-7552408306); the rules added after them are
  verified by #520's tests. Decided in the specification, not ruled: a
  kept offer's end without success counts toward nothing and the keep voids
  the stop mark (#485, E, the main line's, told to the user); a change inside
  a write window ends every offer, kept or not; the keep is judged by the
  two revisions, whoever started the request, so the scan's rerun of a later
  Source Revision whose request ended `VERSION_WITHDRAWN`, accepted while the
  current revision is not a withdrawn version's, keeps the offer; the first
  keep is refused when the revision being replaced is a withdrawn version's,
  and that condition is of the first keep only: a kept offer stays kept at a
  further later revision, since its keep end was fixed at the first keep; a
  `confirm` of the kept offer's token that answers "already written", or its
  written or skipped report that is a resend, ends the kept offer; its
  failure report ends it as before, and "still working" ends nothing.
  Ruled on 2026-12-10, after #520 built it, on the points
  [#520's closing comment](https://github.com/davidlinnnn/data-ingestion/issues/520#issuecomment-7560348445)
  lists as done without a ruling: a registered wait lowered during a keep
  applies from the next "still working", which is still taken although the
  offer may then be past its new keep end; the seven differences of a pod of
  the earlier image while both images run (the specification's §13) are
  accepted; the SDK's `FakePlatform` models neither a withdrawn method version
  nor a wait changed during a keep, and the platform's own tests cover both.
- **A removed Document is not written back by a late publish, as the owner's
  obligation** (F2). How is the owner's own: for example one generation of a
  page at a time, with the removal queued behind it. The platform does not
  know pages; it takes no list of the Documents on a page and checks none.
  #406's rule that a Document's new content enters the store only after its
  own offer was confirmed stays.
- **A projection asks for what it is owed** (F3). It no longer reads the
  Change Feed and keeps no read position. It asks the platform for the
  Documents still owed to it: removals first, then day-to-day changes, then
  bulk work. The unit is the Document: several changes made while a worker
  was down are offered once, with the latest target (#406's word for what the
  projection should hold now: a revision, or nothing).
- **A projection that stops pulling is not retired automatically** (F4). With
  work owed and no pull for a time (15 minutes, provisional), the platform
  alerts. Retirement is declared by a person, on the condition that the team
  has destroyed that projection's store; its records are then removed and the
  deletions it held back are judged at once (in the specification: at the
  judgment's next run).
- **After a declared restore, deletion judgments wait per Document** (F5).
  Each record of that projection counts as possibly held until it is
  acknowledged again; nothing pauses platform-wide. A Document already shown
  `deleted` to its Source stays `deleted` to the Source, while the platform
  offers and confirms its removal again internally. The restored projection
  keeps its query side closed meanwhile.
- **The values are provisional** (F6), until the cluster measurements
  ([#99](https://github.com/davidlinnnn/data-ingestion/issues/99)): a wait
  before a new offer of 30 minutes by default, registered by each projection;
  a separate, shorter wait registered for removals (for example 2 minutes),
  so that ADR-0014's 10-minute cleanup target can be met; no cap on the total
  that "still working" reports can extend, with an alert once one offer
  passes 24 hours; intervals after a failure from 30 seconds, doubling up to
  1 hour (5 minutes for a removal), with an alert at the fifth failure in a
  row; a write window of 60 seconds by default and 5 minutes at most; and,
  before "redo everything" is declared, a count of what it would affect.
  Dated note, 2026-12-08 (#479): the alert at the fifth failure in a row
  stays, read from `kp_handoff_records_failing`, which now leaves stopped
  records out, so one record does not raise both alerts; it is the only
  failure alert for a write whose offers end in silence and for a removal,
  neither of which is ever stopped. The stop has an alert of its own, from
  `kp_handoff_stops_total`, at `max_failed_reports` (8 by default, 1 to 50,
  registered by each projection); `kp_handoff_records_stopped` shows how many
  records are stopped.
  Dated note, 2026-12-09 ([#507](https://github.com/davidlinnnn/data-ingestion/issues/507)):
  silence now counts toward the stop, so the fifth failure in a row is no
  longer the only failure alert for a write whose offers end in silence: such
  a write raises it first when its `max_failed_reports` is above 5, and the
  stop's alert when its stop is stored. It
  stays the only failure alert for a removal.
  Dated note, 2026-12-09 ([#485](https://github.com/davidlinnnn/data-ingestion/issues/485), #519; built by #520): "no cap on the
  total that 'still working' reports can extend" stands for an offer that is
  not kept; a kept offer ends at its keep end at the latest, with the
  registered wait unchanged during the keep (specification §7.4, Kept offers,
  The keep end; F1's note). Two
  measures are added, `kp_handoff_offers_keep_ended_total` and
  `kp_handoff_offers_kept` (specification §7.4, Logs and metrics); an alert
  rule on the first is #78's.
- **Who declares** (F7). A team declares a restore and "redo everything" for
  its own projection. Platform operations declare a restore of the platform's
  database and the retirement of a projection. Each has a declarative form;
  none is a command run inside a production pod
  ([ADR-0016](0016-declared-adoption-and-rollback-by-withdrawal.md)).
- **The form of a declaration** (F7a). Platform operations declare through a
  value in the platform's deployment repository, changed by pull request and
  applied by a scheduled job of the platform. A team declares for its own
  projection through a call to the platform's API, which the SDK provides;
  before "redo everything" it can ask for the count the declaration would
  affect (F6). Both carry an integer that the author raises and are applied
  only when it is above the last one applied, as ADR-0016 has it, so a
  repeated run applies nothing twice. A team's declaration is an API call
  because the team cannot change the platform's deployment repository and
  because #301's ruling keeps every owner obligation doable over the HTTP
  contract alone; how the team triggers the call is its own. Field names and
  endpoints are #408's.
- **Two declarations, told apart by what they do to the acknowledgements**
  (F8). The declaration B3′ ruled for a restore treats every acknowledgement
  of that projection as lost: everything is offered again, removals included,
  and a store that already matches only acknowledges again. It has two uses:
  a store restored from a backup, and a program error that made an
  acknowledgement untrue, such as a removed Document left in a kept copy of
  its data or written back by a late publish; the team fixes the program and
  then declares it. "Redo everything" (C6) keeps its meaning: the
  acknowledgements are true and the work is done again, and no removal is
  offered again. The rulings before F8 named "redo everything" as the remedy
  for a wrong acknowledgement (B1′, C0, F2); for an acknowledgement that was
  untrue F8 replaces that. The declaration is named by its effect and no
  longer only "restore"; its term is #408's to write into the specification
  and CONTEXT.md. B3′'s closed query side applies to a store restored from a
  backup; after a program error the content was already exposed, and whether
  to close the query side is the team's own call. Not taken: a redo that
  offers removals again too, which would add a pass over every removed
  Document's record to every redo, and those records only grow.

**Two rulings after the specification was written** (2026-12-06, G1 and G2;
not the deleted design record's decisions G1 and G2, cited as "DR G1" and
"DR G2" below). #408 wrote the protocol into the specification. Two points
that a Source or an owner sees had no ruling: one #408 set itself (G1), one
it left unset (G2). The user ruled on both
([G1 and G2](https://github.com/davidlinnnn/data-ingestion/issues/414#issuecomment-7458988377)).

- **Voiding a projection's acknowledgements changes no row of a `process`
  request and no readiness a Source sees** (G1). A row reads the last
  acknowledgement and the last failure whatever their generation, and changes
  when the projection reports again. This extends F5, which ruled that a
  Document already shown `deleted` stays `deleted`. A deletion not yet judged
  is F5's own case and is not changed by G1: its judgment waits, and its rows
  show that. The cost accepted: after a program error the rows of the
  Documents it touched were untrue before the declaration and stay so until
  the projection reports again. Not taken: dropping the rows of every
  Document of that projection at once, a change the Source did nothing to
  cause.
- **An owner whose read of an offer's content answers `410` or `503`
  `CONTENT_MISSING` reports `failed`** (G2). For `CONTENT_MISSING` the
  platform offers the Document again at growing intervals (B6) and alerts
  after five failures in a row (F6). (Dated note, 2026-12-08, #479: the
  platform offers it until its `max_failed_reports`-th `failed` report, then
  stops and raises the stop's alert; storage losing the object stops the
  Document after that many reports.) After a `410` the target has already
  changed: that report is ignored, and the Document, while still owed, is
  offered with the new target. G2 itself added no answer and no rule. On
  2026-12-07 (#433) the rule in force widened: any failure of a content read,
  once the owner's retries are spent, is reported `failed` with that
  failure's own reason, the platform error's or, with no answer, the owner's
  (admission spec §7.4 Reports).

Decided by the user on 2026-12-05 and 2026-12-06, in a review of the handoff
recorded on #325
([goal](https://github.com/davidlinnnn/data-ingestion/issues/325#issuecomment-7438958210),
[failures](https://github.com/davidlinnnn/data-ingestion/issues/325#issuecomment-7440709650),
[rebuilding](https://github.com/davidlinnnn/data-ingestion/issues/325#issuecomment-7453006415),
[composite products](https://github.com/davidlinnnn/data-ingestion/issues/325#issuecomment-7453227368),
[the owner's side](https://github.com/davidlinnnn/data-ingestion/issues/325#issuecomment-7453300075),
[closing rulings](https://github.com/davidlinnnn/data-ingestion/issues/325#issuecomment-7455489338)),
and, for F1 to F8, on #406
([F1](https://github.com/davidlinnnn/data-ingestion/issues/406#issuecomment-7456900621))
and #408
([F1 and F3](https://github.com/davidlinnnn/data-ingestion/issues/408#issuecomment-7457141704),
[F2 and F4 to F7](https://github.com/davidlinnnn/data-ingestion/issues/408#issuecomment-7457186135),
[F7a](https://github.com/davidlinnnn/data-ingestion/issues/408#issuecomment-7457281161),
[F8](https://github.com/davidlinnnn/data-ingestion/issues/408#issuecomment-7457578470)),
and for G1 and G2 on #414.
The user's reasons, in the user's words, as said in the review sessions of
2026-12-05 and 2026-12-06; the rulings they led to are the ones recorded in
those comments:

- On where the state lives: "我原本想像是平台要記這些狀態 … 如果跟 nats
  jetstream 貼近，應該是這個 message broker (or queue) 應該要有機制去防止多個
  worker 重複消費同個 task … 我認為改協定沒關係，只要是合理的設計都可以".
- On the protocol as built: "看起來現在已經實作的設計不能滿足我要的，而且
  projection 的邏輯太厚".
- On "only once": "我們要確保同件文件在 consumer 接走後不論如何只能被處理一次".
- On the unit: "我們應該只需要做到可以 feed document 單位給後面即可? batch
  任何的情境都由後面 projection layer 自行處理".
- On a periodic check of the store: "我認為複查不是一個好設計跟做法".
- On the wait: "就是 ack & ack wait 的概念 … 由 projection 登記".
- On Builds: "身為平台方我可以不干涉他的版本控制？".
- On a Resource's run: "做完的定義都是指，那次 Resource (KM space, or called
  bundle) 全部做完完成後，才會 ack 平台".
- On batching: "平台不需要知道背後 projection 批次與否的邏輯".
- On a failure inside a run: "如果有任一失敗，那就看 wiki 的邏輯是什麼".
- On the confirmation before a write (F1), the user restating the flow before
  accepting it: "所以流程上是 llm wiki 做完了後，會來問一次平台這次事件 (update or
  delete) 是否可以落地？可以的話他會落在自己的 storage 後才會再跟平台回報狀態?".
- On asking the platform instead of reading the feed (F3), the user's question
  before accepting it: "邏輯封裝在 platform API 裡面，未來如果流量大了，需要引入
  broker，會有很大的 migration effort?". The answer the user accepted: an
  owner's code then depends on four calls (pull, still working, the
  confirmation before a write, the report) and no longer on the feed's events
  and cursor, so a later change of dispatch stays inside the platform; and a
  broker could take over the dispatch only, because the answer before a
  write, the `deleted` judgment, a Source's rows and "only the latest target"
  need the platform's records.

## What this reverses

The canonical consumption design record
([#55](https://github.com/davidlinnnn/data-ingestion/issues/55), deleted on
2026-12-06; [its last text](https://github.com/davidlinnnn/data-ingestion/blob/3c264f06c0ee40b0e96de4be2de38cdef91a8a2f/docs/design/knowledge-platform-canonical-consumption.md)) is "DR" below.

- **DR C1 and A3**, as the only path: "the durable execution layer retries
  until success", with the platform never offering a change again. The
  execution layer's retry stays as the first path (B4).
- **DR A7 and ADR-0009**, one logical reader per projection (for Temporal, a
  singleton workflow): several workers of one projection may pull at once, and
  the platform ensures a Document is with one of them at a time (E3).
- **The cursor feed as the way a projection discovers changes** (ADR-0009; DR
  A2 to A7 on the reader's side: the events a projection reads, the position
  it reports, the expired cursor and its bootstrap, paging, read-your-feed,
  the cursor held for each projection): a projection asks the platform for
  the Documents it is owed and holds no read position (F3). The decision
  against a broker and ADR-0009's revisit triggers stand. The platform no
  longer writes the feed (#415).
- **DR G2** (the count and digest heartbeat), the heartbeat comparison, and
  the specification's sentence that a heartbeat is computed with no report of
  the Build in flight (B1′).
- **The repair view's uses** (**DR G5**): against a drifted mirror (B1′),
  after an expired `pending` (B5), after lost writes (B3′), after a report
  given up at 24 hours (B6) and before a switch (C0). No use remains: #406's
  model has no repair view and no expiry fence; its three required groups
  pass, and so do the fixed scenarios that passed in the earlier round only
  with a repair view (SC21 to SC23). That is the simulation's result; the
  user was not asked to rule on it.
- **DR R-c** (in DR C3), its scope: any Build without liveness paused every enforcement
  judgment. Only the Documents the silent projection holds wait (B2).
- **DR G7 and K2**, on the owner's side: the recovery order after the admission
  database loses committed writes. **DR B4's amendment of 2026-12-01**
  ([#293](https://github.com/davidlinnnn/data-ingestion/issues/293)): the
  start comparison of a projection whose own database was lost or restored.
  Both are replaced by the declared restore (B3′). With them goes the
  suspension of every enforcement judgment until every Build is repaired (DR
  G7, K2 and §5.6 "Lost writes"): a judgment waits per Document (F5).
  [#294](https://github.com/davidlinnnn/data-ingestion/issues/294) is no
  longer needed.
- **`PENDING_MAX`** as one platform-wide 30 minutes from a registration to its
  confirmation, followed by the repair of a whole Build (B5), and as a limit
  on batching (D3). As built, two values bounded a batch: `PENDING_MAX` bounded
  the time from registration to confirmation, and the pipeline's
  `start_deadline_s` the wait before a batch starts. D3 names only the
  first; the specification's §7.4 says the second does not apply to a
  projection.
- **The owner's 24-hour limit** on resending a report, after which the owner
  sends a repair view instead (B6 with B1′): a Document that does not succeed
  keeps being offered. Beside it, the built rule that an owner's own retries
  of a Document have a count limit, after which it reports `failed` and stops
  until a new event for that Document arrives (owner guide §12.2; DR §6, "One
  projection fails"): under B6 the stop does not last, because the platform
  offers the Document again, with no count limit. (Dated note, 2026-12-08,
  #479: the platform's own stop now lasts, after `max_failed_reports` `failed`
  reports of one target, until the record is raised (a new revision, a Redo)
  or a Reset; the owner still keeps no count.)
- **DR D2**, the Builds the platform manages: a new Build as a second feed
  consumer, the switch gates, `switch_seq`, `replaces`, retention, the
  switch-back and retire reports, `approval_ref` and `evidence_ref`; with
  them the Build lifecycle as built
  ([#280](https://github.com/davidlinnnn/data-ingestion/issues/280)) and the
  read that lists a projection's Builds (#293) (C0, C4). The Build also
  leaves the serving facts' key (DR C2), the attempt unit (DR C4) and
  publication "inside a Build" (DR B4). "Deletion covers
  building and retained Builds" (DR §6) becomes the team's obligation.
- **DR B1 and review M7**, the owner's report that a Source's backfill is
  complete: the platform knows the fill from the acknowledgements (E4).
  The backfill route is removed (#415).
- **The owner reading the Source's Knowledge Profile** (DR A9) to learn
  whether its projection should hold a Document: the platform decides and
  offers (E5). DR D1's rule stands: a projection turned off for a Source
  removes what it wrote. The Build retirements in that row become the owner's
  own (C0).
- **DR B5**, its letter: the revision written must equal the current one. A
  regenerated page may write again the content of the revision the Wiki
  already holds (D2).
- **The open items of the owner guide's §12** and both questions of
  [#313](https://github.com/davidlinnnn/data-ingestion/issues/313) (which
  revision a key shared by several pages reports; whether a Document in retry
  keeps its old content) are answered by D1, D1′, D2 and D4.

What stands: ADR-0009's decision against a broker, its revisit triggers and
its "A projection's parallelism belongs to its own execution layer" (F3 takes the feed and the
cursor away from the projection, and #415 removed the feed);
[ADR-0014](0014-removal-by-projection-cleanup.md); ADR-0017 apart from the
Build-switch and repair-view cases of point 7; DR G1 (register before write,
which A4 keeps and F1 gives its form; in #406's model the check that the
revision written is the current one runs at that confirmation); DR A3's order
(narrowing first, bulk work never ahead of daily updates), which C5 keeps; the
part of DR D2 that lets the old Build serve while the new one is built (C1);
and the ruling of
[#301](https://github.com/davidlinnnn/data-ingestion/issues/301) that every
obligation of an owner can be met over the HTTP contract alone, which was a
design limit of #406 (the SDK wraps that contract, #407). A **Build** stays
the owner's own term for one copy of its data
([CONTEXT.md](../../CONTEXT.md)); the handoff protocol no longer carries it.

## Consequences

- The platform cannot see a kept copy of its data that the team's code forgot
  to clear of a removed Document, nor a changeover made before the new copy of
  its data was filled. In the first case a Source is shown `deleted` while the
  kept copy of its data still holds the content, and going back to it makes
  the content findable again. The user was shown this cost of C0 and accepted
  it, with B1′'s remedy named for both cases: the program is fixed and a redo
  is declared. For the first case a redo does not clear the content, because
  it offers no removal again; the remedy there is the declaration that treats
  acknowledgements as lost (F8). Making each copy of its data visible to the
  platform later is an added field on the protocol.
- A wrong acknowledgement is found by people, not by the platform.
- Three obligations of an owner cannot be seen by the platform when they are
  broken. A late publish that writes a removed Document back (F2) leaves a
  Source shown `deleted` while a page still holds the content; the user was
  shown this cost; the remedy is to fix the program and then declare that
  acknowledgements are void, so that the removal is offered again (F8; the
  ruling on F2 named a redo, which offers no removal again). In #406's
  simulation the three required groups pass on 3,000 seeds with that
  obligation kept, and 163 of 1,000 seeds write a judged Document back
  without it. A write that lands after its write window (F1) is the second;
  one fixed scenario of the simulation tests it. A retirement declared while
  the projection's store still exists (F4) is the third: the deletions it
  held back are judged at once (in the specification: at the judgment's next
  run), and nothing checks the condition.
- "One at a time" (A2) holds for writes, not for computation. When a wait
  runs out while the first worker still works, two workers compute the same
  Document and one of them is let write. In the simulation's main workload
  40,943 writes landed and a further 11,352 pieces of work were done a second
  time or more, after a failure, a failed write, a crash or a new offer
  following silence. This range is the simulation's result; the user was not
  asked to rule on it.
- The platform's API is on the path of every projection write (F1, F3). While
  it is down a projection gets no work and no go-ahead: nothing is written
  wrongly, and work is late.
- A projection that never pulls again keeps the removals of the Documents it
  holds at `deleting` for as long as it is silent, until a person declares
  its retirement (F4).
- Bulk work can wait behind removals and daily changes for as long as they
  keep arriving.
- [#341](https://github.com/davidlinnnn/data-ingestion/issues/341), #294 and
  #313 were written for the protocol as built and are closed, #313 as
  answered by D1, D1′, D2 and D4.
  [#326](https://github.com/davidlinnnn/data-ingestion/issues/326) is held
  until #408 opens the tickets that rewrite the guides, and
  [#264](https://github.com/davidlinnnn/data-ingestion/issues/264) (retention
  of the serving mirror) until #408 says what the new record keeps.
  [#332](https://github.com/davidlinnnn/data-ingestion/issues/332) and
  [#334](https://github.com/davidlinnnn/data-ingestion/issues/334) each have
  one acceptance item that C0, B2 or B3′ contradicts. #406 answered their
  questions on 2026-12-06; they are blocked by #408, and the main line
  rewrites their scope after it.

## Decided by the main line, not by the user

These followed from the rulings of 2026-12-05 and 2026-12-06 and were not put
to the user as questions.
[#406](https://github.com/davidlinnnn/data-ingestion/issues/406) tested the
first five
([its conclusion](https://github.com/davidlinnnn/data-ingestion/issues/406#issuecomment-7456996192));
the sixth is a consequence it did not test.

1. The projection keeps no read position: the platform knows what is owed.
   Confirmed by the simulation, and since ruled as F3.
2. The projection side has no ledger and no counter of its own for the
   handoff. Confirmed: in the model a projection holds only its store, and a
   worker comes back from a crash with no state.
3. With C6 and E4, the projection-side bootstrap and the pass over each Source
   have no use left. Confirmed: a change of a Knowledge Profile and the fill
   of a new copy of its data are a change of target or a declared redo.
4. "An offer can serve as the registration before a write that A4 keeps."
   Refuted: with no confirmation before the write, a worker whose offer ran
   out writes a Document back after its removal was acknowledged and judged.
   Replaced by ruling F1.
5. An acknowledgement names what it confirms. Confirmed, and the revision is
   not enough: it carries the sequence number the platform gave that record
   (in #406, a number the platform raises each time the record's target
   changes and at each declared restore or redo), because comparing revisions
   alone fails when a target goes from A to B and back to A.
6. ADR-0017 point 7 loses two of its cases: a Build switch no longer takes a
   row's answer away, because the platform sees no switch (C0), and a repair
   view no longer does, since no use of it remains (above). The user
   ruled that ADR-0017 is not reopened (A4) and was not asked about point 7.

## Open

Dated note, 2026-12-06: [#408](https://github.com/davidlinnnn/data-ingestion/issues/408)
wrote the protocol into the
[specification's §7.4](../design/knowledge-platform-admission-spec.md#74-projection-reports)
and answered the items below that name it; each answer is marked *decided
here* there. The answer to a write in another worker's window is `discard`.
A restored projection reopens its query side when `reset_pending` is 0.
The restore's integer stays recorded in the platform's database, and its
application again after a rewind is intended, because each application mints
a new generation. The platform does not read its own feed for the handoff: a
single Document's change raises its records in its own transaction, and the
confirmation computes the target from the current state. The declarations are
`POST /handoff/v1/resets`, `POST /handoff/v1/redos` and
`KP_HANDOFF_DECLARATIONS`, applied by `kp-admission declare`. Records are
kept until a projection's retirement; purging them is #264's.
`start_deadline_s` does not apply to a projection. The values of F6 stay
provisional.

- Writing the protocol into the specification and opening the implementation
  tickets ([#408](https://github.com/davidlinnnn/data-ingestion/issues/408)).
- When a restored projection may reopen its query side (#408). The main
  line's reading, not a ruling: when no record of that projection still
  awaits its new acknowledgement; the platform can show that count; closing
  and reopening are the team's own act.
- The answers to the confirmation before a write (#408). F1 rules three.
  #406's model has a fourth, "later", given while another worker's write of
  the same record is in its window; how it maps onto the three is #408's.
- Where "the last one applied" is kept for a declaration of a restore of the
  platform's database (#408): ADR-0016 keeps the applied record in the
  platform's database, the one being restored, so after a rewind the
  scheduled job could apply the previous declaration again.
- Answered on 2026-12-07: whether the Change Feed is still used inside the
  platform, and how a change becomes an owed Document. A Document's change
  raises its records in its own transaction (#408), and the platform no
  longer writes the feed (#415).
- The field names and endpoints of the declarations (F7a), and how a
  declaration's result becomes a metric (#408).
- The values of F6, until the cluster measurements (#99).
- Answered on 2026-12-07: whether `start_deadline_s`, which as built bounded
  the wait before a batch starts, stays beside the registered wait. The
  specification's §7.4 waits replace it, as the dated note above says.
- Answered on 2026-12-07: whether the read closure after a restore of the
  platform's database stays under the declared restore. It does not:
  `/read/v1/` keeps answering. The Sources are asked to resend the lost
  interval's deletions; until one does, a Document deleted in that interval
  exists again and, once the declared restore is applied, is offered and
  served like any other (canonical persistence §7.2, specification §5.9).
- How long the platform keeps its records (#408, with
  [#264](https://github.com/davidlinnnn/data-ingestion/issues/264)).
- What #406's model does not cover: the database statements that make each
  platform call atomic; a confirmation before a write that is lost or late;
  a store write and its window check as anything but one event on the
  platform's clock; a store restore and its declaration as two events; a
  separate wait for removals (F6); a `skipped` report; a change of metadata
  only; the alerts; the closing of the query side during a restore; a restore
  of the whole platform database, in which Documents and their bindings are
  lost too; and a Wiki page made of more than two Documents.
- The calls for a team's declarations (F7a) in the SDK. The owner's interface
  itself is delivered (`kp_sdk.handoff`,
  [#407](https://github.com/davidlinnnn/data-ingestion/issues/407)).
- Dated note, 2026-12-09 ([#485](https://github.com/davidlinnnn/data-ingestion/issues/485)): five options were not taken with the kept
  offer (F1's note). Each stays closed until the fact beside it is seen:
  - a "started" signal from the owner, with the keep counted from it instead
    of from the take: a measured queue time about as long as a round;
  - a "still working" answer that tells the owner a later revision waits:
    the same fact;
  - a keep end registered apart from the wait: a team that needs a short wait
    with a long keep end (then an optional value, the wait by default);
  - a report that does not count toward `max_failed_reports`: after go-live,
    the stop alerts show healthy Documents stopped because of their batch;
  - keeping an offer at a platform rerun or a Redo: platform reruns frequent
    enough that the processing they discard can be measured and matters.

Conditions from #406 that #408 writes into the specification:

- A restore is always declared. A rewind of the platform's records that is
  not declared does not repair itself (970 of 1,000 seeds fail).
- The restore generation that a token carries comes from the declaration
  itself, not from a counter in the restored database: sequence numbers go
  back with the database, so a token handed out before the rewind can equal a
  later one. (In #406 the token is the opaque value an offer carries and the
  owner sends back; the restore generation is a value in it that changes at
  each declared restore, so that a report from before the restore is
  not taken; the specification's result for it is `ignored`, since `refused`
  there names a defect in the owner's program.)
- A write given the go-ahead before a restore was declared keeps its write
  window. That record is not offered until the window ends, and that write's
  report is not taken (`ignored` in the specification).
- A declared restore offers again the removals of Documents already removed;
  a declared redo does not.
- Records are not removed, a removed Document's included, except at a
  declared retirement. If a removed Document's record were purged, a store
  later restored to a backup taken before the purge could hold that Document
  again, and the platform would have no record from which to offer its
  removal. The retention rule is #408's.

The mechanics were designed and simulated in
[#406](https://github.com/davidlinnnn/data-ingestion/issues/406); #408
writes them into the specification.
