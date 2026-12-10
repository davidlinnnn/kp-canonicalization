# PPTX example contents (#337)

Two `canonical-content/v1` contents of a deck, written by hand to the
[Canonical content specification](../../../docs/design/knowledge-platform-canonical-content-spec.md)
(§3, *PPTX*). They show the target shape for the PPTX mapper (#338); no mapper made them.

| File | Deck | Shows |
|---|---|---|
| `t1-flow-zh.content.json` | `t1-flow-zh.pptx` | grounded text blocks, a list with levels, a flow diagram as a picture with its node texts in `native_text` and its branches in a Picture Interpretation, speaker notes, a hidden slide (pages 1, 2, 4), master footers as `FURNITURE` |
| `d2-review-en.content.json` | `d2-review-en.pptx` | a model-read table (no `grid`, a `table-status` whose grid has a merged header), a model-read `native_text` entry (a title drawn inside a pasted image, `unverified`), a chart as a picture with its values in a `grid` table under it, notes, a hidden slide |

The decks, their rendered pages and the model's answers are in the #339 prototype at tag
[`prototype/339-pptx-grounding`](https://github.com/davidlinnnn/data-ingestion/tree/prototype/339-pptx-grounding/docs/prototypes/pptx-grounding);
`manifest.json` there holds each deck's sha256, which `source_files` repeats. The contents
started from that prototype's `out/*.D.json`, then took the spec's rules: a note's
`markdown` is `""`, a chart is a `picture` block and its labels and values are its grid table's only, the title drawn in slide 4's image is a model-read entry, the merged header
cell spans two columns as in the deck, and every `bbox` is from the slide's bottom-left corner
(#512: the slide height, 540 points, minus the top-left value the prototype gave). Page
and picture images are not here; `check_content` does not read them.
Block refs are not contiguous (D2 skips `#/texts/22`–`31`, the axis labels #339 delivered, which
the spec leaves out: a chart's own texts outside its title and grid); a ref only has to be unique.

Run the checks that read the content alone (`SCHEMA` and `REFERENCE_*`) from the repo root:

```sh
uv run python -c 'import json, sys; from kp_canonicalization.methods.canonical_mapping import check_content; [check_content(json.load(open(f))) for f in sys.argv[1:]]; print("ok")' tests/fixtures/pptx-content/*.content.json
```
