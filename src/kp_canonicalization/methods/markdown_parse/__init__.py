"""markdown-parse: the parse method of the Markdown Processing Profile (#345). Pure functions, no
inventory item, no I/O: everything that decides the parse stage's record (#440). Its parser is
markdown-it-py 4.3.0 (`commonmark` preset, `table` rule) with mdit-py-plugins 0.7.0's front matter,
as the Markdown profile design §2 fixes; the profile names both in its `components`.

    parse(main) -> parsed document          below; raises NESTING_LIMIT_EXCEEDED
    match(document, main_path, attachments) the pictures' attachments and the document
                                            limitations; raises ATTACHMENT_MISSING
    record(...) -> (parse.json, summary-input.json)   the stage's record (stages.markdown)
    summary_document(document)              the Document Summary's input

The parsed document (`parse`'s return value, plain JSON data):

    schema            "markdown-parsed-document/v1"
    blocks            the content's blocks in content order (content spec §3.2), each a dict:
        ref           "#/texts/<n>", "#/tables/<n>" or "#/pictures/<n>", numbered in order
        kind          "title", "section_header", "text", "list_item", "code", "table", "picture"
        locators      [{kind: "markdown", line_start, line_end}], lines from 1, both included,
                      one entry per run of the block's own lines
        parent        only when the block is inside a delivered block: that block's ref
        text          text nodes only (§3.2 `text`)
        markdown      text nodes and tables: the block's `markdown` (§3.2 "Markdown by kind")
        grid          tables only: {num_rows, num_cols, cells: [{row, col, row_span, col_span,
                      text, column_header, row_header}]}
        alt, title    pictures, only when the source gives them
        source_target pictures: the destination as §3.2's `source_target` defines it
        prefix        pictures: its containers' prefix; the picture's `markdown` is this prefix
                      before each line of "![" + alt + "](" + image or source_target + ")"
    omitted           [{ref: None, reason, locators}] in line order (§3.4): FRONT_MATTER,
                      HTML_COMMENT, LINK_DEFINITION, THEMATIC_BREAK
    html_image_lines  ascending lines that hold an HTML <img> in delivered raw HTML (§3.5)
    heading_levels    {ref: level} of each title and section_header block, 1 to 6 for h1 to h6
                      (setext: 1 for "=", 2 for "-"); outside the blocks, which keep §3.2's
                      fields, for the summary's input (#373)

Every non-blank line of `main` is inside the locators of a block or an omitted range (§3.4).
`main` must be UTF-8 (a leading BOM allowed); prepare rejects anything else before parse runs.
A block more than NESTING_LIMIT containers (block quotes and list items) deep fails the request
NESTING_LIMIT_EXCEEDED (source, source, not retryable, metadata limit, line): the parser would
skip it.
"""

import re
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote

from docling_core.types.doc.document import DoclingDocument
from docling_core.types.doc.items.group import GroupItem
from docling_core.types.doc.labels import DocItemLabel
from markdown_it import MarkdownIt
from markdown_it.common.utils import MD_TRIM_CHARS
from markdown_it.rules_block import StateBlock, reference
from markdown_it.rules_block.paragraph import paragraph
from markdown_it.rules_core import StateCore
from markdown_it.rules_inline import StateInline, html_inline, image, link
from markdown_it.token import Token
from mdit_py_plugins.front_matter import front_matter_plugin
from mdit_py_plugins.front_matter.index import _front_matter_rule

from kp_canonicalization.identity import canonical_json
from kp_canonicalization.stages import ProcessingFailure, sha256

ID = "markdown-parse"
VERSION = 1
SCHEMA = "markdown-parsed-document/v1"
NESTING_LIMIT = 100  # block quotes and list items around a block: design §8's starting value
INLINE_NESTING = 20  # the preset's cap, kept for inline rules: their cost grows with it
READ_FORMATS = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}
URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:|//")  # RFC 3986 scheme, or a network path
TARGET_MAX = 200  # characters of a target a failure hands the Source, as content spec §6's detail

FRONT_MATTER_OPEN = re.compile(r"-{3,}[ \t]*")  # content spec §3.4
LINE_END = re.compile(r"\r\n|\r|\n")  # CommonMark §2.1, not str.splitlines
FOOTNOTE_DEFINITION = re.compile(r" {0,3}\[\^[^\]\s]+\]:")
HTML_IMG = re.compile(r"<img[\s/>]", re.IGNORECASE)
COMMENTS_ONLY = re.compile(r"\s*(?:<!--.*?-->\s*)*", re.DOTALL)
# markdown-it takes a quote's later lines at any indentation, a tab's columns included
QUOTE_MARKER = re.compile(r" *>")
# any indentation: markdown-it counts a tab after a third nested quote marker short of CommonMark
LIST_MARKER = re.compile(r"( *)(\d{1,9}[.)]|[-+*])([ \t]*)")


def parse(main: bytes) -> dict[str, Any]:
    """The parsed document of `main` (module docstring)."""
    source = main.decode("utf-8-sig").replace("\0", "�")  # markdown-it's own NUL rule
    env: dict[str, Any] = {}
    tokens = _parser().parse(source, env)
    walk = _Walk(LINE_END.split(source), env.get("written_targets", {}))
    walk.run(tokens)
    for ref in [*env.get("references", {}).values(), *env.get("duplicate_refs", [])]:
        walk.omit("LINK_DEFINITION", ref["map"])
    walk.omitted.sort(key=lambda o: o["locators"][0]["line_start"])
    return {
        "schema": SCHEMA,
        "blocks": walk.blocks,
        "omitted": walk.omitted,
        "html_image_lines": sorted(walk.html_image_lines),
        "heading_levels": walk.heading_levels,
    }


def match(
    document: dict[str, Any], main_path: str, attachments: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Each picture block's target matched to one of the request's `attachments` ({path, sha256,
    size, media_type}), in content order (content spec §3.2 `source_target`, Markdown profile
    design §4): a target that is a URL (a scheme or a leading //) is not captured; a path that
    resolves to no attachment fails ATTACHMENT_MISSING (source, source, not retryable; metadata
    line, source_facts target cut to TARGET_MAX characters); an attachment whose media type, in
    any letter case, the profile does not read is not captured.

    Returns the attachments the pictures use in a read format, in order of first use, each
    {path, sha256, size, media_type (lower case), ext, line (its first use's), pictures (refs in
    content order)}, and the document limitations of §3.5 that apply, {code, detail}, in the
    order HTML_IMAGE_NOT_CAPTURED, REMOTE_IMAGE_NOT_CAPTURED, IMAGE_FORMAT_NOT_SUPPORTED.
    """
    by_path = {"/".join(s for s in a["path"].split("/") if s != "."): a for a in attachments}
    base = [s for s in main_path.split("/")[:-1] if s != "."]
    used: dict[str, dict[str, Any]] = {}
    remote: list[int] = []
    unsupported: list[int] = []
    for block in document["blocks"]:
        if block["kind"] != "picture":
            continue
        target, line = block["source_target"], block["locators"][0]["line_start"]
        if URL.match(target):
            remote.append(line)
            continue
        path = _resolve(target, base)
        attachment = by_path.get(path) if path is not None else None
        if attachment is None:
            raise ProcessingFailure(
                "source", "source", "ATTACHMENT_MISSING", "Image target matches no attachment",
                metadata={"line": str(line)}, source_facts={"target": target[:TARGET_MAX]},
            )  # fmt: skip
        media_type = attachment["media_type"].lower()
        if media_type not in READ_FORMATS:
            unsupported.append(line)
            continue
        entry = {key: attachment[key] for key in ("path", "sha256", "size")}
        entry |= {"media_type": media_type, "ext": READ_FORMATS[media_type], "line": line}
        used.setdefault(attachment["path"], entry | {"pictures": []})["pictures"].append(
            block["ref"]
        )
    found = {
        "HTML_IMAGE_NOT_CAPTURED": document["html_image_lines"],
        "REMOTE_IMAGE_NOT_CAPTURED": remote,
        "IMAGE_FORMAT_NOT_SUPPORTED": unsupported,
    }
    limitations = [
        {"code": code, "detail": "lines " + ", ".join(str(n) for n in sorted(set(lines)))}
        for code, lines in found.items()
        if lines
    ]
    return list(used.values()), limitations


def record(
    document: dict[str, Any],
    main: dict[str, str],
    used: list[dict[str, Any]],
    refs: dict[str, str],
    limitations: list[dict[str, str]],
    summary_ref: str,
) -> tuple[bytes, bytes]:
    """The parse stage's parse.json and summary-input.json (stages.markdown's docstring), as
    canonical JSON: `main` is {ref, sha256}, `used` and `limitations` are match's, `refs` the
    object key each used attachment's path is registered at, `summary_ref` the summary input's.
    Attachments registered at one key (equal bytes) are one image."""
    images: dict[str, dict[str, Any]] = {}
    for attachment in used:
        ref = refs[attachment["path"]]
        entry = {"ref": ref} | {k: attachment[k] for k in ("sha256", "size", "media_type")}
        images.setdefault(ref, entry | {"pictures": []})["pictures"] += attachment["pictures"]
    for found in images.values():
        found["pictures"].sort(key=lambda r: int(r.rsplit("/", 1)[1]))
    summary_input = canonical_json({"document": summary_document(document)})
    parse_json = canonical_json(
        {
            "schema": "markdown-parse/v1",
            "main": main,
            "document": document,
            "images": list(images.values()),
            "limitations": limitations,
            "summary_input": {
                "ref": summary_ref,
                "sha256": sha256(summary_input),
            },
        }
    )
    return parse_json, summary_input


def summary_document(document: dict[str, Any]) -> dict[str, Any]:
    """The DoclingDocument JSON of the parsed document's text blocks, in order: each block's
    kind is its label, so its self_ref equals its ref (refs number text blocks in order), and a
    section_header has its heading_levels level (#373). Consecutive list items share one list
    group, which docling-core requires."""
    doc = DoclingDocument(name="main")
    group: GroupItem | None = None
    for block in document["blocks"]:
        if not block["ref"].startswith("#/texts/"):
            continue
        if block["kind"] == "list_item":
            group = group or doc.add_list_group()
            doc.add_list_item(text=block["text"], parent=group)
        elif block["kind"] == "section_header":
            group = None
            doc.add_heading(text=block["text"], level=document["heading_levels"][block["ref"]])
        else:
            group = None
            doc.add_text(label=DocItemLabel(block["kind"]), text=block["text"])
    return doc.export_to_dict()


def _resolve(target: str, base: list[str]) -> str | None:
    """The attachment path a path target names (content spec §3.2 `source_target`), or None
    when it is empty, does not decode, or climbs above the root."""
    if not target:
        return None
    try:
        decoded = unquote(target, errors="strict")
    except UnicodeDecodeError:
        return None
    stack = [] if decoded.startswith("/") else list(base)
    for segment in decoded.removeprefix("/").split("/"):
        if segment == "..":
            if not stack:
                return None
            stack.pop()
        elif segment != ".":
            stack.append(segment)
    return "/".join(stack)


def _parser() -> MarkdownIt:
    md = MarkdownIt("commonmark", {"store_labels": True}).enable("table").use(front_matter_plugin)
    md.block.ruler.at("front_matter", _document_front_matter)
    # markdown-it drops what lies deeper silently; a list item costs two levels, a quote one
    md.options["maxNesting"] = 2 * NESTING_LIMIT + 1
    md.core.ruler.after("block", "inline_nesting", _inline_nesting)
    md.validateLink = lambda url: True  # CommonMark's reading of every target; nothing renders here
    md.block.ruler.before("reference", "footnote_definition", _footnote_definition)
    md.block.ruler.at("reference", _written_reference)
    for name, rule in (("link", link), ("image", image), ("html_inline", html_inline)):
        md.inline.ruler.at(name, _spanned(rule, name if name != "link" else "link_open"))
    return md


def _inline_nesting(state: StateCore) -> None:
    state.md.options["maxNesting"] = INLINE_NESTING


def _document_front_matter(state: StateBlock, start: int, end: int, silent: bool) -> bool:
    """Front matter from the file's first line only, and only when that line is dashes: the
    plugin's rule also takes a container's first line (`- ---`) and words after them (`--- x`)."""
    first = state.src[state.bMarks[start] : state.eMarks[start]]
    return (
        state.level == 0
        and FRONT_MATTER_OPEN.fullmatch(first) is not None
        and _front_matter_rule(state, start, end, silent)
    )


def _footnote_definition(state: StateBlock, start: int, end: int, silent: bool) -> bool:
    """`[^label]:` starts a paragraph, not a link reference definition (design §2)."""
    if silent or state.sCount[start] - state.blkIndent >= 4:
        return False
    line = state.src[state.bMarks[start] + state.tShift[start] : state.eMarks[start]]
    return bool(FOOTNOTE_DEFINITION.match(line)) and paragraph(state, start, end, False)


def _written_reference(state: StateBlock, start: int, end: int, silent: bool) -> bool:
    """The reference rule, keeping each new label's destination and title as written."""
    known = len(state.env.get("references", {}))
    if not reference(state, start, end, silent):
        return False
    references = state.env.get("references", {})
    if len(references) > known:  # one definition a call, so the label added last is its own
        written = state.getLines(start, state.line, state.blkIndent, False)
        state.env.setdefault("written_targets", {})[next(reversed(references))] = _after_label(
            written
        )
    return True


def _after_label(definition: str) -> str:
    """What follows `[label]:` in a link reference definition, as written."""
    i = definition.index("[") + 1
    while definition[i] != "]":
        i += 2 if definition[i] == "\\" else 1
    return definition[i + 2 :].strip()


def _spanned(rule: Any, token_type: str) -> Any:
    """The inline rule, stamping its token's source offsets in the inline content on meta."""

    def wrapped(state: StateInline, silent: bool) -> bool:
        start, count = state.pos, len(state.tokens)
        if not rule(state, silent):
            return False
        if not silent:
            label_end = -1
            if token_type == "link_open":  # parseLinkLabel leaves state.pos where it was
                label_end = state.md.helpers.parseLinkLabel(state, start, True)
            token = next(t for t in state.tokens[count:] if t.type == token_type)
            token.meta["span"] = (start, state.pos, label_end)
        return True

    return wrapped


@dataclass
class _Container:
    quote: bool
    line: int = -1  # a list item's marker line, 0-based
    drop: int = 0  # characters of its marker line before the item's content
    indent: int = 0  # columns its other lines are indented by in the source
    marker: str = ""
    ref: str = ""  # the item's list_item block


@dataclass
class _Inline:
    markdown: str
    text: str
    lines: set[int]  # 1-based lines that keep content
    pictures: list[dict[str, Any]]


class _Walk:
    def __init__(self, lines: list[str], written_targets: dict[str, str]) -> None:
        self.lines = lines
        self.written_targets = written_targets  # normalized label -> destination and title
        self.blocks: list[dict[str, Any]] = []
        self.omitted: list[dict[str, Any]] = []
        self.html_image_lines: set[int] = set()
        self.heading_levels: dict[str, int] = {}
        self.containers: list[_Container] = []
        self.counts = {"texts": 0, "tables": 0, "pictures": 0}
        self.first_heading = True

    def run(self, tokens: list[Token]) -> None:
        skip = -1
        for i, t in enumerate(tokens):
            if i <= skip:
                continue
            if t.type == "front_matter":
                self.omit("FRONT_MATTER", t.map)
            elif t.type == "hr":
                self.omit("THEMATIC_BREAK", t.map)
            elif t.type == "blockquote_open":
                self.enter(_Container(quote=True), (t.map or [0])[0] + 1)
            elif t.type in ("blockquote_close", "list_item_close"):
                self.containers.pop()
            elif t.type == "list_item_open":
                has_paragraph = tokens[i + 1].type == "paragraph_open"
                self.list_item(t, tokens[i + 2] if has_paragraph else None)
                skip = i + 3 if has_paragraph else i
            elif t.type == "heading_open":
                self.heading(t, tokens[i + 1])
            elif t.type == "paragraph_open":
                self.paragraph(tokens[i + 1])
            elif t.type in ("fence", "code_block"):
                code = t.content[:-1] if t.content.endswith("\n") else t.content
                self.text_block("code", t.map, code, self.source(t.map))
            elif t.type == "html_block":
                self.html_block(t)
            elif t.type == "table_open":
                skip = next(j for j in range(i, len(tokens)) if tokens[j].type == "table_close")
                self.table(t, tokens[i:skip])

    # --- blocks -------------------------------------------------------------------------

    def list_item(self, t: Token, inline: Token | None) -> None:
        assert t.map is not None
        line = t.map[0]
        written_line = _marker_expanded(*self.stripped(line))
        m = LIST_MARKER.match(written_line)
        assert m is not None, "markdown-it opened a list item without a marker"
        lead, written, spaces = m.groups()
        rest = written_line[m.end() :]
        width = len(spaces) if 1 <= len(spaces) <= 4 and rest else 1
        marker = f"{t.info}{t.markup}" if t.info else t.markup
        item = _Container(
            quote=False,
            line=line,
            drop=len(lead) + len(written) + (min(len(spaces), width) if rest else len(spaces)),
            indent=len(lead) + len(written) + width,
            marker=marker,
        )
        self.containers.append(item)  # inline() reads the paragraph's lines without the marker
        parts = _Inline("", "", set(), []) if inline is None else self.inline(inline)
        self.containers.pop()
        first = parts.markdown.split("\n")
        own = marker + (" " + first[0] if first[0] else "")
        own += "".join("\n" + " " * (len(marker) + 1) + rest_line for rest_line in first[1:])
        ref = self.add(
            "texts",
            "list_item",
            {line + 1} | parts.lines,
            {"text": parts.text, "markdown": _prefixed(self.prefix(), own)},
        )
        item.ref = ref
        self.enter(item, line + 1)
        self.add_pictures(parts.pictures, ref)

    def heading(self, t: Token, inline: Token) -> None:
        assert t.map is not None
        title = self.first_heading and t.tag == "h1" and not self.containers
        self.first_heading = False
        parts = self.inline(inline)
        if t.markup in ("=", "-"):  # setext: the content lines, then the underline as written
            underline = t.map[1] - 1
            markdown = parts.markdown + "\n" + self.strip(underline).strip()
            lines = parts.lines | {underline + 1}
        else:
            written = self.strip(t.map[0]).rstrip()
            after_marker = len(written) - len(written.lstrip(" ")) + len(t.markup)
            at = written.find(inline.content, after_marker)
            at = at if inline.content else len(written)
            markdown = (written[:at] + parts.markdown + written[at + len(inline.content) :]).strip()
            lines = parts.lines | {t.map[0] + 1}
        kind = "title" if title else "section_header"
        if ref := self.lifted(kind, parts, lines, markdown, _mapped(t.map)):
            self.heading_levels[ref] = int(t.tag[1:])

    def paragraph(self, inline: Token) -> None:
        assert inline.map is not None
        parts = self.inline(inline)
        if not parts.lines and not parts.pictures:
            return  # nothing but white space as str.strip reads it: blank lines (spec §3.4)
        own = _mapped(inline.map)
        self.lifted("text", parts, parts.lines, parts.markdown, own)

    def lifted(
        self, kind: str, parts: _Inline, lines: set[int], markdown: str, own: set[int]
    ) -> str | None:
        """A paragraph or heading with its lifted pictures, and its ref: no block of its own (None)
        when it has nothing but images, its lines that hold no picture then going to its last
        picture."""
        if parts.pictures and (not parts.text.strip(" \t") or not lines):
            covered = set().union(*(_lines_of(p) for p in parts.pictures))
            last = parts.pictures[-1]
            last["locators"] = _locators(_lines_of(last) | (own - covered))
            self.add_pictures(parts.pictures, self.parent())
            return None
        fields = {"text": parts.text, "markdown": _prefixed(self.prefix(), markdown)}
        ref = self.add("texts", kind, lines, fields)
        self.add_pictures(parts.pictures, ref)
        return ref

    def text_block(self, kind: str, map_: list[int] | None, text: str, markdown: str) -> str:
        assert map_ is not None
        fields = {"text": text, "markdown": _prefixed(self.prefix(), markdown)}
        return self.add("texts", kind, _mapped(map_), fields)

    def html_block(self, t: Token) -> None:
        assert t.map is not None
        written = self.source(t.map)
        if COMMENTS_ONLY.fullmatch(written):
            self.omit("HTML_COMMENT", t.map)
            return
        self.text_block("text", t.map, written, written)
        for m in HTML_IMG.finditer(written):
            self.html_image_lines.add(t.map[0] + 1 + written.count("\n", 0, m.start()))

    def table(self, t: Token, tokens: list[Token]) -> None:
        assert t.map is not None
        cells, pictures, row = [], [], -1
        col = 0
        for x in tokens:
            if x.type == "tr_open":
                row, col = row + 1, 0
            elif x.type == "inline":
                parts = self.inline(x)
                pictures += parts.pictures
                cells.append(
                    {
                        "row": row,
                        "col": col,
                        "row_span": 1,
                        "col_span": 1,
                        "text": parts.text,
                        "column_header": row == 0,
                        "row_header": False,
                    }
                )
                col += 1
        grid = {"num_rows": row + 1, "num_cols": col, "cells": cells}
        fields = {"markdown": _prefixed(self.prefix(), self.source(t.map)), "grid": grid}
        ref = self.add("tables", "table", _mapped(t.map), fields)
        self.add_pictures(pictures, ref)

    # --- inline content -----------------------------------------------------------------

    def inline(self, token: Token) -> _Inline:
        """The inline content as written with its images cut out (with a link they leave
        empty) and reference links written inline; its text; its pictures (§3.2)."""
        assert token.map is not None
        first = token.map[0]  # markdown-it trims its white space lines off the content's start
        while first < token.map[1] - 1 and not self.strip(first).strip(MD_TRIM_CHARS):
            first += 1
        src, first = token.content, first + 1
        breaks = [m.start() for m in re.finditer("\n", src)]

        def line_at(offset: int) -> int:
            return first + bisect_left(breaks, offset)

        children = token.children or []
        edits: list[tuple[int, int, str]] = []
        pictures: list[dict[str, Any]] = []
        text: list[str] = []
        open_link: Token | None = None
        link_images: list[tuple[Token, dict[str, Any]]] = []
        link_has_content = False
        for c in children:
            if c.type == "image":
                s, e, _ = c.meta["span"]
                picture = {
                    "kind": "picture",
                    "span": (s, e),
                    "lines": _span_lines(line_at, s, e),
                }
                if c.content:
                    picture["alt"] = c.content
                if c.attrs.get("title"):
                    picture["title"] = c.attrs["title"]
                picture["source_target"] = str(c.attrs["src"])
                pictures.append(picture)
                if open_link is not None:
                    link_images.append((c, picture))
                else:
                    edits.append((s, e, ""))
                continue
            if c.type == "link_open" and "span" in c.meta:  # an autolink has text, no label
                open_link, link_images, link_has_content = c, [], False
                continue
            if c.type == "link_close" and open_link is not None:
                self.close_link(open_link, link_images, link_has_content, line_at, edits)
                open_link = None
                continue
            piece = "\n" if c.type in ("softbreak", "hardbreak") else c.content
            if c.type == "html_inline":
                s = c.meta["span"][0]
                for m in HTML_IMG.finditer(c.content):
                    self.html_image_lines.add(line_at(s + m.start()))
            if open_link is not None and piece.strip():
                link_has_content = True
            text.append(piece)
        markdown, lines = _edited(src, first, edits)
        segments = "".join(text).split("\n")
        joined = " ".join(s.strip(" \t") for s in segments if s.strip(" \t"))
        for picture in pictures:
            picture["locators"] = _locators(picture.pop("lines"))
            del picture["span"]
        return _Inline(markdown, joined, lines, pictures)

    def close_link(
        self,
        link_open: Token,
        images: list[tuple[Token, dict[str, Any]]],
        has_content: bool,
        line_at: Callable[[int], int],
        edits: list[tuple[int, int, str]],
    ) -> None:
        s, e, label_end = link_open.meta["span"]
        if images and not has_content:  # a link left with no content goes with its images
            edits.append((s, e, ""))
            for _, picture in images:
                picture["lines"] |= _span_lines(line_at, s, e)
            return
        edits.extend((ps, pe, "") for _, p in images for ps, pe in [p["span"]])
        if "label" in link_open.meta:  # a reference link, written with its target inline
            target = self.written_targets[link_open.meta["label"]]
            edits.append((label_end + 1, e, f"({target})"))

    # --- containers and output ----------------------------------------------------------

    def enter(self, container: _Container, line: int) -> None:
        """`container` opened on `line` (1-based)."""
        self.containers.append(container)
        if len(self.containers) > NESTING_LIMIT:
            raise ProcessingFailure(
                "source", "source", "NESTING_LIMIT_EXCEEDED", "Source exceeds the processing limit",
                metadata={"limit": str(NESTING_LIMIT), "line": str(line)},
            )  # fmt: skip

    def strip(self, line: int) -> str:
        return self.stripped(line)[0]

    def stripped(self, line: int) -> tuple[str, int]:
        """Source line `line` (0-based) without its containers' markers and indentation, and the
        source column it then starts at, from which its tabs count (CommonMark §2.2)."""
        text, col = self.lines[line], 0
        for c in self.containers:
            if c.quote:
                expanded = _lead_expanded(text, col)  # a tab may stand before the marker
                m = QUOTE_MARKER.match(expanded)
                if m is None:
                    return text, col  # a lazy continuation line
                text, col = _after_quote_marker(expanded, m.end(), col)
            elif line == c.line:
                text, col = _marker_expanded(text, col)[c.drop :], col + c.drop
            else:
                text = _lead_expanded(text, col)
                cut = min(c.indent, len(text) - len(text.lstrip(" ")))
                text, col = text[cut:], col + cut
        return text, col

    def source(self, map_: list[int] | None) -> str:
        assert map_ is not None
        return "\n".join(self.strip(n) for n in range(map_[0], map_[1])).rstrip("\n")

    def prefix(self) -> str:
        return "".join("> " if c.quote else " " * (len(c.marker) + 1) for c in self.containers)

    def parent(self) -> str | None:
        return next((c.ref for c in reversed(self.containers) if not c.quote), None)

    def next_ref(self, collection: str) -> str:
        self.counts[collection] += 1
        return f"#/{collection}/{self.counts[collection] - 1}"

    def add(self, collection: str, kind: str, lines: set[int], fields: dict[str, Any]) -> str:
        ref = self.next_ref(collection)
        block: dict[str, Any] = {"ref": ref, "kind": kind, "locators": _locators(lines)}
        if (parent := self.parent()) is not None:
            block["parent"] = parent
        self.blocks.append(block | fields)
        return ref

    def add_pictures(self, pictures: list[dict[str, Any]], parent: str | None) -> None:
        for picture in pictures:
            ref = self.next_ref("pictures")
            block: dict[str, Any] = {"ref": ref, "kind": "picture", "locators": picture["locators"]}
            if parent is not None:
                block["parent"] = parent
            fields = {k: picture[k] for k in ("alt", "title", "source_target") if k in picture}
            self.blocks.append(block | fields | {"prefix": self.prefix()})

    def omit(self, reason: str, map_: list[int] | None) -> None:
        assert map_ is not None
        self.omitted.append(
            {
                "ref": None,
                "reason": reason,
                "locators": _locators(_mapped(map_)),
            }
        )


def _edited(src: str, first: int, edits: list[tuple[int, int, str]]) -> tuple[str, set[int]]:
    """`src` with the edits applied, its lines left blank dropped, and the source lines that
    keep a non-blank character."""
    rows: list[list[str]] = [[]]  # per output line, its parts
    edited = [False]
    kept: set[int] = set()
    pos, line = 0, first

    def copy(upto: int) -> None:
        nonlocal line
        for k, part in enumerate(src[pos:upto].split("\n")):
            if k:
                line += 1
                rows.append([])
                edited.append(False)
            rows[-1].append(part)
            if part.strip():
                kept.add(line)

    for s, e, replacement in sorted(edits):
        if s < pos:  # inside an edit already applied (an image in a link that went with it)
            continue
        copy(s)
        rows[-1].append(replacement)
        edited[-1] = True
        if replacement:
            kept.add(line)
        line += src.count("\n", s, e)
        pos = e
    copy(len(src))
    texts = [
        "".join(r).rstrip(" \t") if ed else "".join(r) for r, ed in zip(rows, edited, strict=True)
    ]
    return "\n".join(t for t in texts if t.strip(" \t")).strip(" \t"), kept


def _prefixed(prefix: str, markdown: str) -> str:
    return "\n".join(prefix + line if line else prefix.rstrip() for line in markdown.split("\n"))


def _after_quote_marker(text: str, end: int, col: int) -> tuple[str, int]:
    """`text`, starting at source column `col`, after a quote marker ending at `end` and its
    optional space, with the column that is then at; a tab there gives up one column (CommonMark
    §5.1)."""
    at = col + end
    if text[end : end + 1] == "\t":
        return " " * (3 - at % 4) + text[end + 1 :], at + 1
    if text[end : end + 1] == " ":
        return text[end + 1 :], at + 1
    return text[end:], at


def _expanded(text: str, col: int) -> str:
    """`text`, starting at source column `col`, with its tabs expanded to 4-column stops."""
    return (" " * (col % 4) + text).expandtabs(4)[col % 4 :]


def _lead_expanded(text: str, col: int) -> str:
    body = text.lstrip(" \t")
    return _expanded(text[: len(text) - len(body)], col) + body


def _marker_expanded(text: str, col: int) -> str:
    """`text`, starting at source column `col`, with tabs expanded in its leading white space and
    in the white space after a list marker that starts it."""
    text = _lead_expanded(text, col)
    m = LIST_MARKER.match(text)
    if m is None:
        return text
    return _expanded(text[: m.end()], col) + text[m.end() :]


def _span_lines(line_at: Callable[[int], int], s: int, e: int) -> set[int]:
    return set(range(line_at(s), line_at(e) + 1))


def _mapped(map_: list[int] | None) -> set[int]:
    """A token's 1-based lines from its 0-based, end-exclusive map."""
    assert map_ is not None
    return set(range(map_[0] + 1, map_[1] + 1))


def _lines_of(block: dict[str, Any]) -> set[int]:
    return {n for loc in block["locators"] for n in range(loc["line_start"], loc["line_end"] + 1)}


def _locators(lines: set[int]) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    for n in sorted(lines):
        if runs and runs[-1]["line_end"] == n - 1:
            runs[-1]["line_end"] = n
        else:
            runs.append({"kind": "markdown", "line_start": n, "line_end": n})
    return runs
