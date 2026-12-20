# Derive the processing reuse key from method identity and source digest, and freeze released Processing Profiles

A registered processing item (a parsed page group, a picture's OCR text, a
picture interpretation, a formula, a document summary) is reused by any later
request for the same Document when its reuse key matches. The key is
`sha256(document_uid | method_id@version | components | module_digest | input_digests)`:
the Document, the Enrichment Method's declared identity (its version string and
the `components` it declares, such as `layout-heron@<revision>`,
`docling-slim@<version>` or `<provider>/<model>` for an external model), a digest
of the source text of that method's own package computed once at worker start,
and the digests of the item's actual inputs. Nothing else enters the key: no
hashing of model weights, no installed-dependency versions, no configuration
values. Anything that changes a method's output lives inside that method's
package (prompts, schemas, output-affecting constants), so the package digest
covers it; timeouts, concurrency and retry limits live in the profile's
`runtime` section and never affect reuse. This refines the
[workflow v2 record](../design/knowledge-platform-processing-workflow-v2.md)
§5, which fixes the key's shape, by fixing what "module and model digest" means
in code.

Released Processing Profile files (`profiles/<profile>@<n>.yaml`, shipped in the
worker image) are immutable: a change to a method, a component or the method set
is a new file and a new profile version, which an owner adopts and the platform
refreshes. Two checks keep the human-maintained version strings honest: CI
refuses a change under a method's package without a change to that method's
`VERSION`, and refuses a modification to a released profile file; a worker
refuses to start when the profile lists a method version its package does not
declare, and a workflow fails with an integrity error when `adopted_version`
differs from the worker's profile. Even if every check were bypassed, the
package digest keeps stale items from being reused; only their labels would be
wrong.

While a profile file says `released: false` it is a draft: #80 builds paper-pdf@1
over several tickets, and version labels on results from a draft carry no
promise. The CI checks bind only profile files whose base-branch version says
`released: true`, and the methods those files list. Setting it is the release
act, in its own commit and before any later profile version is built on it;
from then on the immutability check forbids any change to the file, including
setting it back.
The package digest keeps reuse correct for drafts too.

The trade-off, confirmed on 2026-10-30 after several simplification rounds in the
#80 grilling: hashing weights, lock files or installed versions would catch a
silently swapped model or a library upgrade without a version bump, but a lock
file hash invalidates every method when an unrelated package moves, weight
hashing is impossible for the external vision-language and summary services and
slow for local ones, and each of these adds a mechanism that must stay in step
with the key. Declared identity strings plus the source digest give the same
protection for every change made through the repository, which is the only path
the design allows (a method change is a new version by definition). Three
consequences are accepted and recorded in the implementation spec: a
comment-only edit to a method package is a new method version; reuse treats
non-deterministic services as "the first successful answer wins"; and a
provider replacing a model behind an unchanged name is detected only by
recording the response's model and fingerprint fields and raising a manual
version bump. The approach matches how Azure Machine Learning (code snapshot
hash), Prefect (task source hash) and Dagster (explicit `code_version`)
decide reuse; see the research summary kept with the #80 decision log.

Amended on 2026-11-09 by
[#178](https://github.com/davidlinnnn/data-ingestion/issues/178): the release act
is now the file itself. A Processing Profile file is released once it is in
`profiles/` on `dev`. The `released` field and its separate commit go away, and
drafts use only the DEV Processing Profile under `tests/profiles/`, which these
rules do not cover. `scripts/check-method-versions` treats every `.yaml` file in
`profiles/` at the base as released: rule 1 covers the methods they list, and
rule 2 refuses a modification, rename or deletion of any of them. The field needed
a second PR, and the checks read it only at the merge base, so a version built
before its release commit merged was not bound. The new rule starts to bind when
#135 part 2 merges it. `paper-pdf@1.yaml` is already in `profiles/`, so that merge
releases `paper-pdf@1`, at a time the Processing Profile owner confirms; until
then the paragraph on `released` above describes what the repository does. The
field leaves the file in an earlier PR, because the new rule would refuse that
edit in its own diff. See the
[operating document](../../src/kp_canonicalization/profiles/README.md) and the
[#178 probes](../validation/178/README.md).

Amended on 2026-12-09 by
[#516](https://github.com/davidlinnnn/data-ingestion/issues/516) (the Processing Profile
owner's ruling): a Processing Profile file holds only what decides the result, its methods and
their components. Two sections leave it.

- `runtime` is no part of a profile. Timeouts, retries, concurrency, budgets and the preflight
  limits are the worker's settings: each family's code holds the defaults, and a deployment
  overrides single values with `KP_CANONICALIZATION_SETTINGS`. They enter no reuse key. One of them still bears on reuse:
  `parse_group_pages` decides which page groups a PDF has, and a group is a reused item, so a
  change parses every Document again, to the same content: a group runs per-page models only
  and one assembly builds the document (operating document § Settings). So a new value is no new profile version, and two deployments of one
  version may differ in them, the preflight limits a Source meets included. A worker refuses to
  start on a key its family does not have or a value that is not a number.
- `limitations` is no part of a profile, and neither the Processing Result nor the Canonical
  content carries a method-level limitation. The
  [Canonical content specification](../design/knowledge-platform-canonical-content-spec.md)
  §3.5 lists them per profile version; a document's own limitations stay in its content.

A file that still has either section does not load. Nothing was released when this changed,
so `paper-pdf@1.yaml` changed in place and no method version moved. Where the text above says
the profile's `runtime` section, read the worker's settings. See the
[operating document](../../src/kp_canonicalization/profiles/README.md) § Settings.

Amended on 2026-12-11 by
[#562](https://github.com/davidlinnnn/data-ingestion/issues/562) (the user's ruling): the served
model name, the model name a worker sends to an external service, is a deployment setting, apart
from the component. The company's endpoints serve the same model under the company's own names,
and the model may be revised over time, with or without reprocessing; the user asked for all
three services to take the name at deployment while versioning keeps working.

- A method's component stays its declared identity and enters the key; the served model name
  does not. A vlm, summary or d3 worker sends `KP_VLM_MODEL`, `KP_SUMMARY_MODEL` or
  `KP_D3_MODEL` when set, else the Processing Profile's name (for vlm and summary the text after
  the first `/` of the component, for d3 the name the `d3-check` package's request carries). The
  substitution happens in the transport, so no method package, module digest, Processing Result
  component or d3 signal changes.
- For d3 the value may only be another name for the `d3-check` package's `MODEL` at its
  `REVISION`. [ADR-0011](0011-model-judged-strong-signals-d3-quality-check.md) and the package hold
  the calibration and `t_d` for that model at that revision, a change of either is a new
  `d3-check` version, and the signal records the package's `MODEL` and `REVISION` whatever is
  sent. A revised d3 model is a new `d3-check` version, so a new Processing Profile version,
  which reruns the check and finalize only. Pointed at another revision, the thresholds no longer
  hold and the signal still names the package's model and revision.
- The chart sets the names per Processing Profile version (`profiles.<version>.models`), not once
  for the deployment: during an upgrade the old and the new version run side by side, and the
  new version's component may name a new model, so one global value would make one of them call
  the other's model.

| Case | What to do | Result |
|---|---|---|
| The company's service name differs from the component (the same model) | Give the name in the version's `models` | Results keep the component as their label |
| A model revision, no reprocessing (vlm and summary only) | Change the value, or nothing if the name stays | Processed Documents keep their results and later ones use the new model |
| A model revision, reprocessing (and every d3 revision) | A new Processing Profile version whose component (for d3, whose `d3-check` version) names the new model, adopted and refreshed | Every Document is processed again (for d3, the check and finalize only) |

The name stays out of the key because only the name changes in the first case, and the second
case is the user's explicit choice not to reprocess; putting the name in the key would reprocess
every Document in both. The cost: pointing the name at another model without a new version makes
reuse treat the two as one identity. With an unchanged name nothing recorded is guaranteed to
tell them apart: an OpenAI-compatible server echoes the served model name in the response's
`model`, so that field shows a change of served name only, and `system_fingerprint` is recorded
when the service sends one (the d3 transport records none).

Order. An image from before #562 ignores the variables and sends the Processing Profile's name, so
the value may be set in the same sync as the image. Once an endpoint does not serve the
Processing Profile file's name, do not roll back to an image from before #562: it would have
every request to that service refused, and removing the value does not help.

Where the text above says that anything that changes a method's output lives inside that
method's package, read: except the served model name, which a deployment sets (for d3, only
another name for the same model at the same revision). Where it says a change through the
repository is the only path the design allows, read: a change of model may also arrive through
the served model name. Where it says a provider replacing a model behind an unchanged name is
detected only by recording the response's model and fingerprint fields and raising a manual
version bump, read: the same holds for a deployment pointing the served model name at another
model, and those fields may not tell (above). See the
[operating document](../../src/kp_canonicalization/profiles/README.md) § Settings.
