# kp-canonicalization: instructions for coding agents

For an agent working in the `kp-canonicalization` product repo, whose root holds `SOURCE.md`. A root without `SOURCE.md` is the source repo, which keeps this file only to ship it: follow that repo's own root `AGENTS.md` instead.

## What this repo is

- A published product of the source repo, `data-ingestion`. Each release makes this tree from one source commit, named in `SOURCE.md`, and replaces every file here except the company's CI file.
- Development happens in the source repo, which the company network cannot reach. A change made here goes back to it the same day: tell the person you work for, who opens the pull request to its `dev` branch. The next release overwrites whatever stayed only here.
- Three product repos are released together from the same source commit:
  - `kp-admission`: the platform API, the dispatcher, the jobs, the reference projection and `kp-sdk`.
  - `kp-canonicalization`, this one: the processing worker and promoter of each Processing Profile version, with the model weights in `weights/`.
  - `knowledge-platform-chart`: the Helm chart and the deployment document.
- `README.md` is this repo's entry point for people: the image and its weights, what the model endpoints must provide, the on-site checks.

## Set up, check and test

At the repo root:

```sh
uv sync --frozen       # .venv from uv.lock
scripts/check          # lint, format and type checks
scripts/check --all    # also starts the S3 stand-in and runs the whole pytest suite; needs Docker
```

The docling tests read the model weights and fail without them. `README.md` § 建置、檢查與測試 says how to put `weights/` back together for them, and what else `--all` needs (container images, the `temporal` CLI). Report a check you could not run as not run.

## Read before you change anything

- `CODING_STANDARDS.md`, before writing or reviewing code.
- `CONTEXT.md`, the glossary of the domain's terms.
- `docs/adr/`: the ADRs on the area you touch. A change that contradicts one says so in its commit message and pull request.
- The contract the code is built from: `docs/design/knowledge-platform-canonical-content-spec.md`, the content of a Canonical Revision. The admission specification, which governs what this worker reports to admission, is `docs/design/knowledge-platform-admission-spec.md` in `kp-admission`.
- Before changing a Processing Profile file or an Enrichment Method: `src/kp_canonicalization/profiles/README.md`, how a version is released, patched and retired.
- Which one wins: a difference between the code and a contract, or between two documents (an ADR included), is a finding to settle in the source repo: quote both, tell the person you work for, and change neither until it is settled.

## How to work

- Test first, at the seams the contracts and `CODING_STANDARDS.md` name: write the test, see it fail for the reason you expect, then write the code that passes it.
- Design a new interface before writing it: what its callers need, what it hides, how a test reaches it.
- Before a change merges, review it on two axes: against `CODING_STANDARDS.md`, and against the contracts or the request it implements.
- Before adding a contract or changing what one promises, have a reviewer with fresh context (a person, or a new agent session) check it against its sources (the specifications, the ADRs, the code), and answer every finding: fixed, declined with the reason, or taken to the person who decides.
- Company-internal names, hosts, email addresses, local paths and secrets stay out of every file and commit: the product repos and the source repo are public.

## What is not here

- Ticket numbers such as `#208` name issues of the source repo on GitHub, which the company network cannot open: read them as labels.
- `CODING_STANDARDS.md`, `CONTEXT.md` and `docs/adr/` are verbatim copies of the source repo's files. In them, "this repo" is the source repo, and the tools they name that are not here, such as its documentation checks, run there. Their links, and the contract's links, to design records, research and validation evidence that is not here point into the source repo.
- A path a document names that is not here: look in the other two product repos, otherwise it is only in the source repo.
- Splitting the trees and publishing a release happen only in the source repo.
