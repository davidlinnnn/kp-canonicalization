# Enterprise AI Data Foundation

Shared language for the current high-level architecture discussion. Definitions
describe domain meaning; earlier mechanism-specific vocabulary remains in the
[historical design notes](docs/design/README.md).

## Domains and participants

**Enterprise AI Data Foundation**:
The umbrella data architecture for reusable enterprise knowledge and future
experience from applying that knowledge.

**Knowledge Platform**:
The Foundation's current design focus, spanning source integration through
governed publication of knowledge projections.
_Avoid_: ingestion platform, Foundation Platform

**Knowledge ingestion**:
The capability that acquires source information and prepares its reusable
canonical representation within the Knowledge Platform.

**External Consumer**:
An application, agent runtime, or reading experience outside the Knowledge
Platform that obtains its published knowledge through a governed interface.

**Source Owner**:
The party accountable for source content and its publication in the source
system, including adoption of proposed corrections or improvements.

**Agent Owner**:
The party accountable for an agent's behavior and adoption of changes to its
skills, memory, prompts, tools, or other operating methods.

**Tenant**:
A logical boundary for one organization or data-source owner using the
Knowledge Platform, currently bound one-to-one to a deployment. It is not part
of resource authorization policy: no grant or relation crosses it. If tenants
later share a deployment, tenant isolation is enforced in addition to resource
authorization.
_Avoid_: Resource, Corpus, access grant

**Cloud native**:
A main design axis of the Knowledge Platform: each deployable part carries only
what its own job needs, can be multiplied or replaced at any moment, and keeps
accepted work outside any single running instance.
_Avoid_: containerized, runs on Kubernetes

## Knowledge and its use

**Source**:
A configured and governed external acquisition boundary through which the
Knowledge Platform discovers Documents.
In practice, a Source is typically one Data Owner knowledge-management
application, which submits Documents and manages its Resources and their
relationships within its scope. An application needing different restrictions
or projections registers multiple Sources. A Source bounds admission, not
consumption: reading across Sources is limited only by Resource readers. The
Source-facing Canonical reads are the exception: a Source credential finds only
its own Source's Documents (admission specification §5.9).
_Avoid_: Document, end user

**Document**:
A logical knowledge object discovered through a Source, such as an SOP or a
business record, whose content can change over time. Its identity is distinct
from its name, physical location, and current file bytes. A Source identifies
each Document by its own stable identifier; after deletion, that identifier
denotes a new Document. Records before 2026-10-21 call it Asset.
_Avoid_: Asset, file, Source, current file bytes, filename, storage location

**Source Metadata**:
Key-value information a Source attaches to a Document for its own use. The
platform stores it and returns it with the Document, to that Source and to
everyone who can read the Document; it does not interpret or index it.
_Avoid_: catalog metadata, filterable attribute, access policy

**Corpus**:
The reusable knowledge scope that projections, such as Wiki and Retrieval,
consume. In v1 it is the Resource: there is no separate Corpus entity or
membership, and a Document belongs to exactly one Resource (#55). The term may
return as its own entity when a knowledge scope must differ from an
authorization scope.
_Avoid_: ingestion batch, Source, Published View, access grant

**Source Revision**:
A captured observation of a Document's main file and required dependencies, made when
they differ from the latest one's, with the source version it was submitted under, if any.
When a Source orders by source version, the latest one's content submitted under a higher
version raises that version and creates no new Source Revision. Its identity alone does not establish its order relative to other
observations.
_Avoid_: current source state, processing request

**Batch**:
A group of Documents submitted together and tracked through upload, aggregate
progress and per-item outcomes. Each item retains its own source identity, governance
relationships and result. Grouping does not determine Resource binding or grant
access.
_Avoid_: Corpus, Resource, parser execution group

**Capture Package**:
The finite set of captured source artifacts comprising a main file and its
explicitly declared dependencies required for interpretation. Attachment identity
is scoped to the package; equal bytes across packages do not merge that identity.
_Avoid_: ingestion batch, arbitrary collection of hyperlinks

**Canonicalization**:
The interpretation and normalization of source observations into a reusable
representation with attributable evidence and processing origin.

**Processing Profile**:
A named, versioned specification of the processing capabilities and completion
requirements for preparing a canonical result for a declared supported use.
It is platform-owned and format-specific; method changes, including Enrichment
Methods, enter Canonical Knowledge only through a newly adopted version.
_Avoid_: profile (alone), caller-defined feature switches, Canonical Acceptance

**Profile family**:
The versions of one Processing Profile, named by what comes before `@` in a
version (`paper-pdf` for `paper-pdf@2`). A family has its own workflow, stages
and task queues; each version declares which queues its workers serve.

**Processing Result**:
The complete durable output of one processing request for one Source Revision
under one Processing Profile version: the native extraction evidence, every
Enrichment item with its Enrichment Status, and the limitations the document
shows. Its registration is the handoff point to
Canonical Acceptance and custody; a registered result is not yet accepted.
_Avoid_: Canonical Revision, checkpoint, processing completion as acceptance

**Enrichment Status**:
The outcome a versioned status rule assigns to one Enrichment item when
processing finalizes: `failed`, `disputed`, `unverified` or `verified`.
Canonical keeps it unchanged and consumers check it before relying on the item.
A successful Processing Result, and so an accepted Canonical Revision, holds no
`failed` item: a Document with one fails its request (ADR-0011's 2026-11-23
note; built by #276).
_Avoid_: quality acceptance, verification of source truth

**Knowledge Profile**:
A Source-level setting naming the Projection Types whose products that Source's
Documents go into, and therefore the projections Context Readiness waits for. It
contains no method versions, readers or grouping.
_Avoid_: Processing Profile, Corpus, access grant

**Canonical Knowledge**:
The governed, versioned representation of source-derived content and structure
that preserves the distinction between source evidence and derived interpretation
before consumer-specific specialization.
_Avoid_: index, chunk store, universal knowledge graph

**Canonical Revision**:
A distinguishable version of canonical knowledge with traceable source inputs
and processing origin. Once accepted, its content, structure/relationships,
source/evidence mappings and producing-method attribution remain fixed; a changed
result requires a new candidate and acceptance. One `process` request forms at
most one; its identifier is opaque to readers, and its content is one write-once
object that the revision's record points at (ADR-0015).

**Canonical Acceptance**:
In the initial document scope, a traceable determination that a complete candidate
from one Document's Capture Package meets the applicable, versioned representation,
evidence, quality, and governance criteria for agreed reuse as Canonical Knowledge.
Explicitly permitted limitations may accompany acceptance, which remains subject
to current access and lifecycle controls. It takes effect at the commit of one
platform-database transaction (ADR-0015).
_Avoid_: processing completion, projection publication, verification of source truth

**Enrichment**:
Reusable derived understanding associated with canonical knowledge, such as OCR
reconstruction or image interpretation, with attributable producers and evidence.

**Enrichment Method**:
A versioned component of a Processing Profile that produces one or more kinds of
Enrichment for a declared scope from its actual inputs.
_Avoid_: enrichment plugin, per-Source enrichment option

**Quality Check**:
A versioned method of a Processing Profile that judges another Enrichment
Method's output after enrichment and contributes signals or contradictions to
that output's Enrichment Status; it produces no Enrichment of its own (ADR-0011).
_Avoid_: verification, validation step, judge (alone)

**Picture Interpretation**:
Enrichment generated from a picture, such as a caption, description, figure type
or chart values, each attributable to its producing method.
_Avoid_: image caption (ambiguous with Source Caption)

**Source Caption**:
Caption text present in captured source content and associated with a picture.
It is source content, not Enrichment.
_Avoid_: generated caption

**Document Summary**:
Enrichment interpreting a whole Document into a short overview and summaries of
its Sections, whose every statement cites the Source Evidence that supports it.
A statement found unsupported is revised or removed before publication, and the
removal is recorded in the processing record rather than shown to consumers. A
statement written from other statements rather than from text, such as an
overview statement whose cited Sections are long together, or a Section summary
written from the parts of a very long Section, may be checked against the
statements it cites, each of them checked the same way down to the text. A Section too short
for a summary of its own is summarized with the Section of its enclosing heading, when it has
one, and that Section lists it. It is distinct from
a summary or abstract present in the source itself.
_Avoid_: abstract

**Section**:
A contiguous part of a Document that the Document's own structure marks and that
Source Evidence can point to: a headed section in a paper or markdown file, a
slide or PowerPoint section in a deck, a chapter in a video. A Document without
such marks is one Section.
_Avoid_: chunk (a processing unit, not part of the Document)

**Document Category**:
Enrichment assigning a Document to platform-defined categories of document type,
paper type and topic. It never serves as an access or governance input.
_Avoid_: classification (reserved for access-policy classification)

**Source Reference**:
An explicit reference present in captured source content, such as an attachment
path, hyperlink, figure reference or bibliographic citation. Its original target
expression and any established target association are distinct, so retaining a
reference does not imply that its target has been resolved. Repeated attachment
references retain distinct revision-scoped locations and context even when they
resolve to the same fixed artifact in a Capture Package.
_Avoid_: Source Evidence, inferred semantic relationship

**Source Evidence**:
The source observations and locations supporting a represented fact or derived
interpretation. Actual location precision and support are explicit, and their
sufficiency is judged against the agreed reuse requirements.

**Evidence Lineage**:
The traceable relationship from a published result through its knowledge inputs
and processing origin to supporting Source Evidence.

**Materialization**:
The transformation of declared canonical knowledge inputs into a projection
product using an attributable method.

**Materialization Input Snapshot**:
The fixed set of Documents and exact Canonical Revisions selected as inputs to a
particular Materialization. Its references remain subject to current governance
and lifecycle controls.
_Avoid_: live corpus membership, latest revisions, access grant

**Projection Type**:
A family of knowledge products offered through a published interface, such as
Retrieval, Graph, or Wiki.

**Projection Definition**:
The specification of a projection's meaning, inputs, and transformation method.
_Avoid_: Published View, live output

**Published View**:
A governed knowledge product offered to External Consumers with its own
publication lifecycle.

**Published View Version**:
A distinguishable publication of a Published View whose inputs and producing
method can be traced.

**Build**:
One complete, independently built instance of a Published View's data,
produced by a single compatible line of its method. Document changes and
compatible method changes update it in place; an incompatible method change,
a change of storage or layout, or a repair produces a new Build that replaces
it at a switch, and a retained earlier Build can be switched back to. It is a
logical unit: its owner maps it to one or more physical search indexes or
collections, or shares one with other Builds. The owner's own concept: the
Handoff does not carry it, and switching, retaining and retiring Builds are
the owner's (ADR-0018 C0).
_Avoid_: generation, index or collection (physical storage that implements a Build), alias (the pointer that selects the serving Build), software build

**Governed Published Interface**:
The boundary through which an authorized External Consumer observes a Published
View and its permitted evidence, version, and availability information.

**Handoff**:
How the platform hands Documents to a projection and learns what the
projection holds. The platform keeps the state, one Handoff Record per
projection, Document and Resource; the projection keeps no read position or
ledger of its own.
_Avoid_: Change Feed (the platform keeps none), broker, subscription

**Handoff Record**:
The platform's record of one projection, Document and Resource: the target
(what the projection should hold now, a Canonical Revision or nothing), a
number raised at each change of target and at each Redo, the last write
confirmed and the last Acknowledgement. A record is owed while its
Acknowledgement is behind that number and the target is a revision or the
record is possibly held. It is possibly held from a confirmed write until a removal is confirmed and
acknowledged, while a Reset counts it as held again, and until the
projection's retirement; Source Deletion waits only for possibly held
records. A record whose write has had its registered number of Offers end
without success, each by a failed report or by silence, is stopped: still owed,
but offered no more until its number is raised or a Reset is declared.
_Avoid_: serving fact, cursor, lease

**Offer**:
A Document handed to one worker of a projection, with a token the worker sends
back: a write of a revision or a removal. An Offer not reported within the
projection's registered wait is offered again, unless its record has stopped.
An Offer not yet confirmed is kept when a later Source Revision of its Document
becomes the record's target (a kept offer): the write of the earlier revision
may still land, and the later one is offered when the kept offer ends. A kept
offer may be confirmed until its due time, which "still working" moves no later
than the keep end (the first keep plus the registered wait).
_Avoid_: event, message, delivery (alone)

**Confirmation**:
The question a projection asks once before each write to its own store,
removals included: may this write still land? The answer is write, discard or
done; after write, the write lands within the projection's write window or is
abandoned.
_Avoid_: registration, pending fact, lock

**Acknowledgement**:
A projection's report that the write an Offer asked for has landed in its
store, or the removal is done. It is true of the store as the projection
reports it; the platform does not check the store. A report that the
projection decided not to write a target settles the record the same way
without a store write.
_Avoid_: fact report, heartbeat, delivery receipt

**Reset**:
A declaration by a projection's team that every Acknowledgement of its
projection is void: everything is offered again, removals included, and a
store that already matches only acknowledges again. Used after a restore from
a backup and after a program error made an Acknowledgement untrue. A restore of
the platform's database is a Reset of every projection.
_Avoid_: restore (one of its uses), repair view, writes-lost declaration

**Redo**:
A declaration by a projection's team that every Document whose target is a
Canonical Revision be processed again: the Acknowledgements stay true, and no
removal is offered again.
_Avoid_: Reset, backfill, rebuild

**Projection Status Report**:
A projection's report on an Offer, in the platform's common error format:
done (the Acknowledgement), skipped or failed, and while it works, its stage
and progress. The owner remains authoritative; the platform does not
interpret owner-defined stages, error reasons or method manifests.
_Avoid_: Published View Version, platform-defined pipeline stages

**Context Readiness**:
How much of a Document can be used now: nothing yet, its Canonical content only,
some or all of the projections its Knowledge Profile requires (serving the latest
Source Revision or an older one), or nothing because of deletion or withdrawal. A
Document under deletion is not "deleted" until no projection can still find it;
a projection may keep the data marked for a limited time after that (admission
specification §7.4 The owner's obligations). Why a
submission failed is reported on its request, not here. It neither gates
publication nor grants access.
_Avoid_: Canonical Acceptance, projection input readiness, publication approval, access grant

**Projection Definition Owner**:
The party accountable for a projection's meaning and adoption of changes to its
definition or method.

**Published View Owner**:
The party accountable for a knowledge product's publication, withdrawal, and
replacement.

## Governance

**tSSO**:
The company's user-authentication authority, whose tokens establish user identity
for resource authorization.
_Avoid_: resource authorization decision, GAM

**GAM**:
The company's central resource-authorization service, governing relationships
between resources and users identified through tSSO and providing request-time
authorization decisions.
_Avoid_: user-authentication provider, tSSO

**GAM-compatible Authorization**:
An alternative resource-authorization mechanism using tSSO user identity and
conforming to the agreed GAM authorization meanings and supported scope.
_Avoid_: separate user identity system, API-shape compatibility alone

**Resource Service**:
The platform capability through which authorized maintainers manage resources,
their relationships and authorization-target bindings within a declared scope,
when the platform's built-in authorization is used. With GAM, maintainers manage
these relationships directly in GAM.
Knowledge-domain ownership and applicable policy authority remain distinct.
_Avoid_: new content/lifecycle authority, grant from registration alone

**Resource**:
A declared authorization target or scope, defined by its Resource Maintainer, to
which document bindings and access policies apply. In v1 it is also the Corpus,
and a Source binds Documents only to Resources it created; binding alone grants
no user access.
_Avoid_: mandatory Workspace entity, source-authorization override

**Resource Maintainer**:
The Source accountable for a Resource. It manages the Resource's readers, is the
only Source that places Documents in it, and may delete it when empty.
Maintaining a Resource grants no read access.
_Avoid_: owner, reader

**Resource Contributor**:
A Source that a Resource Maintainer has permitted to place Documents into that
Resource. The grant confers no read access. Not offered in v1 (#55): only a
Resource's maintainer places Documents in it.
_Avoid_: reader, maintainer

**Resource Reader**:
A user or client permitted to read a Resource's Documents and their published
products.
_Avoid_: member, grant from Corpus membership

**Eviction**:
A Resource Maintainer's removal of a Document from its Resource. The Document is
left without a Resource, its disclosure stops as after Source Deletion, and its
Source may bind it again. Not offered in v1 (#55), where a Resource holds only
its maintainer's Documents.
_Avoid_: Source Deletion, withdrawal, Custody Purge

**Authorization Decision**:
The answer to whether a subject may perform an action on a Resource: allow,
deny or unavailable, with when it was evaluated and how long it may be reused.
Unavailable never counts as allow.
_Avoid_: access grant, cached permission

**Source Policy Authority**:
The party entitled to define or change source access policy, held by the Source
Owner or an explicitly authorized delegate. Its authority is distinct from
submission permission and platform operation.

**Source Authorization Binding**:
The attributable association between a Document and the authoritative policy or
authorization target governing its access. The binding is not itself an access grant.

**Source Authorization Ceiling**:
The maximum audience permitted by the applicable source authorization policy.
Enterprise restrictions may narrow that audience.

**Effective Access Policy**:
The access conditions resulting from source authorization and all applicable
enterprise restrictions, including purpose, classification, and security domain.

**Protected Observation**:
Anything an observer can learn through a governed interface, including content,
existence, relationships, citations, summaries, and retrieval representations.

**Fail-Closed Governance**:
The absence of disclosure when the platform cannot establish that the relevant
access is permitted.

**Platform Security Baseline**:
The versioned statement of the data-security guarantees the platform currently
provides, and of whether each detection control records, warns or gates. It is
the acceptance criteria for platform security and tightens over time.
_Avoid_: AI policy, authorization policy, Effective Access Policy

**Source Deletion**:
A Source's attributable statement that a Document no longer exists at the
source. It stops disclosure of that Document; it is neither governance
withdrawal nor Custody Purge, and omission from a submission never implies it.
_Avoid_: withdrawal, Custody Purge, omission from a batch

**Custody**:
The platform's accountable keeping of an admitted Source Revision's files and of
adopted results: their content is fixed and they stay readable until Custody
Purge. Custody begins at admission; a file uploaded but not admitted is not in
custody, wherever it is stored.
_Avoid_: storage, bucket, staging

**Custody Purge**:
Destruction that makes the affected retained information unrecoverable in
platform custody, including its dependent copies. In the pilot its unit is the
Document: a purge removes every object of a deleted Document and keeps the
records' identifiers and times. Removing a replaced Canonical Revision of a
live Document after its retention window is added before production (#269).
_Avoid_: unpublication, tombstone, ordinary withdrawal

## Experience and improvement

**Knowledge Loop**:
The cycle of knowing, applying, learning, and improving through reusable
knowledge, observed execution, and accountable adoption of changes.

**Agent Trace**:
The execution records emitted by an agent runtime and its tools, whose format
and completeness may depend on the producing system.
_Avoid_: Canonical Agent Trajectory, verified outcome

**Canonical Agent Trajectory**:
A reusable representation of observed agent execution connecting task context,
actions, tool interactions, knowledge use, results, and available outcome or
feedback evidence.
_Avoid_: raw log, agent memory, generated success narrative

**Canonical Experience**:
The future canonical domain for reusable observations of AI and agent execution;
Canonical Agent Trajectories are a proposed core representation within it.
_Avoid_: agent memory, training dataset, Canonical Knowledge

**Knowledge Consumption Reference**:
A non-authorizing reference to the published knowledge actually observed during
an execution, preserving the connection to its version and permitted evidence.
_Avoid_: access grant, latest knowledge, copied content

**Improvement Candidate**:
An evidence-backed proposal to change agent behavior, a projection method or
product, a canonical processing method, or source content.
_Avoid_: approved change, verified source fact

## Review

**Architecture Direction Review**:
A review of problem framing, scope, responsibilities, principles, trade-offs,
and the questions to investigate in subsequent design.
_Avoid_: logical-contract endorsement, delivery approval

**Review Record**:
The record binding a candidate version and review scope to reviewer outcomes,
rationale, objections, and follow-ups.
