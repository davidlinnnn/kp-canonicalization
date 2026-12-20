# Processing Profile versions: upgrade, patch, retire

How a Processing Profile version is released, deployed, patched and retired. The design is #178,
revised on 2026-11-10: nothing here may depend on a Kubernetes operator, so the Temporal Worker
Controller is out and the rollout uses the commands
[Temporal documents for the CLI](https://docs.temporal.io/production-deployment/worker-deployments/worker-versioning/roll-out-and-pin)
("You don't need the Worker Controller to use Worker Versioning"). The release act is
[ADR-0010](../../../docs/adr/0010-reuse-key-from-method-identity-and-source-digest.md)'s
amendment. The Temporal evidence is in
[docs/validation/178](../../../docs/validation/178/README.md) (P1 to P8 below) and, for this
repo's code on a real paper, in
[docs/validation/80/t6-seam-b](../../../docs/validation/80/t6-seam-b/README.md).

**Not in force yet.** `paper-pdf@1` is released by the pull request that makes
`scripts/check-method-versions` count every file in this directory as released (#135). Until it
merges, CI rules 1 and 2 bind no file and no tag or release branch exists. That pull request
(#186) merges only once the end-to-end validation on the Temporal workflow passes, and on the
repo owner's word. The first run, [docs/validation/199](../../../docs/validation/199/README.md),
held the release on three output defects: #210 (code listings), #211 (chart value roles) and #212
(non-formula lines). The rerun with all three fixes,
[docs/validation/233](../../../docs/validation/233/README.md), passes: `paper-pdf@1` is
releasable.

In this repo: the routing, the worker's checks, the promoter (`kp-canonicalization promote`), the
CI rules and the CI that tags a version and opens its release branch. In #137: the Helm chart,
the promoter's CronJob and its alert route, the image build and the image tag format.

## Shape

- **Queues.** A Processing Profile version has its own task queues, `<deployment>.<queue>`, one
  for each queue its file declares in `queues` (a list drawn from `orchestration`, `inference`,
  `vlm`, `summary` and `d3`, with `orchestration`); a file without the key has all five, as
  `paper-pdf@1` does: for `paper-pdf@2`, `paper-pdf-2.orchestration`, `paper-pdf-2.inference`,
  `paper-pdf-2.vlm`, `paper-pdf-2.summary` and `paper-pdf-2.d3`. The dispatcher computes the
  orchestration queue from `adopted_version` (`workflow.task_queue`), with no map and no
  override, and a workflow schedules its Activities on the queues of the version it started on.
- **Families.** The family of `paper-pdf@<N>` is `paper-pdf`, the name before `@`. Its code is the
  module `kp_canonicalization.families.paper_pdf`: the settings its code reads, with their
  defaults (Settings below), and the workflow and Activities of each queue; the workflow is registered under the
  family's name (`kp_canonicalization/families/__init__.py`). A worker loads `--profile`, or else
  the newest file of the family of its `TEMPORAL_DEPLOYMENT_NAME`, and only that family's code.
  A new family is that module, its workflow and stages, and its profile file with `queues` and
  `feeds_mapper`.
- **One Worker Deployment per version.** All queues of `paper-pdf@<N>` belong to the Temporal
  Worker Deployment `paper-pdf-<N>` (no `.` in the name). A build is one image tag. The chart
  passes `TEMPORAL_DEPLOYMENT_NAME` and `TEMPORAL_WORKER_BUILD_ID` to every pod. A worker uses
  the build ID when `--build-id` is absent, and refuses to start when the deployment name is not
  the one of the Processing Profile it loads: an image listed under the wrong version stops
  there, before it polls. Workflows are Pinned: a workflow and its Activities run on the build
  they started on
  ("[For Pinned Workflows, an Activity starts on the pinned version](https://docs.temporal.io/worker-versioning)").
- **Deployment list.** The deployment values hold, per version, the builds to run and the one
  that should be current:

  ```yaml
  profiles:
    paper-pdf-2:
      builds: [<old tag>, <new tag>]
      current: <new tag>
  ```

  The chart renders one Deployment per declared queue of each listed build, named with the tag so
  that two builds run side by side, and a ConfigMap with this mapping for the promoter. The
  values change by pull request: CI and CD are separate pipelines, so no pipeline writes a tag
  here. Argo CD syncs with prune, so a tag removed from the list is a Deployment deleted.
- **Promoter.** A CronJob in the worker namespace runs `kp-canonicalization promote` every minute
  over that mapping (`promoter.promote`). The namespace holds Processing Profile versions only.
  - *A listed version.* Once Temporal lists every queue the version's file declares for the
    `current` build (the five when this image has no file of it, so the promoter runs an image
    that holds every listed version's file), which it
    does from each queue's first poll on, the promoter makes it current; repeating that is a
    no-op. A build that is off `builds` and no longer current is
    deleted once Temporal allows it: drained and its pollers forgotten. Right after a build's
    first poll, Temporal lists the build before it finds its version (for about 4 ms on a dev
    machine): a run that lands there logs `has no version in Temporal yet`, changes nothing in
    that deployment and leaves it to the next run.
  - *An unlisted version* is retired: when no workflow is open on its orchestration queue, the
    promoter sets the deployment unversioned, deletes each version once Temporal allows it, then
    deletes the Worker Deployment. It never skips drainage.
  - *Alarms.* The run exits non-zero and names the cause when: `current` is not among `builds`
    (nothing else is done); the `current` build is still not current ten minutes after Temporal
    first saw it (the version's create time), with what it waits for: the queues the build
    does not poll, or its version in Temporal; workflows are
    open on a build that is off `builds` (its tag was removed too early); or workflows are open
    on an unlisted version's orchestration queue (nothing is retired). Nothing else reports the
    second case: the version's workflows meanwhile wait as backlog without an error (P1).
  - *Logs and liveness.* It logs JSON lines (`time`, `level`, `logger`, `message`) to stderr:
    what it did or waits for, and each alarm and a run that raised at level `ERROR`. A run
    without alarms ends with the message `promoter ok`. Alert on a failed run and on that
    message going stale (#137).
  - *What it cannot see.* A build no pod of which ever polled (an image that cannot be pulled, a
    worker that refuses to start) does not exist for Temporal, and a queue stays listed after
    its pods die. Both are for the Deployments' readiness alerts (#137).

Limits and versions. A namespace holds at most 100 Worker Deployments and a deployment 100
versions (`matching.maxDeployments`, `matching.maxVersionsInDeployment`). Versions are
garbage-collected at the cap only when drained and poller-less;
[deployments never are](https://docs.temporal.io/production-deployment/worker-deployments/worker-versioning/sunset-and-gc),
which is why retirement deletes the deployment. Worker Deployment APIs are GA from Server 1.31.0
and version garbage collection is broken before 1.30.0, so the server must be 1.31 or later. The
Python SDK's `deployment_config` carries an experimental warning in 1.34.0: pin the SDK version.
Here "build" means a Worker Deployment version, not a Published View's Build.

## Settings

A profile file holds what decides the result: the methods and their components. Timeouts,
retries, concurrency, budgets and the preflight limits are the worker's **settings**
(`kp_canonicalization/settings.py`; ADR-0010 as amended by #516). They enter no reuse key;
`parse_group_pages` still bears on reuse (the table below).

- **Defaults.** Each family's module holds them (`DEFAULTS` in
  `kp_canonicalization/families/<family>.py`), so an image runs with no configuration.
- **Overrides.** `KP_CANONICALIZATION_SETTINGS`, a plain environment value the chart sets from
  `profiles.<version>.settings`, is a JSON object of the same
  shape with only the keys the deployment changes, such as `{"preflight": {"max_pages": 100}}`
  for paper-pdf. The value is per family: a key of another family stops the worker. Within one
  environment, give every worker of one Processing Profile version the same value;
  environments may differ.
- **A misnamed or non-numeric value stops the worker.** A key the family does not have, or a
  value that is not a number, exits 2 naming the key (a value that is not a JSON object exits 2
  too); a mistyped limit is never ignored. A number's range is not checked: 0 or a negative
  fails requests later. Each worker logs the settings in force at start.
- **Who reads what.** prepare copies the orchestration worker's settings into the plan, and
  the workflow reads only that copy (Activity timeouts and retries, the slack). An Activity
  reads its own worker's settings: request deadlines, concurrency, caps, and the summary's
  budget, which the summary worker computes when a summary starts. So workers that differ, as
  during a rolling change, differ only in those values.
- **Order.** An image before #516 ignores the variable, so setting it has no order. A later
  image that reads a new key goes out before the value names it, and the value loses the key
  before a rollback; a key a later image drops leaves the value before that image goes out
  (CODING_STANDARDS § Deployment).

| Setting | Read by | It decides |
|---|---|---|
| `preflight.*` (`max_pages`, `max_bytes`, `max_page_pixels`; Markdown: `max_bytes`, `max_images`, `max_image_pixels`) | prepare; the Markdown parse | **Whether a file is taken.** Over a limit, the request fails with a `source` error (`SIZE_LIMIT_EXCEEDED` and its kin), which the Source sees. The limit a Source meets is the deployment's: change one only with the Processing Profile owner, and tell the Sources |
| `request_cap.*`, `summary_budget_s`, `summary_s_per_request`, `enrichment_stage_budget_s.hard`, `retry.*`, `<service>_request_deadline_s.*` | the vlm, summary and d3 Activities | **Whether one enrichment or the summary succeeds**: past the cap, budget or last retry the item fails with its reason. `summary_s_per_request` is the p90 latency of one summary request: set it for the model the deployment calls (#396) |
| `parse_group_pages` | prepare | How many pages one parse Activity takes: speed and memory. A group runs the per-page models only, and one assembly over all pages builds the document, so the content does not depend on it (the checkpoint prototype compared groups of five with one run: every field equal; no other sizes and not the 20-paper corpus). A group is a reused item, though, so **a change makes every Document parse again** |
| `heartbeat_interval_s`, `heartbeat_timeout_s.*`, `start_to_close_s.*`, `activity_retry.*`, `external_start_to_close_slack_s`, `<service>_concurrency_per_document`, `summary_requests_per_worker`, `status_report_budget_s` | the workers; the workflow, through the plan | Tuning: how fast a dead worker is noticed, how hard a service is driven, how long a status report is retried. A value set too low fails requests |

The tests use the defaults with DEV's changes (`tests/dev_settings.py`). A local worker reads
only the variable, so a local paper-pdf run with d3 on this machine's CPU sets
`KP_CANONICALIZATION_SETTINGS='{"d3_request_deadline_s": {"total": 120}, "d3_concurrency_per_document": 1}'`.

**Served model names** (#562; ADR-0010 as amended by #562). A component is the method's declared
identity and enters the reuse key; the served model name, the name a worker sends to its service,
does not. `KP_VLM_MODEL`, `KP_SUMMARY_MODEL` and `KP_D3_MODEL`, each optional and read only by
that service's worker, are the `model` of every request to that service. Unset or empty, the
worker sends the Processing Profile's name: for vlm and summary the text after the first `/` of
the component (`company-vlm/Qwen3.8-27B` sends `Qwen3.8-27B`), for d3 the name `d3-check`'s
request carries (`vllm-sr/d3-mini`). The Processing Result's components, the d3 signal's `model`
and every module digest stay as they are. A value with surrounding whitespace, or a non-printable
character anywhere (control characters, full-width or no-break space, zero-width characters),
stops the worker (exit 2, naming the variable). Each of those workers logs, at start,
`model name sent to <service>: <name>` with `service`, `model`, `model_source` (`deployment`, or
`profile` for the Processing Profile's name), `component` and `headers` (the names of the headers
it sends, never their values).

- **Per version.** The chart takes the names from `profiles.<version>.models`, so the old and the
  new version of an upgrade each call their own model. The render fails on a `models` that is not
  a map, a key other than vlm, summary or d3, or one the version does not declare, and a value
  that is not a string.
- **What a value may change.** The same model under another name, for every service. For vlm and
  summary also a revised model whose results may stand beside the old ones: processed Documents
  keep their results, later ones use the new model. For d3 the value is only another name for
  `MODEL` at `REVISION`: the calibration and `t_d` hold for that model at that revision only
  (ADR-0011), and the signal records the package's `MODEL` and `REVISION` whatever is sent, so a
  revised d3 model is a new `d3-check` version and a new Processing Profile version, which reruns
  the check and finalize only. A revised model whose results must replace the old ones is a new
  Processing Profile version whose component names it, adopted and refreshed.
- **What the records tell.** Pointing the name at another model without a new version makes reuse
  treat both as one identity. With an unchanged name nothing recorded is guaranteed to tell them
  apart: an OpenAI-compatible server echoes the served model name in the response's `model`
  (recorded in the item's provider artifact and in each receipt), so it shows a change of served
  name only; `system_fingerprint` is recorded when the service sends one, and the d3 transport
  records none.
- **Order.** An image before #562 ignores the variables and sends the Processing Profile's name,
  so the value may be set in the same sync as the image. Once an endpoint does not serve the
  Processing Profile file's name, do not roll back to an image from before #562: every request to
  that service would be refused (`INFERENCE_REQUEST_REJECTED`), and removing the value does not
  help.

**Method-level limitations** (what a version's methods can get wrong, such as reading order on
some layouts) are no part of a profile file either, and no Canonical content carries them. They
are listed per Processing Profile version in the
[Canonical content specification](../../../docs/design/knowledge-platform-canonical-content-spec.md) §3.5.

## Rules that hold throughout

- A `.yaml` file in this directory on `dev` is released. It never changes, and it stays
  here as the record after retirement. A new or changed method, component or method set is a new
  file, `paper-pdf@<N+1>.yaml`. CI rule 2 refuses a change, rename or deletion
  (`scripts/check-method-versions`).
- A change under a method package that any file here lists raises that package's `VERSION` in the
  same diff. CI rule 1 refuses it otherwise.
- A pull request into a release branch changes nothing under `methods/`, a raised `VERSION`
  included (CI rule 3): a patch build must reuse what its version registered.
- `stages/finalize.py` and `status_rules/` count as part of the `canonical-mapping` package for
  rules 1 and 3: they decide the Canonical content (#81, content spec §8). A file of another
  family must name the code that feeds its own mapper, as
  `feeds_mapper: {<mapper method id>: [<path>, <directory>/]}`, or it does not load; only a
  `paper-pdf` file may leave the key out, and then means these two feeding `canonical-mapping`.
- Drafts live only in the DEV Processing Profiles of `tests/profiles/` (`paper-pdf-dev.yaml` and
  `markdown-dev.yaml`), which are not under these rules. A worker of
  a draft takes `--profile <file>`: the newest bundled file of its family is in this directory.
- One worker loads one Processing Profile. Once a method's `VERSION` rises on `dev`, `dev` can
  no longer load the older file, and the load error names its release branch. CLI defaults and tests
  use the file of the family with the highest `N` (`profile.latest_profile`). CI tags the newest
  version of each family.

## Upgrade: one PR, one deployment entry and one adoption

1. Open one PR with:
   - **The method.** A new method is a package `kp_canonicalization/methods/<id with _>/` that
     declares `ID`, `VERSION = 1` and the shape of an existing method of the same kind, with its
     tests; a document-scope method declares `SCOPE = "document"`. `stages/summary.py` takes
     exactly one method whose `SERVICE` is `"summary"`, so a second one needs that stage changed
     first. A changed method raises its `VERSION`. If a Quality Check judges the method, its
     `CHECKS` is keyed by `<id>@<version>` and calibrated for that version: with the check's
     owner, add the new version, which raises the check's own `VERSION`, or remove the method's
     entries. Until then the Processing Profile does not load.
   - **The new file.** Copy the newest `paper-pdf@<N>.yaml` to `paper-pdf@<N+1>.yaml` and add or
     replace the method's entry with its `components`.
   - **The DEV Processing Profile,** changed the same way.
   - **A new external service or exclusive resource** also needs its own task queue in the chart.
     A new inference egress updates `SERVICES` and
     [the data-security design](../../../docs/design/knowledge-platform-data-security.md) §5.

   Check the file: `kp-canonicalization profile src/kp_canonicalization/profiles/paper-pdf@<N+1>.yaml`
   prints every `<id>@<version>` with its `module_digest`, or the reason it does not load.
2. Merge it. That is the release. CI tags `profile/paper-pdf@<N+1>` and opens the branch
   `release/paper-pdf-<N+1>` (`.github/workflows/release-profile.yml`). The image build and its
   tag format are #137's.
3. Add `paper-pdf-<N+1>` to the deployment values, with that image tag as its one build and as
   `current`, and sync. The chart brings up a Deployment per declared queue and the promoter makes
   the build current once they all poll. Nothing on the Temporal side is manual.
4. The Processing Profile owner adopts `paper-pdf@<N+1>` in the same deployment values, in the
   `adoption` mapping (admission spec §3): raise `declaration` by one, set `version`, and state
   `refresh` (`none`, `all` or `{made_by: [paper-pdf@<N>]}`; there is no default). The PR may
   land with step 3's. Admission's `apply-adoption` CronJob applies it once the gate passes:
   the build is current on every queue of the adoption entry's `queues` (the five without it)
   and a test workflow of the version, on a synthetic page, ended `complete`. Until then each run logs `waiting` with the reason, and requests keep
   running `paper-pdf@<N>`. Once #98's scan runs, the platform then refreshes: one `process`
   request per document in the scope, with `initiator: platform` and that `adopted_version`.

   Every version deploys a worker for each queue its file declares, with its settings, and the
   promoter waits for those queues. The gate reads them from the adoption entry instead, so a
   version whose file declares `queues` repeats the same list there; nothing checks that the two
   agree. A `paper-pdf` file declares none, so it has all five, `d3` included, whether or not it lists `d3-check`; a d3 worker of a version without
   the check is never called and does not reach the d3 service at start.
5. Only the new or changed method computes. Check the first finished document:
   - the result's `profile` section names `paper-pdf@<N+1>` and the method's `module_digest`;
   - the request's receipts (`requests/<request_id>/attempts/`) hold only that method's requests;
   - every other enrichment says `reused: true`.

## Patch: one PR to the release branch, one to `dev`, and two changes of the deployment entry

A patch changes shared code or logging only. CI rule 3 refuses method changes. A setting needs
neither a patch nor a new version: the deployment sets it (Settings above).

**Where only images built from the default branch may go to production** (the pilot's target
environment, #137, stated on 2026-11-14), an image built from a release branch cannot be deployed
there, and step 1 becomes:

- While `dev` still loads `paper-pdf@<N>`, the patch is one PR into `dev`, and the image built
  from it is the patch build. Steps 2 to 5 apply unchanged. When a newer file exists, the worker
  is started with `--profile` naming the `<N>` file. No method can have changed: `dev` would no
  longer load the file.
- Once a method's `VERSION` has risen on `dev`, `paper-pdf@<N>` cannot be patched on its own. The
  fix ships with `paper-pdf@<N+1>`: adopt it, then retire `<N>`. This gap lasts from the merge of
  `<N+1>` to its adoption, so merge a new version when its adoption is near.

1. Branch from `release/paper-pdf-<N>`, as `patch/paper-pdf-<N>-<issue>-<slug>`, and open one PR
   back into it ([branching](../../../docs/agents/branching.md)). Open a second PR that carries the same fix
   into `dev`, or the next version ships without it.
2. Merge the first. The image build (#137) gives a new tag. Append the tag to the version's
   `builds`, set `current` to it, and sync: the new build's Deployments start beside the old
   ones, and the promoter makes it current once they all poll. New workflows ran on the new build
   0.1 s after the switch, and the routing state read `COMPLETED` (P8).
3. Nothing in flight moves. A running workflow and its Activities stay on the build they started
   on, so the fix reaches new requests only, and the patch need not replay the histories of the
   build it replaces.
4. The old build reads `draining` once it is no longer current and `drained` a few minutes after
   its last workflow ends (`describe-version`; the defaults are a 3-minute grace and a 3-minute
   refresh). Then remove its tag from `builds` and sync: Argo CD deletes its Deployments and the
   promoter deletes the version once the poller window passes (`matching.PollerHistoryTTL`,
   5 minutes by default). Removing the tag earlier strands its open workflows (P7), so read
   `drained` first. The promoter reports a tag removed too early on its next run: put the tag
   back.
5. Rollback: while the old tag is still listed, set `current` back to it and sync; the promoter
   switches current back within a minute. Workflows that started on the bad build stay pinned to
   it: let them finish, or terminate them and redrive the documents.

## Roll a method back: adopt the older version, withdraw the faulty one

A method rollback is a reprocessing, not a pointer move (ADR-0016). In the deployment values'
`adoption` entry, in one PR: raise `declaration`, set `version` back to the older version, add
the faulty one to `withdrawn`, and state `refresh`. The older version has been adopted before, so
the gate runs no test workflow: a rollback often happens while a model service is down. A result
of a withdrawn version that arrives later forms no Canonical Acceptance, and #98's scan redoes
every Document whose current revision it made.

- A downgrade must say what becomes of every higher version adopted before: in `withdrawn`, or
  in `kept` to leave it adoptable. Otherwise the CronJob refuses it (`downgrade_undeclared`), so
  reverting the version line alone cannot bring an old refresh scope back silently. `kept` is not
  recorded and keeps no document by itself: whether a kept version's documents are redone is
  `refresh`'s, so write `refresh: none` (or a scope without it) to keep them. Every later entry
  for the lower version repeats `kept`.
- If the older version was retired, put its deployment entry back in the same PR (Upgrade step 3).
  Until its build is current on every declared queue the CronJob logs `waiting` (`not_deployed`,
  `no_current_build` or `queues_not_polled`).
- **Review a change to `withdrawn` as you would a deletion.** An entry is never removed (the
  CronJob refuses it, `withdrawn_removed`), and a withdrawn version is never adopted again. A
  wrong entry makes every document that version made be redone.
- **Keep `withdrawn` empty until #98's scan runs in that environment.** Without it, the results of
  a withdrawn version are dropped and nothing redoes them. Until then, roll back with the faulty
  version in `kept` and a `refresh` scope naming it: its documents stay as they are until the scan
  runs, which reads the latest refresh scope then.

## Retire: one entry removed, required

This step is not optional. A version that no adoption names stays current in Temporal, never
reads `draining`, and so nothing scales it down (P5). Each of its queues keeps at least one
pod until the version leaves the deployment values.

1. Confirm that no adoption names `paper-pdf@<N>`: the deployment values' `adoption` mapping
   adopts another version or `none`, and admission's `apply-adoption` CronJob logged it
   `applied` or `skipped`. A start that still names it is not refused: it would wait on a queue with no worker
   (P1). Also confirm that no queued or processing admission request names it: a request keeps
   the version it was made with, and one still in the outbox is not yet a workflow (admission
   spec §3).
2. Record the "before" column below, then remove the version's entry from the deployment values
   and sync. Argo CD deletes its Deployments. The file stays in this directory.
3. The promoter does the rest. It counts the open workflows on the version's orchestration queue;
   at zero it sets the deployment unversioned, deletes every version once drainage and the poller
   window have passed, then deletes the Worker Deployment. With the defaults (a 3-minute drainage
   grace, a 3-minute refresh, a 5-minute poller window) that is several runs; #137 measures how
   long. If a workflow is still open, the promoter retires nothing and its run fails with the
   count: put the entry back until the workflows end. The same tag gives the same build.
4. Confirm the cleanup and record the "after" column.

Troubleshooting. If `describe` still finds the deployment twenty minutes later and the promoter's
runs succeed, run the sequence by hand, as P6 measured it. Nothing else guards the count: a deleted
version's open workflow stays `RUNNING` until the same build returns (P7), and a wrong queue name
or namespace also reads `Total: 0`, so the first command must name that queue under
`taskQueuesInfos` (P5):

```sh
temporal worker deployment describe-version --namespace knowledge-canonicalization-<env> \
  --deployment-name paper-pdf-<N> --build-id <current build>
temporal workflow count --namespace knowledge-canonicalization-<env> --query \
  'TaskQueue="paper-pdf-<N>.orchestration" AND ExecutionStatus="Running"'
```

Then `set-current-version --unversioned`, `delete-version` per build without `--skip-drainage`,
and `delete`.

| Field, summed over the version's queues | Command | Before step 2 | After step 4 |
|---|---|---|---|
| Pods | `kubectl -n <ns> get pods -l kp.profile=paper-pdf-<N>` (the chart sets this label on every pod of the version) | at least one per queue | 0 |
| Replicas | `kubectl -n <ns> get deployment -l kp.profile=paper-pdf-<N>` | at least one per queue | 0 |
| CPU and memory requests | the same Deployments' `spec.template.spec.containers[].resources.requests` × replicas | record | 0 |
| Version state | `temporal worker deployment describe --namespace knowledge-canonicalization-<env> --name paper-pdf-<N> -o json` | current is the newest build; `drainageStatus` is `unspecified` | `no Worker Deployment found` |
| Open workflows | the `workflow count` query under Troubleshooting | 0 | 0 |

An "after" of 0 from `kubectl` proves nothing unless the same selector listed the pods before.
