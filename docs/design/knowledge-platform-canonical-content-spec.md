# Canonical content specification

Status: **Contract** (#81, #316). The content object of a Canonical Revision: what it holds,
how it names the artifacts it uses, how it is validated before a candidate is handed over, and
how its schema and its mapper are versioned. Every document type maps to this one schema (the
2026-12-02 ruling, #316). The paper PDF mapper is built (#81); the Markdown rules below are
what the Markdown Processing Profile's mapper builds to ([Markdown Processing
Profile](knowledge-platform-markdown-profile.md), #312), and are marked *Markdown*; the
PPTX rules are what the PPTX Processing Profile's mapper (#338) builds to, and are marked
*PPTX*. Read by the Canonical content reads (#268, #472) and by every Projection.

Sources: the [Canonical contract](knowledge-platform-canonical-contract-draft.md) §2 (the six
groups) and §5 (the mapping validation procedure), the
[Canonical persistence](knowledge-platform-canonical-persistence.md) design result (#57 A2,
B2–B9, scopes 3 and 4), the [admission specification](knowledge-platform-admission-spec.md)
§3 and §7.3 (the candidate), the [processing workflow v2](knowledge-platform-processing-workflow-v2.md)
§7–§8 (the Processing Result) and the #84 decisions U1, U2 and D4
([closure](../research/issue84-closure-decision-2026-10-20.md)). The Markdown rules are #311's
proposals P1–P10 ([findings](https://github.com/davidlinnnn/data-ingestion/blob/prototype/311-markdown-canonical-content/docs/prototypes/markdown-canonical-content/FINDINGS.md)),
made in place before `paper-pdf@1` is released (§8), and #312's decisions for `markdown@1`
([Markdown Processing Profile](knowledge-platform-markdown-profile.md)). The PPTX rules are #337's, after path D
(the user's ruling of 2026-12-03 on #331: the model gives the layout, each block's characters
come from the text layer of the deck's PDF rendering, and notes, hidden slides and chart values
come from the PPTX) and #339's [findings](https://github.com/davidlinnnn/data-ingestion/blob/prototype/339-pptx-grounding/docs/prototypes/pptx-grounding/FINDINGS.md);
examples are in `tests/fixtures/pptx-content/`.

The `kp-admission` and `kp-canonicalization` product repos carry this document without most
of the documents it links to. Of those, the ADRs it cites ship with it (#655), and the
admission specification ships in `kp-admission` only; the Markdown Processing Profile, the
Canonical contract, Canonical persistence, the processing workflow v2, the #84 closure and the
validation records of #82, #298 and #401 are in no product repo. The same holds for the paths it
names under `docs/validation/` and `scripts/`; the paths under `src/` and `tests/` are in
`kp-canonicalization` only.

## 1. Where it is made

`finalize`, the last registered stage, maps the Processing Result to the content, validates
it, writes it once and hands its candidate over (#57 B2: no fifth stage; processing never
touches the database). The platform's acceptance transaction decides whether it becomes the
Document's current revision (admission spec §3; #57 B5).

```mermaid
flowchart LR
  R[Processing Result<br>+ outcome records<br>+ assembly document] --> K{completeness<br>rule}
  K -- an item has no result --> F[request failed<br>no object, no candidate]
  K -- passes --> M[map]
  M -- an artifact is missing --> F
  M --> V{validate<br>§6}
  V -- fails --> F
  V -- passes --> W[write once<br>documents/uid/revisions/crv.json]
  W --> C[candidate in the last report<br>and the workflow result]
  C --> A[admission: Canonical Acceptance]
```

Order inside `finalize`, each step only when the one before passed: the completeness rule
(#57 B7, B9; #276), mapping, validation, the content object, the Processing Result
(`requests/{request_id}/result.json`), then the candidate. A request that fails any step before the content object leaves none; one
that fails after it (writing the Processing Result) leaves the object (§2). Either way it
leaves no candidate and no result with `"outcome": "complete"`.

## 2. The content object

- **Key:** `documents/{document_uid}/revisions/{canonical_revision_id}.json`, where
  `canonical_revision_id` is `crv_` and the request id's 32 hex digits (#57 B3). Known before
  processing starts.
- **Write once.** A retried or redispatched `finalize` that finds the object keeps it, and the
  candidate reports the stored object's sha256 and size, not those of the bytes it computed
  this time (the two can differ when the mapper changed between the runs, which before a
  profile's release needs no new version, or when the installed docling-core changed, §8).
- **Bytes:** compact JSON with sorted keys, UTF-8.
- The candidate (§5) names the object by this key. "Reference" in this document means only
  an artifact reference (§4), which never carries the `documents/` prefix.
- An object written for a request that then forms no acceptance stays; the Document's custody
  purge (#267) removes it with the rest of the Document.
- No artifact is moved or copied: the content names artifacts where processing registered
  them, under `documents/{document_uid}/items/` (#57 A2, scopes 3 and 4).

## 3. Fields

The fields fall into four groups by what a reader does with them. The grouping is a reading
order and promises nothing of its own: §3.1 to §3.5 and §4 define every field, and the group
changes neither whether nor when a field is present.

| Group | Fields | A reader needs them |
|---|---|---|
| Body | `schema`; a block's `ref`, `kind` and `markdown`; an enrichment's `method_ref.id`, `item_id`, `target_refs`, `content` and `status` | Always. The body Markdown is the blocks' `markdown` joined (§3.2). A table or a picture is told by its `ref`'s collection, not by `kind`. `method_ref.id` names the method that made an enrichment (in `paper-pdf@1`: `picture-ocr`, `picture-interpretation`, `formula`, `code`, `table-status`, `document-summary`; in `markdown@1`: `picture-ocr`, `document-summary` and, for its Picture Interpretation, `standalone-picture-interpretation`) and, for a Picture Interpretation, the end of `item_id` names the output field; `target_refs` says what the enrichment is about; a table's `status` says what a reader may do with its values (§3.3; a table with `grid` has no status) |
| Citing and showing | `revision.canonical_revision_id` and `revision.source_revision_id`; a block's `locators`; `pages`; a picture's `image`; `artifacts` | To name a block from outside the revision, to say which Source Revision the content is of, to point at a block's place in the source, or to show a page or a picture (§4) |
| By format or use | A block's `text`, `role_uncertain`, `parent`, `grid`, `native_text`, `alt`, `title` and `source_target`; an enrichment's `origin` and `method_ref.version`; `omitted`; `limitations` | When its use calls for one: a block's text without Markdown syntax, and source text that is in no `markdown` (a speaker note, *PPTX*; the text inside a picture, `native_text`); whether a block's `kind` is untrusted, which `role_uncertain` `true` says (its `text` came from `orig`; *PPTX*, the model gave the role), while what a profile version's methods can label wrongly is §3.5's; nesting (*Markdown*, *PPTX*); a table's own cells; a picture's alternative text and title, and the target of one that was not captured (*Markdown*); whether an enrichment rebuilds source text or interprets it, which also marks model-read text (*PPTX*); the version of a method whose `content` the reader parses (§7); what the source has and the content does not (§3.4); the facts of this document; what a profile version's methods can get wrong is §3.5's table, not the content |
| Tracing | The rest of `revision`; `source_files`; `processing`; an enrichment's `scope` and `status_reason` | To trace how the content was made. No rule of this document asks a reader to act on them, except that §3.5's table is looked up by `processing.profile`. The methods' code digests, the runtime identity and each item's signals and evidence files are not in the content: the platform keeps them in the Processing Result of `revision.request_id` (§3.1, §3.3) |

Every field below is present (no optional keys) unless the table says *only when*. A field
not listed is not in the content: the mapper adds nothing beyond this table.

### 3.1 Top level

| Field | Contract §2 group | Value |
|---|---|---|
| `schema` | identity | `"canonical-content/v1"` (§7) |
| `revision` | identity | `canonical_revision_id`, `document_uid`, `source_revision_id`, `request_id`, `adopted_version`, `adoption_sequence` |
| `source_files` | identity | `[{role, sha256, size, media_type}]`, the request's files. Their custody keys are not here (they carry the bucket); the Processing Result of `request_id` has them |
| `processing` | processing attribution | `profile` (the Processing Profile version, e.g. `"paper-pdf@1"`), `status_rule`, `methods` `[{id, version, components}]` in profile order (the mapper is one of them, §8). Its parse method names its parser's version in its `components` (ADR-0010). Each method's `module_digest` and the `runtime_identity` (Python, docling-slim and build) are the platform's to know: the Processing Result of `revision.request_id` keeps them, and the content does not carry them. They are the identities of the run that wrote that Processing Result: a retried `finalize` keeps the content an earlier run wrote (§2), of the same Processing Profile version |
| `pages` | Source Evidence | The source's pages, `[{page, width, height, image}]` in page order: the physical page from 1, its size in PDF points, and the reference of its page image (§4). `[]` for a source without pages (Markdown). *PPTX:* one entry per shown slide; `page` is the slide's number from 1, hidden slides counted, so the numbers skip a hidden slide (1, 2, 4); `width` and `height` are the slide size in points, which is the rendered page's size; `image` is that slide's rendering |
| `blocks` | content | The body in reading order (§3.2) |
| `enrichments` | Enrichment | One per Enrichment item (§3.3) |
| `limitations` | coverage and limitations | `[{code, scope, detail}]` (§3.5) |
| `omitted` | coverage and limitations | What the source has and the content does not deliver, each with its rule (§3.4): `{ref, reason}` for a node, `{ref: null, reason, locators}` for a source range that is no node |
| `artifacts` | Source Evidence | The manifest (§4) |

### 3.2 Blocks

`blocks` is the native document body in reading order. PDF: the docling document's body tree,
depth first, groups (lists, inline groups) entered but not delivered. *Markdown:* the parsed
document's blocks in source order; a container (a list, a block quote) is not delivered, and a
block inside a delivered block names it as `parent`. *PPTX:* slide by slide, the regions the
model finds on the slide's rendering in the model's reading order, then a block for each
visible text no region claims (below), then the slide's speaker notes. The body Markdown is the blocks' `markdown` joined by a blank line (`"\n\n"`).

| Field | Value |
|---|---|
| `ref` | The node's reference in the parsed document, `#/<collection>/<n>` (`#/texts/3`, `#/tables/0`, `#/pictures/1`); for a PDF, docling's reference; *PPTX:* the mapper's numbering of its blocks and entries. Unique in the revision. The collection decides the block's fields below. Enrichments, summary evidence and Projections name a block by it, together with the `canonical_revision_id` (Canonical contract Q25) |
| `kind` | A docling label (`title`, `section_header`, `text`, `list_item`, `caption`, `footnote`, `formula`, `code`, `table`, `picture`, `document_index`, …), or `notes`: a speaker note (*PPTX*), which docling has no label for. Not a closed set (§7) |
| `locators` | Where the node is in the source, one entry per position, told apart by `kind`. `{kind: "pdf", page, bbox}`, one per docling provenance: `page` is the physical page from 1; `bbox` is `{l, t, r, b}` in PDF points on that page, measured from the page's bottom-left corner, so `t` is above `b` (`t` greater than `b`, equal only for a box of zero height); a box docling gives from the top-left corner is turned with the page's height (a top edge of 220.2 on a page 792 points high is `t` 571.8). *Markdown:* `{kind: "markdown", line_start, line_end}`, lines of the request's `main` file counted from 1, both included; a line ends at LF, CR or CRLF. The lines are the block's own, never its container's or a child's: a `list_item`'s run from its marker's line to the last line of its first paragraph (the marker's line alone when it has none), and a paragraph's leave out the line of an image lifted from it. *PPTX:* `{kind: "pptx", slide, bbox}`: `slide` is the slide's number as in `pages`; `bbox` is `{l, t, r, b}` in points on the slide, from its bottom-left corner as for a PDF page, *only when* the block has a position on the slide (a note has none: `{kind: "pptx", slide}`). `kind` is an open set (§7): a reader skips a locator whose kind it does not know |
| `parent` | *Only when* the block is inside another delivered block (*Markdown:* a list item and anything inside one; the block an image was lifted out of; *PPTX:* a chart's grid table): that block's `ref`, which comes earlier in `blocks`. The PDF mapper delivers none |
| `text` | *Text nodes (`#/texts/…`) only.* The node's native text. PDF: the text layer's, docling's `text`, or its `orig` when `text` is empty. *Markdown:* its inline content's text without the Markdown syntax, a line break inside a paragraph read as a space; for `code`, the code as written. *PPTX:* the text layer's characters inside the block's box, or the model's reading (below); for `notes`, the note's paragraph as the PPTX holds it |
| `role_uncertain` | *Text nodes only.* `true` when `text` came from `orig` (#84: docling emptied `text`, so the role it gave the node is not trusted); otherwise `false` (always, for Markdown). *PPTX:* `true`, since the model gives the role (or none did, for a block of unclaimed text), except `false` for `notes` |
| `image` | *Picture nodes (`#/pictures/…`) only.* The reference of the picture image (§4). `null` only when the source names a target that was not captured, such as a remote URL in Markdown, or an attachment in a format the profile does not read (*Markdown:* a media type other than those below, such as SVG); `source_target` then holds the target (§3.5 names the document limitation of each case). A PDF picture always has its image |
| `alt` | *Pictures, only when* the source gives alternative text (*Markdown*): as written. An image with empty alternative text (`![](a.png)`) has no `alt` |
| `source_target` | *Pictures, only when* the source names the image's target (*Markdown*): the image's link destination as CommonMark reads it (backslash escapes and entity references resolved), with each character a URL cannot hold percent-encoded, so `<my img.png>` is `my%20img.png`. It is a URL when it begins with a URI scheme (RFC 3986: a letter, then letters, digits, `+`, `-` or `.`, then `:`) or with `//`; otherwise it is a path. A path is matched to an attachment so: percent-decode it once, as UTF-8; split it at `/` (a backslash is no separator); start from the root of the request's files when it begins with `/`, otherwise from the directory of the `main` file's `path`; drop each `.` segment and let each `..` remove the segment before it. The result must equal one attachment's `path` (its `.` segments dropped) character for character, case included; a query or a fragment is part of the path. An empty target, one that climbs above the root, one that does not decode, and one that equals no attachment's `path` fail the request `ATTACHMENT_MISSING`; an attachment an image uses, in a format the profile reads (below), whose bytes cannot be decoded fails it `ATTACHMENT_UNREADABLE` (both with cause `source`, not retryable; [Markdown Processing Profile](knowledge-platform-markdown-profile.md) §4, §8) |
| `title` | *Pictures, only when* the source gives the image a title (*Markdown*) |
| `native_text` | *Pictures only.* `[{ref, text, role_uncertain, locators}]`: the text nodes docling placed inside the picture (text-dense figures), native text of the source, kept apart from the picture's generated supplement (§3.3) and not in `markdown`. `[]` for Markdown. *PPTX:* the text inside a picture region (a flow diagram's node and branch labels, a chart's title), one entry per string, `role_uncertain` `true`, each grounded or model-read as a block is (below); a chart's category names, series names and values are its grid table's |
| `grid` | *Tables, only when* the cells are the source's own (*Markdown*; *PPTX:* a chart's values): the table's grid, §3.3's grid shape (a Markdown table's rows split as §3.2's Markdown by kind says). Such a table has no `table-status` entry and no status (§3.3) |
| `markdown` | The block's part of the body Markdown, by kind below |

The PDF mapper's Markdown by kind; a table or picture is told by docling's collection
(`#/tables/…`, `#/pictures/…`), whatever its label (docling may label a table
`document_index`):

| Kind | `markdown` |
|---|---|
| `title` | `# ` + text |
| `section_header` | `#` × (docling `level` + 1, at most 6) + ` ` + text |
| `list_item` | `- ` + text |
| `formula` | `$$`, newline, the formula item's LaTeX (its enrichment's `content`), newline, `$$`; the native `text` stays in `text`. Without a formula enrichment, the native text in the same fence |
| `code` | ```` ``` ````, newline, the code item's `content`, newline, ```` ``` ````. The code method prefers the native text layer with indentation from coordinates and asks a model only where the box has no text layer (#84 F14) |
| a table | A simple table as a Markdown table; a complex table (any cell spans more than one row or column) as docling's HTML export, because the Markdown export repeats a spanning cell and drops a parent header out of the table (#84 F21). Either way a merged cell appears once |
| a picture | `![](` + the picture image's reference + `)` |
| any other | text |

Inline math and inline code inside a paragraph keep the text layer's characters; nothing
rebuilds them in v1 (§3.5's method-level limitations `INLINE_MATH_NOT_RECONSTRUCTED`,
`INLINE_CODE_NOT_RECONSTRUCTED`).

A caption or footnote that docling attaches to a table or picture is its own block right after
it, in reading order. A caption docling labels as body text is a `text` block attached to
nothing, at its own place in the reading order, and a figure made mostly of text can be body
blocks with no picture block (§3.5's method-level limitations `CAPTION_READ_AS_TEXT`,
`TEXT_FIGURE_READ_AS_BODY`). A PDF table's cells are in its table enrichment (§3.3), not in
blocks.

*Markdown:* the Markdown mapper's rule, by kind. A block inside a list item is indented by the
width of the item's list marker plus one, the item's content indentation as the body writes it,
and a block inside a block quote has `> ` before each of its lines, once per quote level. The
prefixes of a block's containers are written outermost first; a block in no container has none.
The body Markdown so reads as the source does, but which block holds which is `parent`'s to say.
Parsed again, the body Markdown gives the same kinds and texts in the same order, and the same
nesting, with these differences and no others:

- **Nesting.** The blank line that joins two blocks ends a block quote, so a block inside one
  can lose its `parent`. A picture stands in a paragraph of its own, so the block it was lifted
  from is not its parent there.
- **A list item whose `markdown` is its marker alone** does not hold the blocks after it. They
  are read as their `markdown` reads in the item's own container (outside the item, inside any
  item that holds it), the item's content indentation still before them, so their kinds, texts
  and number can change too: for example an indented code block or a raw HTML block keeps the
  extra columns in its text, blocks indented four columns or more become one code block, and a
  level-1 heading can become the `title`.
- **An image lifted from a table cell** is there twice: in the table's `markdown`, as written,
  and as its picture block.
- **A block after a list** that the body Markdown indents as far as an item's content is read
  as part of that item, as its `markdown` reads without that indentation, so its kind and text
  can change too: for example an indented code block becomes the paragraph, heading or list
  item its text reads as, and a raw HTML block loses its leading spaces. Two things bring it
  there: the body writes a list marker with no indentation before it and one space after it,
  so an item's content can start left of where the source's did; and a range that ended the
  list in the source is omitted (§3.4: an HTML comment, a link reference definition, a
  thematic break), so nothing is left between them.
- **A lazy continuation line** (CommonMark §5.1, §5.2: a paragraph's line that its containers'
  markers or indentation do not reach) is written indented and quoted as its block's other lines
  are, and is read so: for example as a list item under a list item, or as a setext underline
  that makes its paragraph a heading in a block quote.
- **A picture whose `image` is `null`** and whose `source_target` holds an unbalanced
  parenthesis (written in angle brackets or escaped in the source) is read as text, not as an
  image: its `markdown` writes the target without angle brackets.

Every image (`![…](…)`, inline or by reference) is a picture block of its own, wherever it
stands: in a paragraph, a heading or a table cell, inside a link or emphasis. It comes right
after the block it was lifted from (the paragraph's, the heading's or the table's), with that
block as `parent` (for a list item's first paragraph, the `list_item` block). A paragraph's or
heading's `text` and `markdown` leave the image out, and a link left with no content goes with
it (its target is not delivered). A table's `markdown` stays as written, and the text of its
`grid` cell leaves the image out. A paragraph or heading with no text besides its images has no
block of its own, and its pictures take its container as `parent` when that is delivered; a
list item whose first paragraph is such a paragraph is still a `list_item` block, with `text`
`""`. The body Markdown and the `text` of a raw HTML block are the source's own text: raw HTML
and link targets reach them as the author wrote them, so a reader renders them as untrusted
input (no raw HTML, no remote image loaded on its own).

*Markdown:* what each construct becomes (`markdown@1`). The file's first heading, when it is a
level-1 heading in no list item and no block quote, is the `title`; every other heading is a
`section_header`. A fenced or indented code block is `code`. A block of raw HTML that holds
anything besides comments and white space is a `text` block whose `text` and `markdown` are the
HTML as written, its comments included; one that holds only comments is omitted (§3.4). Inline
raw HTML stays in its block's `text` and `markdown` as written. Nothing interprets raw HTML, so
an HTML table is no table block and has no `grid`, and an HTML `<img>` is no picture block: the
mapper only finds it (`<img` in any letter case followed by white space, `/` or `>`, in the
block or inline raw HTML it delivers) to name its lines in a limitation (§3.5). A footnote
definition (`[^label]: …`) is a `text` block as written, never a link reference definition, and
a footnote reference stays in its paragraph as written. Syntax beyond CommonMark and tables
(task lists, strikethrough, footnotes, math, admonitions) is not interpreted: its characters
stay in `markdown` as written, and `text` is CommonMark's reading of them, so inside `$$…$$` an
emphasis marker (`*`, `_`) or a backslash escape is taken as Markdown syntax and is not in
`text`. A block quote is not delivered and is no `parent`. A list item with no first paragraph
(its marker is followed by another block, or by nothing) is a `list_item` block with `text`
`""`, whose `markdown` is the marker alone and whose locator is the marker's line. A block
inside a container loses that container's indentation and quote markers before it gets the
prefixes above; its own indentation stays, so an indented code block is still one.

The profile reads an attachment as an image when its media type, in its matching form
(admission spec §6.1 rule 2), is `image/png`, `image/jpeg`, `image/gif` (the first frame) or `image/webp`. A picture whose attachment has
another media type is not captured: its `image` is `null` and `source_target` holds its target
(the `image` row; document limitation `IMAGE_FORMAT_NOT_SUPPORTED`, §3.5).

| Kind | `markdown` |
|---|---|
| `list_item` | The source's list marker (`1.`, `-`, …), a space, and the item's first paragraph with its inline syntax |
| `code` | The source's opening fence with its info string (the language), the code as written, the closing fence; for an indented code block, its lines as written with their four columns of indentation. No code enrichment reads it |
| a table | The table as written in the source (its cells are in `grid` as well). `grid` splits the rows as GitHub Flavored Markdown's tables do: an unescaped `\|` ends a cell even inside a code span, a cell beyond the header row's number of columns is not in `grid`, and a row with fewer cells gets empty ones; `markdown` keeps the row as written |
| a picture | `![` + `alt` (nothing when the block has none) + `](` + `image`, or `source_target` when `image` is `null`, + `)` |
| any other | The block's Markdown as written in the source, inline syntax kept; a reference link is written with its target inline, so its link definition is omitted (§3.4) |

*PPTX:* the PPTX rules. The worker grounds each region: the text-layer characters it assigns
to the region (#338's grounding rules, from [#339's findings](https://github.com/davidlinnnn/data-ingestion/blob/prototype/339-pptx-grounding/docs/prototypes/pptx-grounding/FINDINGS.md) §2), without a list glyph
the native paragraph lacks (never an ASCII `-`), are compared with the PPTX's own text on that
slide: a run of one shape's whole paragraphs, a table cell, or a text a chart holds, whitespace
ignored. The comparison is with the PPTX, not with the model's reading, which would let a box
that cuts off one character pass as source text (#339). A text block is one of two kinds:

- **Grounded:** the characters are exactly such a native text, and `text` is them: the
  source's own characters. No enrichment targets it.
- **Model-read:** `text` is the model's reading, and an Enrichment item of the Processing
  Result with `origin` `reconstruction` targets the block and carries its status:
  `unverified` when the region has no text layer (a screenshot, a pasted image); `disputed` when
  its characters are not exactly a native text (status rule `v1` marks it from the method's
  contradiction; the method, its `item_id` and its reason code are #338's). A reader tells a
  model-read block by that enrichment. What a reader may do with model-read text is open until
  the PPTX profile is released (#338): the table rules of §3.3 bind only tables.

A picture's `native_text` entry follows the same rule, its status carried by an enrichment
that targets the entry's `ref`: a grounded entry's `text` is the native text; a `disputed`
entry's is its text-layer characters; an `unverified` entry's, for text the model reads where
the picture has no text layer, is the model's reading. A table cell follows the rule as well
(§3.3 Tables). This is the one exception to "native text" above and to §3.3's "no block's
`markdown` or `text` carries generated content": only a model-read block, entry or cell
carries the model's reading as text, and a model-read block's `markdown` carries it too.

A visible paragraph or table cell that no region claims (the model boxed nothing there) is
delivered as a grounded `text` block of its own at the end of its slide's blocks, before the
notes: `text` is the PPTX's paragraph or cell text (the native text the grounding compares
with, so the source's own characters, though not read from the text layer), its locator's
`bbox` the shape's frame, and `kind` `text` (the user's ruling of 2026-12-04 on paragraphs,
#337; cells and the `kind` follow it). Its place in the reading order is not the
slide's. So a region the model misses does not fail the Document; text that cannot be seen
(§6) is not delivered this way.

- **Speaker notes:** each non-empty paragraph of a slide's notes is a `notes` block after the
  slide's other blocks, with its `text` from the PPTX and `markdown` `""`, so the body Markdown
  holds no note. A note is what the presenter says, not what the slide shows: a reader does not
  quote it as the slide's content.
- **Diagrams:** a region the model takes for a figure (a flow diagram, an icon group) is one
  picture block whose image is the region's crop of the rendering; the text inside it is its
  `native_text`, and its directions, conditions and branches are in its Picture Interpretation
  (§3.3).
- **Charts:** a chart part of the PPTX (a category chart: bar, column, line, pie, area) is one
  picture block whose image is the region's crop of the rendering, followed by a table block
  with `grid` whose `parent` is the picture: the chart's values from the PPTX, a row per
  category and a column per series, the category names as row headers, the series names as
  column headers, the top-left cell `""`, and each value as the chart's cache holds it, without
  its number format (a 25 % point is `0.25`). The chart's title and axis titles are the
  picture's `native_text` entries. Other chart types (scatter, bubble, combined, multi-level
  categories) are #338's. A chart pasted as an image is a picture like any other.

| Kind | `markdown` |
|---|---|
| `title` | `# ` + text (the first shown slide's title) |
| `section_header` | `## ` + text (a later slide's title) |
| `list_item` | Two spaces per list level (the model's level, from 0), `- `, then text |
| a table | A Markdown table: a merged cell is written once, in its first row and column, and the cells it covers are empty |
| a picture | `![](` + the picture image's reference + `)` |
| `notes` | `""` |
| any other | text |

### 3.3 Enrichments

One entry per Enrichment item of the Processing Result, in its order (a Picture Interpretation
is one entry per output field: `item_id` `<item>/caption`, `/description`, `/figure_type`,
`/chart_values`).

| Field | Value |
|---|---|
| `item_id` | As in the Processing Result, unique in the revision |
| `method_ref` | `{id, version}` of the producing method |
| `scope` | `item` or `document` |
| `origin` | `reconstruction` or `interpretation` |
| `target_refs` | `[ref]` for an item: a block's ref, or the ref of a picture's `native_text` entry (a code or formula node docling placed inside a picture, such as a boxed prompt, stays the picture's native text and its reconstruction targets it there); `["#"]` (the whole document) for a document-scope result |
| `content` | The method's output, whole (never cut to a size, unlike the Processing Result's inline copy). An item whose method found no text to work on (outcome `no_text`, `status_reason` `NO_TEXT` under status rule `v1`), such as a Document Summary of a short document or Picture OCR of a picture without text, has `content` `""` |
| `status` | `unverified` or `disputed`, unchanged from processing; v1 assigns no `verified` (#84 D4, ADR-0011), and an accepted revision has no `failed` item (#57 B7, B9) |
| `status_reason` | The status rule's reason code, or `""` |

An item's signals (the Quality Check's judgement among them), the evidence files its method
registered (a table, formula or code crop) and its method's code digest are not in the content. The
Processing Result of `revision.request_id` keeps them, and the Quality Check reads a crop from
its item; a reader judges an item by its `status`.

**Supplement.** The enrichments whose target is a picture (Picture OCR and Picture
Interpretation) are that picture's supplement, keyed by `target_refs`. A picture whose `image`
is `null` has none. *Markdown:* an attachment image used more than once is one picture block
per use, all with the same `image` (Canonical contract Q20); attachments with the same sha256
are one image. Each of its entries (Picture OCR, each Picture Interpretation field) reads the
image alone, is made once, and names every use in `target_refs` ([Markdown Processing Profile](knowledge-platform-markdown-profile.md) §4). Generated content
(the description, chart values, OCR text inside a picture) is only there: no block's
`markdown` or `text` carries it. *PPTX* has one exception: a model-read block, `native_text`
entry or table cell carries the model's reading as its text, with the enrichment that marks it
(§3.2). A PPTX chart's grid table is not generated: its values are the PPTX's own.

**Picture Interpretation.** The `figure_type` entry's `content` is one of the values below,
with the same definitions for a PDF picture and a Markdown image; each method's prompt carries
these words unchanged (#391).

| Value | Definition |
|---|---|
| `chart` | data plotted against axes or a scale (bars, lines, points, areas, pie slices, a heat map), from which values can be read. |
| `map` | marks or values placed on the outline of a physical object or a place (a wafer, a floor plan, a geographic region), where the position on it is itself the content. |
| `diagram` | components, steps or concepts drawn as shapes joined by lines, arrows or nesting (a flowchart, an architecture or block diagram, a schematic). |
| `photo` | an image taken by a camera or a microscope. |
| `screenshot` | a capture of a software user interface or a terminal. |
| `table` | a grid of cells in rows and columns, pasted as an image with nothing around it. |
| `other` | anything else. |

The boundary rules the prompt gives the model with them:

- A heat map or matrix whose two axes are categories or numbers is a chart; values drawn on a
  wafer, a floor plan or a geographic outline are a map.
- A geographic distribution, also in a paper, is a map; a scatter plot on axes is a chart.
- A captured screen is a screenshot even when it shows a chart or a table.
- A microscope image with a scale bar, an information bar or marks laid over it is a photo.
- An image of only a legend, icons, a logo or a banner is other.
- An image that mixes several types takes the type of the part that carries its main content.
- chart_values is filled only for a chart; for a map it is [].

`figure_type` is an open set (§7): a value is added without a new schema version, and the
change that adds one lists it here with its definition (a test holds this table to both
methods' schemas). A reader treats a value it does not know as `other`; the description still
says what the picture shows. A reader takes plotted values from `chart_values` only when
`figure_type` is `chart`. For a `map` it is always `[]`: the method drops values a model gives
for a map. For the other types the prompt asks for `[]`, but nothing checks it. A `table`
picture has no grid and no `table-status` entry.

**Chart values.** The `chart_values` entry's `content` is a list of points, one per plotted value read, each
`{series, category, x, value, value_status}`:

| Field | Value |
|---|---|
| `series` | The point's data series: its legend entry or line label exactly as printed, with no panel, unit or note added; `null` for a single unnamed series |
| `category` | The point's position when the position axis (the one the marks are placed along) is not numeric, exactly as its tick labels are printed: names, times, dates, months, weekdays, quarters, numbers with a leading zero (`05`), numbers with a unit (`10 nm`, `5 s`). A point between two printed ticks carries its position in the same printed form (`01:00` between `00:00` and `02:00`). With several panels it is the panel title as printed, followed by that label when the axis is not numeric. `null` for a single panel whose position axis is numeric |
| `x` | The point's position when the position axis is numeric, that is when its tick labels are plain numbers (years such as `2021` included, also under bars): a JSON number, which may carry a fraction (`2021.0`); `null` otherwise |
| `value` | The reading on the other axis: a number, a string or `null`. For a stacked bar, a segment's value is the axis reading at its top edge (the running total), not the segment's own size |
| `value_status` | The model's reading of the value: `printed` (printed in the picture), `estimated` (read off the axis) or `unreadable` |

A reader finds a point's position from the point alone. When `x` is not null, the position is
`x`, and a `category` beside it is the panel title. Otherwise the position is `category`. That
is, `category` where the axis's tick labels are not plain numbers, `x` where they are. With
several panels and a non-numeric axis, `category` is the panel title and the tick label with
no separator promised, so a reader matches the whole string. A reader may meet a point with
both `null` (seen for a control-limit line): it has no position, and only its `series` names it. A reader treats
`""` in `series` or `category` as `null`. Neither the unit nor the axis titles are in a point.

The method checks the field types only. Which of `category` and `x` a point fills, and whether
`value_status` agrees with `value`, is the model's reading. `docs/validation/400` measured the
placement, matching labels after normalising width, whitespace and case, and `x` to the
nearest printed position.

**Tables.** The `table-status` entry of a table carries `content` `{grid}`: the native grid
`{num_rows, num_cols, cells: [{row, col, row_span, col_span, text, column_header,
row_header}]}`, with `row` and `col` counted from 0 (docling's offsets). The table's own
rendering is its block's `markdown`, without the caption, which is its own block: for a PDF,
HTML when a cell spans; *PPTX:* a Markdown table, whose spans are in the `grid` only (§3.2). Its `status` is the table's own state; every
table is delivered with it, whatever its accuracy (#84 U2). The mapper adds no field beyond
the grid, such as a model, metric or value association. A table with `grid` in its block
(§3.2) has no `table-status` entry and no status: its cells are the source's own, cut at the
author's own cell marks and rebuilt by no method, so a reader uses them as it uses the source's
text, and the rules below do not bind it (ruled 2026-12-03).

*PPTX:* a table the model reads from the rendering is a table block without `grid`, with a
`table-status` entry: `grid` is the model's structure, each cell's text grounded where the text
layer allows (§3.2). Its status is
`disputed` when a cell's text-layer characters are not exactly a native string (§3.2), otherwise
`unverified`. The rules below bind it as they bind a PDF table. A chart's values are a table
with `grid` (§3.2).

**Reading a table** (#295; the user's rule of 2026-12-01, kept on 2026-12-03 after
[#298's numbers](../validation/298/README.md) for module digest `f2d4239c`: of 97 judged
`unverified` tables, 13 are wrong when each row is read left to right as one record, and 21
when each cell must hold one value under its own header). A reader checks a table's status
before it uses the table's values (a cell's text or the table's `markdown`):

| Status | A reader |
|---|---|
| `disputed` | Shows none of its values, nor anything derived from them: no quote, and no model answer generated from them. It may match and rank on them, in a search index or an embedding (ruled 2026-12-03), and may say the table exists and point to it by its `ref` and locators |
| `unverified` | Quotes its values only together with the status and the table's `ref`: whoever reads the quote (a search result, a citation, a Wiki sentence) gets both with it (canonical consumption DR E1) |

Under either status, a reader draws no comparison or conclusion from a table's values (which
method scores higher, a trend, a ranking): that waits for `verified`, which v1 does not assign.
Its conditions are #83's, and assigning it is a new schema version (§7).

The numbers above hold for the method versions they measured. After `paper-pdf@1` is
released, a change to how tables are read or how their status is assigned (a docling table
setting, a VLM table path, the Quality Check's version or threshold) is a new method version
(ADR-0010). A Processing Profile that uses it is released only after
[#82's protocol](../validation/82/criteria.md) has measured it again, as #298 measured
`do_cell_matching=False`. This holds for the PPTX profile's table reading too; its measurement
is #338's. #203's recheck of the thresholds on the company models (ADR-0011)
is #153's calibration, not this measurement; a new Quality Check version it yields is measured
this way before release. A profile without the Quality Check (ADR-0011's exit from an outage)
reads tables as before and needs no new measurement; it delivers every table `unverified`,
including those #298 found failing as `disputed`, and whether the reader rules suffice for that
profile is #83's question.

**Document Summary.** `content` is `{overview: [{text, evidence: [{section_id}]}],
overview_text, sections: [{section_id, heading, sentences: [{text}], merged?: [{section_id}]}]}`.
A `section_id` is the block ref of the section's heading, or `#/body` for the text before the
first heading. An overview sentence's evidence is the sections that the statements it cites come
from (through any condensing step, which the method takes when a document has many section
sentences); a section sentence's evidence is its own section (with the sections in its `merged`,
below). This is the method's own shape (`document-summary@3`), delivered unchanged: every
sentence has its evidence.

The overview is what a reader of the summary reads first; the section summaries stay for a reader
that needs one section. The method asks that the overview's sentences, read in order, summarize the
document as connected text that stands alone for a reader who has not seen the document, like an
abstract or an introduction (#401), each sentence readable without the one before it (#383); the
request no longer follows a paper's fixed structure (#383). The method asks for a first sentence
that says only what the document is about, its subject, without a list of what it covers, and for
the sentences after it to give the document's key rules, steps, findings or figures. It asks that
a kind of document, a purpose, an audience or a product be named only where the title or the
statements the overview is written from name it; when the statements are condensed first, the
overview's condensing step asks the same of the condensed sentences and does not judge the kind of
document (#355). No type is delivered. Every overview sentence, the
first included, is judged as the paragraph and list at the end of this section say, and it may be
rewritten or dropped. If the first is dropped (unsupported after repair, or citing no statement),
the method writes a second opening, one more sentence on the document's subject from the same
statements, and judges it the same way. If the second opening is kept, it is the first entry of
`overview`. If it is dropped too, or its answer is refused, or still invalid or empty after the
stage's resend, `overview` starts with the next kept sentence; the guide's request falls back the
same way, to the reduce without a guide. No answer from the model service (`SERVICE_UNAVAILABLE`,
the overview's deadline included) to the guide or the second opening is a transient failure, as
for the method's other requests: the summary's outcome is SERVICE_UNAVAILABLE and is never
registered, so the request fails retryable and a rerun asks again, and no `success` outcome is
stored without the guide or the second opening because of an outage. So `overview[0]`
is not guaranteed to be a sentence on the subject. The content does not say which of these cases
happened, though the second opening, and the first sentence it replaces, count in the item's
signals (`rewritten`, `dropped`, kept in the Processing Result) like any overview sentence. The first sentence is sometimes
rewritten to cut or fix a clause the text does not support, a known case: on #401's 40 validation
documents with the DEV model, 3 first sentences were rewritten, all in the 24 documents seen before
the wording was frozen and none in the 16 held out, and none dropped ([#401's validation](../validation/401/README.md); measured before #355 changed
the condensing request, a change that has not been measured). Whether a
large document's overview is split into paragraphs waits for #375's measurement of large
overviews; today it is one. The method never sends a model request larger than its per-request
bound (an estimate of 20,000 tokens, #441), and each condensing (the overview's, a split section's)
runs at most one level (one pass over all the statements of the level before) more than the plan
counts for it; the plan counts each statement at an average sentence's size, and the extra level
allows for statements longer than that. A document that would need a larger model request (a very
long heading or title, or many headings in one chunk), or more levels, gets no summary and so no
Canonical content: the summary fails with reason `REQUEST_SIZE_EXCEEDED` (or with the reason of
another of its requests that failed first), for any of its requests, the guide and the second
opening included (they do not fall back for it). Unlike `SERVICE_UNAVAILABLE` the outcome is
registered, so once every chunk has been answered the request fails `ENRICHMENT_INCOMPLETE`,
category `method`, not retryable, and a rerun of the profile version fails the same way. The
Source sees only that: `ENRICHMENT_INCOMPLETE` with the fixed platform message; the platform owner
reads `REQUEST_SIZE_EXCEEDED` in the item's outcome record and in its `item_outcomes` count. The way out is a document within the bound or a new
method version.
`overview_text` is that text as one string, for a reader that does not join the sentences
itself; the method builds it from the delivered sentences, and no model writes it. It is the
`text` of each `overview` entry, in order, each but the last followed by:

- nothing, when the entry's last character (code point) is in one of the ranges U+3000–U+303F,
  U+3040–U+30FF, U+3400–U+4DBF, U+4E00–U+9FFF, U+F900–U+FAFF or U+FF00–U+FFEF (CJK punctuation,
  kana, ideographs, full-width and half-width forms);
- otherwise one space (U+0020), an empty `text` included.

Only that last character decides, whatever the next sentence starts with, and nothing is trimmed.
An empty `overview` has `overview_text` `""`; the overview is empty when every overview sentence
was left out, while the sections may still have sentences. So `["Pumps fail.", "Valves leak."]` gives
`"Pumps fail. Valves leak."`, `["變更須經簽核。", "QA approves."]` gives `"變更須經簽核。QA approves."`,
and `["QA approves.", "變更須經簽核。"]` gives `"QA approves. 變更須經簽核。"`.

A section with text but too short for sentences of its own (under the method's minimum size)
is summarized with the section of its nearest enclosing heading, the nearest earlier heading
of a lower level (#373). That section's text is then its own followed by the merged sections'
text, in reading order and each under its heading; when the whole is still under the minimum
it is merged in turn into that section's own nearest enclosing heading, and with no such
heading it stays one section without sentences. The section's entry lists every section merged
into it in `merged`, so its sentences, and an overview sentence whose evidence names it, rest
on its own text and that of the sections in `merged`. An overview sentence's evidence never
names a merged section itself. Each merged section is still listed, in reading order, with
`sentences` `[]` and no `merged`. `merged` is present only on a section that has sections
merged into it. A heading's level is the parsed document's: a Markdown heading's `#` count
(setext: 1 for `=`, 2 for `-`), the level-1 `title` included; docling's layout model gives
every PDF heading the same level, so no PDF section is merged. Nor is a section with no
enclosing heading, such as a short section at a Markdown file's top level or the `#/body`
section. A section whose nearest enclosing heading the method does not summarize (a reference
list, acknowledgements) is not merged, into that section or past it, and keeps no sentences.

Every published sentence was judged supported by a model against the evidence described below
(and the document's title, whose names a sentence may use), and a sentence judged unsupported
was rewritten once or left out (#371). The judgement does not change the item's `status`. Some
sentences are written from statements rather than from text: the section sentences, or the
method's unpublished intermediate sentences. Every such statement was judged the same way before
it was used, against the inputs it cites of the request that wrote it, so each chain of
judgements ends at the document's text. Sizes are the method's own estimate of tokens, and the
chunk and the full-text limit below are the method's constants.

- A section sentence was judged against its section's text, which for a section with `merged`
  includes the merged sections' text. A section larger than a chunk is cut
  at paragraph boundaries into parts of at most a chunk (a paragraph larger than a chunk is cut
  first). When the section has no more parts than its planned number of sentences, each sentence
  was written from one part and judged against that part's text. Otherwise each part first wrote
  statements, judged against that part's text and not published, and the section's sentences
  were written from them (through the same condensing step when a section has many parts); each
  was judged against the text of the parts its statements come from when that text fits the
  full-text limit, otherwise against the statements it cites: part statements, or condensed
  statements, each judged against the statements it cites. It is still one section, and its
  sentences' evidence is still the section.
- An overview sentence was judged against the text of the sections in its evidence (for a
  section with `merged`, including theirs) when that text fits the full-text limit. Otherwise it was judged against the statements it cites: section
  sentences (judged as above), or condensed statements, each judged against the statements it
  cites. A document need not be large to take this path: it is taken whenever the cited sections
  together exceed the limit.

Left in the Processing Result only (it is not in the content): each item's outcome record
key, its input keys, `provider_artifact_ref` (the raw provider output) and `reused`. They are full
object keys, and a reader of the content has no use for the raw output that the content's
own fields do not already give.

### 3.4 Omitted source content

No native text is omitted and none delivered twice (#84 U1), except what is listed in `omitted`
with its reason. An entry is `{ref, reason}` for a node, or `{ref: null, reason, locators}` for
a source range that is no node (`locators` as in §3.2, at least one). `reason` is an open set
(§7): a reason added later is not a new schema version.

- PDF: every native node of the docling document (texts, tables, pictures, key-value items and
  form items) is delivered exactly once, as a block or as a picture's `native_text`.
- *Markdown:* every non-blank line of the `main` file is inside the `locators` of a delivered
  block or of an `omitted` range. A line that holds nothing but block quote markers (`>`) and
  white space counts as blank, white space being every character Python's `str.isspace()`
  accepts (space and tab, and U+00A0, U+3000, U+2028, U+0085 and the others). Such a line is no
  block of its own unless the parser reads it as a line of a code block, an HTML block or a
  table (it counts only space and tab as blank); a block's `text` keeps any white space between
  its first and last non-blank line. A file whose first line is three dashes or more (trailing
  spaces or tabs allowed) is read as front matter from that line to the next line of as many
  dashes or more (after at most three spaces) or of `...` (at the line's start), trailing spaces
  or tabs allowed, both included; without such a line it has none. So a file that opens with a
  line of dashes meant as a divider omits what follows it up to that line. Only the file's first
  line opens front matter: `---` that starts a list item's or a block quote's content, or
  `--- x`, is not front matter.
- *PPTX:* every text a shown slide carries is delivered, as §6's `COVERAGE` defines; a hidden
  slide is one range. Left out with no entry: text no one can see (§6), text the slide master or
  layout draws other than furniture, a chart's own texts outside its title and grid, and a
  picture's alternative text; and a text may be delivered twice (§6 gives up both checks).

| `reason` | Entry | What | Why |
|---|---|---|---|
| `FURNITURE` | node | Nodes on docling's furniture layer: page headers, page footers, page numbers. *PPTX:* a region the model labels page header, page footer or page number whose text the slide master or layout draws, or a date, footer or slide-number placeholder (`dt`, `ftr`, `sldNum`) of the slide itself; a placeholder no region covers is listed nowhere, since `COVERAGE` does not count it | Repeated page furniture, not body content |
| `FRONT_MATTER` | range | *Markdown:* the YAML front matter; `markdown@1` does not deliver it | Metadata of the file, not body content |
| `HTML_COMMENT` | range | *Markdown:* an HTML comment block | Not rendered; not body content |
| `LINK_DEFINITION` | range | *Markdown:* a link reference definition | Its target is delivered in each link that uses it (§3.2) |
| `THEMATIC_BREAK` | range | *Markdown:* a thematic break (CommonMark §4.1), such as `---` alone on a line: `{ref: null, reason: "THEMATIC_BREAK", locators: [{kind: "markdown", line_start, line_end}]}` | A dividing line; it has no text |
| `HIDDEN_SLIDE` | range | *PPTX:* a hidden slide, `{ref: null, reason: "HIDDEN_SLIDE", locators: [{kind: "pptx", slide}]}`: nothing of it is delivered, its notes neither | The author hid it from the show |

In a PDF, anything else fails the request `CANONICAL_INVALID` rather than be delivered short
(§6), none of it seen in the 21-paper corpus: a node on another docling layer (`background`,
`invisible`, `notes`) fails `COVERAGE`; a key-value or form item in the body, which v1 does not
map, fails `COVERAGE` while the mapper builds; an Enrichment item on a furniture node fails
`REFERENCE_UNRESOLVED`.

### 3.5 Limitations

`limitations` holds facts of this document only, each `{code, scope, detail}` with `scope`
`document`. `scope` has no other value today; it stays, as an open set, so that another kind
can be added without a new schema version (§7).

- A fact of this document, such as `NO_TEXT_LAYER_PAGES` with the page list in
  `detail`. *Markdown* (`markdown@1`), one entry per code, whose `detail` is `lines ` and the
  line numbers in ascending order joined by `, ` (`lines 12, 40`):
  `HTML_IMAGE_NOT_CAPTURED` (an HTML `<img>`, which is no picture block),
  `REMOTE_IMAGE_NOT_CAPTURED` (a picture whose target is a URL) and
  `IMAGE_FORMAT_NOT_SUPPORTED` (a picture whose attachment is in a format the profile does
  not read, §3.2).

**Method-level limitations are not in the content** (the 2026-12-09 ruling, #516). What a
Processing Profile version's methods can get wrong holds for every document of that version
and is no evidence that one document shows the defect, so it is stated here once, by the
version in `processing.profile`, and copied into no content and no profile file:

| Processing Profile | Name | What the methods can get wrong |
|---|---|---|
| `paper-pdf@1` | `READING_ORDER_DEFECTS` | Reading order can be wrong on some layouts, such as the first page of CVPR-style papers or author order |
| `paper-pdf@1` | `CAPTION_INTERRUPTS_BODY` | A figure or table caption can be placed inside a body paragraph |
| `paper-pdf@1` | `INLINE_MATH_NOT_RECONSTRUCTED` | Math inside body paragraphs keeps the text layer's characters; it is not rebuilt as LaTeX, so sub- and superscripts can be flattened |
| `paper-pdf@1` | `INLINE_CODE_NOT_RECONSTRUCTED` | Short code inside body paragraphs keeps the text layer's characters; only code blocks are rebuilt |
| `paper-pdf@1` | `TEXT_FIGURE_READ_AS_BODY` | A figure made mostly of text, such as a boxed prompt template, can be delivered as body blocks with no picture block: its lines become paragraphs, headings and list items, so a heading inside it (a template's `## Guidelines`) reads as a section of the document, in the body Markdown and to the Document Summary, which opens a section at every heading (§3.3). Such a figure has no picture image and no supplement (§3.3). A similar figure in the same document can be a picture block |
| `paper-pdf@1` | `CAPTION_READ_AS_TEXT` | A figure or table caption can be a block of its own whose `kind` is `text`, not `caption`, so a reader that looks for captions by `kind` does not find it, and the Document Summary, which reads only body text and headings ([processing workflow v2](knowledge-platform-processing-workflow-v2.md) Q6), takes it as text of the section it falls in |
| `markdown@1` | `EXTENDED_SYNTAX_NOT_INTERPRETED` | Only CommonMark, tables and the extent of front matter are read; other syntax (task lists, strikethrough, footnotes, math, admonitions) is delivered as written (§3.2) |
| `markdown@1` | `HTML_NOT_INTERPRETED` | A raw HTML block other than a comment, an HTML table included, is delivered as written in a text block and not interpreted (§3.2) |
| the PPTX profile (no version named yet; the row takes its name when #338 builds it) | `IMAGE_TEXT_MODEL_READ` | Text inside an image with no text layer, such as a screenshot, is the model's reading |

The first two are #84's position-class defects: the text is complete, its place can be wrong.
`TEXT_FIGURE_READ_AS_BODY` and `CAPTION_READ_AS_TEXT` are kind-class defects (#620): the text
is complete and delivered once (§3.4), but in blocks of the wrong kind (a figure's text in body
blocks where a picture block should be, a caption in a `text` block). A PDF block's `kind` is
docling's label for the node (§3.2): the layout model's label stands, except that the parse
method relabels a formula that is one identifier as `text` (#212) and the lines of a listing as
`code` (#210), and nothing relabels a node as a picture or a caption. `role_uncertain` does not
mark these blocks: in a PDF it is `true` only for a node whose `text` came from `orig` (§3.2). Both were
seen on one paper of the validation corpus in one trial (2026-12-14); how often they occur in
`paper-pdf@1` is not measured.
A change that adds a method-level limitation, or a new profile version, updates this table.

## 4. References and the artifact manifest

A reference names an artifact inside the revision. The content is fixed once accepted, so
a reference holds nothing that a later bucket, tenant layout or copy would change (#57
scopes 3, 4 and 6):

- It is the artifact's object key without `documents/{document_uid}/items/`: the item's
  64-hex reuse key, then the file's path inside the item, e.g.
  `3a12…52bf/pages/382c…41ea4.png`. *Markdown:* the parse stage registers each attachment an
  image uses as an item, as a PDF's picture crops are, so an attachment image has a reference
  like any other; its path inside the item matches the pattern below and keeps the attachment's
  format in its extension: `attachments/{sha256}.{ext}`, the attachment's sha256 and the
  extension of its media type (`png`, `jpg`, `gif`, `webp`); an attachment's own name may hold
  characters the pattern refuses.
- No bucket, no `documents/` prefix, no scheme or host. It matches
  `^[0-9a-f]{64}(/[A-Za-z0-9_-][A-Za-z0-9._-]*)+$`, so it fits one or more URL path segments
  without escaping and has no `.` or `..` segment.
- The platform resolves it from the revision record, the reference and the deployment's
  storage settings alone: `documents/{document_uid}/items/{reference}` in the bucket the
  deployment names, with `document_uid` the revision record's (`canonical_revision.document_uid`,
  the content's `revision.document_uid`).

`artifacts` is the manifest, one entry per referenced artifact, sorted by `ref`:

| Field | Value |
|---|---|
| `ref` | The reference |
| `kind` | `page_image` or `picture_image` (a Markdown attachment image too) |
| `media_type` | By the file extension, in any case: `image/png` for `.png`, `image/jpeg` for `.jpg` and `.jpeg`, `image/gif` for `.gif`, `image/webp` for `.webp`, `application/json` for `.json`, otherwise `application/octet-stream`. An SVG stays `application/octet-stream`: served inline it can run script |
| `sha256` | Lowercase hex of the stored object |
| `size` | Its size in bytes |

Everything a reader is to see is in the manifest: every page image and every picture image.
An evidence file a method registers (a table, formula or code crop) stays under its item for the
Quality Check and is on no manifest, so the read endpoints do not serve it. Elsewhere the content uses references only, except
the source's own targets (*Markdown:* `source_target` and link targets in `markdown`), which
name nothing the platform holds. The read
endpoints (#268, #472, admission spec §5.9) serve exactly the manifest's artifacts of a revision.

## 5. The candidate

`{"ref", "sha256", "size"}` (admission spec §7.3): `ref` is the content object's key without
the bucket; `sha256` and `size` are the stored object's. It goes in the last successful report
(`finalize`, `succeeded`) as the thirteenth field `candidate`, and in the workflow result next
to `"outcome": "complete"`, where the reconciler reads it when a report was lost. Reports
other than that one leave the field out.

Deployment order: the `api` that takes `candidate` (#251) is deployed before a worker that
sends it; the other way round, the `api` answers every last report `400` and the reconciler
ends each request with no candidate (admission spec §13). The adoption gate's test workflow
passes only with a well-formed `candidate` in its result (admission spec §3, #261).

## 6. Validation

The whole candidate is validated, never a fragment (Canonical contract §5). Each check reads
the content, the source (for a PDF, the docling document) and the stored objects, not the
mapper's own intermediate values. `SCHEMA` and the three `REFERENCE_*` checks read the content
alone and are the same for every source format; `COVERAGE` and `ARTIFACT` depend on the format.
Their *Markdown* parts are built with the Markdown mapper (#346), their *PPTX* parts with the
PPTX mapper (#338). The checks share with the
mapper only the rules they hold it to (the `orig` rule and the omission rules of §3.4), so a
defect in one of those is not caught here.

| Check | Passes when | On failure |
|---|---|---|
| `SCHEMA` | The content has exactly the fields of §3 with their types and values: `schema` is `canonical-content/v1`, every `status` is `unverified` or `disputed`, every locator's `kind` is one §3.2 lists with exactly its fields, every `omitted` `reason` is one §3.4 lists, on the entry (node or range) its row gives, a picture's `image` is `null` only with a `source_target`, every `bbox` is exactly `{l, t, r, b}` with `t` not below `b`; a `table-status` and a Document Summary `content` has exactly its §3.3 fields, or is `""` (no text) (other methods' `content` is their own); a Document Summary's `overview_text` is its `overview` joined by §3.3's rule | `CANONICAL_INVALID` |
| `REFERENCE_FORM` | Every reference (page `image`, picture `image` when not `null`, manifest `ref`) matches §4's pattern | `CANONICAL_INVALID` |
| `REFERENCE_UNLISTED` | Every reference used outside the manifest is in it, and every manifest entry is used | `CANONICAL_INVALID` |
| `REFERENCE_UNRESOLVED` | Every `target_refs` entry is a block ref, a picture's `native_text` ref or `#`; every summary `section_id` is a block ref or `#/body`; each section a summary section lists in `merged` is another section listed in that summary, with no sentences and no `merged`, and is listed in no other `merged`; block refs are unique; every `parent` is the ref of an earlier block; every table block without `grid` and every picture block with an `image` is the target of at least one enrichment, so its status or supplement can be found; no `table-status` entry targets a table with `grid`, and no enrichment a picture whose `image` is `null` | `CANONICAL_INVALID` |
| `COVERAGE` | PDF: every text, table and picture node of the assembly document is delivered once or listed in `omitted` under a rule of §3.4, and not both; each delivered text equals the node's `text`, or its `orig` when `text` is empty (#84 U1). *Markdown:* every non-blank line of the `main` file (§3.4 says which lines count as blank; the parser reads blank the same way, so a blank line needs no locator and every other line has one) is inside the `locators` of a delivered block or an `omitted` range, and each range's lines have its reason's form (front matter from line 1, from a `---` line to a `---` or `...` line, an HTML comment, a link reference definition, a thematic break: the line taken by itself, once its containers' markers and indentation are removed, has CommonMark §4.1's form, such as `---`). It reads the source file, not the parser's output, so a parser that drops a block fails it. *PPTX:* it reads the PPTX, not the model's output. For each shown slide, every non-empty paragraph of its shape tree (groups expanded) and every non-empty table cell, whitespace (Unicode `\s`) ignored, equals a string delivered on that slide, by the delivered item's own `pptx` locator (a cell of a `grid` or of a `table-status` grid, a picture's `native_text` entry, a block's `text`), or is one of the paragraphs of a block whose `text` is exactly a run of one shape's whole paragraphs. A substring does not count (`通過` is in `未通過`). Not counted: a paragraph of a `dt`, `ftr` or `sldNum` placeholder (§3.4), and text that cannot be seen: a shape wholly off the slide, or wholly under a later shape with a solid fill (the geometry of groups, rotation and transparency is #338's). List glyphs get no exception (§3.2). A slide with a block or `native_text` entry that a `reconstruction` enrichment marks `disputed`, or a table whose `table-status` is `disputed`, passes these text rules, since it declares its disagreement. The non-empty paragraphs of a slide's notes and that slide's `notes` blocks are the same strings, one block each. No block, entry or note has a `pptx` locator on a hidden slide, the `HIDDEN_SLIDE` ranges name exactly the hidden slides, one each, and `pages` is exactly the shown slides | `CANONICAL_INVALID` |
| `ARTIFACT` | Every manifest entry's object exists with that sha256 and size; for a page or picture image, that sha256 is also the one its group or the assembly declared; *Markdown:* for an attachment image, the sha256 of one of the request's `attachment` files in `source_files` (they carry no path, so the check cannot name which). *PPTX:* for a slide rendering or a region's crop, the sha256 the worker declared when it registered the image (#338) | `ARTIFACT_MISMATCH` |

The Markdown `COVERAGE` gives up three things the PDF one has: a delivered text is not compared
with its source, a locator wider than its block passes, so a line delivered only in part is not
caught, and a line delivered twice is not caught (an image shares a line with the block it was
lifted from, and a `list_item` with no first paragraph may share its marker's line with the block
after the marker).
Nor is a setext heading's underline told from a thematic break: `---` right under a text line has
the form when the line is taken by itself, so a mapper that reads a setext heading as a paragraph
and a `THEMATIC_BREAK` range passes. The Markdown mapper's own tests hold these (#346), and the
`markdown` of the blocks whose re-parse §3.2 lets differ, which the re-parse alone cannot hold.

The PPTX `COVERAGE` gives up: whether a string sits in the right block (text bled from an
overlapping box is caught only when it makes a string no native one); a unit delivered twice;
text outside the slides' shape trees (master and layout text, a chart's own texts, a
picture's alternative text, SmartArt's text in its diagram part); a chart's values in its grid
table; and, on a slide with a `disputed` item, its other units. The PPTX mapper's own tests
hold those (#338).

The mapper has no other output, so the Processing Result's own checks (outcome record digests,
the completeness rule) are not repeated here.

A failure ends the request `failed`, with an error block of domain `kp-canonicalization`,
`metadata.cause` `platform`, `metadata.check` naming the check and `metadata.detail` the first
offending location or reference (at most 200 characters; it reaches the Source with the
error block, admission spec §5.5):

- `CANONICAL_INVALID`: category `method`, **not retryable**. The inputs are registered and
  reused, so a rerun of the same Processing Profile version fails the same way ([#57
  M3](https://github.com/davidlinnnn/data-ingestion/issues/81#issuecomment-7080528720)). The exit is a fixed mapper in a new version.
- `ARTIFACT_MISMATCH`: category `integrity`, **retryable**, like `OUTCOME_RECORD_MISSING`.
  #81's text and M3's table call every validation failure not retryable; M3 defines not
  retryable as "a rerun of the same version is sure to fail alike", which a missing or changed
  stored object is not, and the same correction made `integrity` failures retryable. A
  repaired store passes on a rerun. Until then the scan reruns the request with backoff and
  `kp_admission_reruns_retrying` counts it after five failures in a row (admission spec §9);
  the pilot keeps no second copy of an artifact (Canonical persistence §7.1), so what an
  operator does with one that cannot be restored is #78's.

Neither writes the content object, hands over a candidate or leaves a `complete` result. Both
count in `kp_canonicalization_document_outcomes{reason}`.

## 7. Schema version

`schema` is `canonical-content/v1`. A change that a reader of v1 cannot read (a field removed,
renamed or given another meaning) is a new schema version, rolled out by expand and contract
(#55 D3): readers learn v2 before any writer produces it, and v1 content stays readable. A
field added that a v1 reader may ignore is not a new version, so a reader ignores keys it does
not know (§6's `SCHEMA` holds the writer to §3, not the reader). A new value in a closed set
(`status`, an artifact `kind`: `page_image`, `picture_image`) is a new version; only these two are closed. `locators[].kind`
and `omitted[].reason` are open sets that a new value is added to without a new version: the
change that adds it lists it in §3.2 or §3.4, and `SCHEMA` holds the writer to the values
listed. `locators[].kind`: a reader skips a locator whose kind it does not know (a video time
range). `limitations[].scope` and `code` are open the same way (§3.5, #516): a reader keeps an
entry whose scope or code it does not know, without failing. Picture Interpretation's `figure_type` (§3.3) is open the same way, except
that the method's own schema, not `SCHEMA`, holds the writer to the values listed: a reader
treats a value it does not know as `other` (#391). A block's `kind` is not closed either, and
`SCHEMA` holds it to no list. The `pptx` locator, the `notes` block kind (§3.2) and the `HIDDEN_SLIDE` reason (§3.4, a range) were added
this way (#337), and so was the `THEMATIC_BREAK` reason (§3.4, a range; #342). `omitted[].reason`
(the 2026-12-02 ruling, #316): a reader that reads
`omitted` keeps an entry whose reason it does not know, neither failing nor dropping it, as
source content left out for a reason it cannot name; the change that adds a reason also says
whether its entry is a node or a range. An enrichment's `content` is its method's
(`method_ref`), except the two shapes §3.3 fixes, which change only with a new schema version.
The Document Summary's `merged` (#373) and `overview_text` (#383) were added before any
Processing Profile was released, so no delivered content lacks them. Likewise #516 removed, before any release, the `profile` value of a limitation's `scope` and
every entry that had it (§3.5), and #512 removed,
before any release, `bbox.coord_origin` and `bbox.unit`, `table-status`'s `html`,
`method_ref.digest`, `processing.methods[].module_digest`, `processing.runtime_identity`, an
enrichment's `evidence_refs` and `signals`, and the `evidence` artifact kind, so no delivered
content has them.

Nothing checks today that the downstream readers support a schema before a version producing
it is adopted ([#57 L11](https://github.com/davidlinnnn/data-ingestion/issues/81#issuecomment-7080528720)). The rule binds from the first schema change; that change adds the
check.

## 8. The mapper's version

The mapper, the validation of §6 and the completeness rule (#57 B7, B9) are the method package
`canonical-mapping` (`src/kp_canonicalization/methods/canonical_mapping/`), listed by the
Processing Profile like any method (`canonical-mapping@1` in `paper-pdf@1`). It has no
inventory items, as `docling-parse` has none. Two files outside it also decide the content:
`stages/finalize.py` assembles the mapper's input and gathers what the completeness rule
judges, and `status_rules/` sets each item's status. `scripts/check-method-versions` counts
both as part of the package ([#57 M2](https://github.com/davidlinnnn/data-ingestion/issues/81#issuecomment-7080528720)), and holds the package as it holds every method
(ADR-0010): once a profile is released, a change to it without a higher `VERSION` fails CI, a
higher `VERSION` needs a new profile file (the released one cannot load it), and a release
branch takes no change to it. Its `module_digest` is in the Processing Result's
`profile.methods`; the content's `processing.methods` names its id and version.

*Markdown:* the mapper and the Markdown parts of §6 are the method package `markdown-mapping`
(`src/kp_canonicalization/methods/markdown_mapping/`), which runs `canonical-mapping`'s
`check_content`, so `markdown@1` lists both. The files outside it that decide the content are
`stages/markdown_finalize.py`, which assembles its input and gathers what the completeness
rule judges (it calls `canonical-mapping`'s), and `status_rules/`; the profile names them in
`feeds_mapper`, which `scripts/check-method-versions` reads. The parse record the mapper reads
is decided by the method package `markdown-parse`, whose `module_digest` is in that record's
reuse key (#440), apart from its images' `ref`, which the stage names after each attachment's
sha256 and format. The rule binds from the release of `markdown@1` (#355).

So once a profile is released, two revisions mapped differently do not share its version,
with one residue that ADR-0010 keeps out of a method's identity: in a profile that uses
docling, the installed docling-core, whose Markdown and HTML export a table block uses; in
`markdown@1`, the same docling-core, whose export gives the Document Summary's input.
The Processing Result's `runtime_identity` names the docling-slim version in such a profile
only, and never docling-core's; the content carries neither (§3.1).

The rule binds from the release of `paper-pdf@1` (the merge of #186, after which the check
counts that profile as released); until then `@1` changes in place (the 2026-11-11 ruling).
