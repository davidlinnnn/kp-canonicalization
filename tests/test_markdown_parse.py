"""markdown-parse (#345): the main file's bytes to the parsed document, checked against the
content specification's Markdown rules (§3.2, §3.4)."""

import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from kp_canonicalization.methods import markdown_parse
from kp_canonicalization.stages import ProcessingFailure

FIXTURES = Path(__file__).parent / "fixtures" / "markdown-content"
# The three documents of #311's prototype (tag prototype/311-markdown-canonical-content), self-made
PARSE_FIXTURES = Path(__file__).parent / "fixtures" / "markdown-parse"
PICTURE_FIELDS = ("ref", "kind", "locators", "parent", "alt", "title", "source_target")


def picture_markdown(block: dict, target: str) -> str:
    """The mapper's picture `markdown` (§3.2): the prefix before each line of ![alt](target)."""
    written = f"![{block.get('alt', '')}]({target})"
    return "\n".join(block["prefix"] + line for line in written.split("\n"))


def test_the_runbook_fixture_parses_to_its_expected_blocks_and_omitted_ranges():
    expected = json.loads((FIXTURES / "runbook.content.json").read_text())
    parsed = markdown_parse.parse((FIXTURES / "runbook.md").read_bytes())

    assert [b["ref"] for b in parsed["blocks"]] == [b["ref"] for b in expected["blocks"]]
    for got, want in zip(parsed["blocks"], expected["blocks"], strict=True):
        if want["kind"] == "picture":
            assert {k: got.get(k) for k in PICTURE_FIELDS} == {
                k: want.get(k) for k in PICTURE_FIELDS
            }
            assert picture_markdown(got, want["image"] or want["source_target"]) == want["markdown"]
        else:
            fields = ("ref", "kind", "locators", "parent", "text", "markdown", "grid")
            assert {k: got.get(k) for k in fields} == {k: want.get(k) for k in fields}
    assert parsed["omitted"] == expected["omitted"]
    assert parsed["html_image_lines"] == []


def blocks(source: str) -> list[tuple]:
    """(ref, kind, [(line_start, line_end)], parent) per block of `source`."""
    parsed = markdown_parse.parse(source.encode())
    assert uncovered(source, parsed) == []
    return [
        (
            b["ref"],
            b["kind"],
            [(x["line_start"], x["line_end"]) for x in b["locators"]],
            b.get("parent"),
        )
        for b in parsed["blocks"]
    ]


def block(source: str, n: int = 0) -> dict:
    return markdown_parse.parse(source.encode())["blocks"][n]


def lines_of(source: str, first: int, last: int) -> str:
    return "\n".join(re.split(r"\r\n|\r|\n", source)[first - 1 : last])


# --- the prototype's documents and the M1 case (#311, canonical contract K-S1) ---------------


def test_m1_six_components_sit_on_the_contracts_lines():
    parsed = markdown_parse.parse((PARSE_FIXTURES / "m1-sop.md").read_bytes())
    got = [
        (b["kind"], b["locators"][0]["line_start"], b.get("parent"), b.get("text", b.get("alt")))
        for b in parsed["blocks"]
    ]
    assert got == [
        ("title", 1, None, "重試與發布"),  # heading
        ("list_item", 2, None, "僅暫時性處理錯誤且作業冪等時，可重試。"),  # step-1
        ("picture", 3, "#/texts/1", "品質警告"),  # image-use-1, in step 1
        ("list_item", 4, None, "完成處理後執行品質檢查。"),  # step-2
        ("list_item", 5, None, "品質通過才發布；未通過則停止並通知負責人。"),  # step-3
        ("picture", 6, "#/texts/3", "發布警告"),  # image-use-2, in step 3
    ]
    assert [b["source_target"] for b in parsed["blocks"] if b["kind"] == "picture"] == [
        "assets/check.png",
        "assets/check.png",
    ]


def test_the_english_runbook_blocks():
    source = (PARSE_FIXTURES / "runbook-en.md").read_text()
    assert blocks(source) == [
        ("#/texts/0", "title", [(6, 6)], None),
        ("#/texts/1", "text", [(10, 11)], None),
        ("#/texts/2", "section_header", [(13, 13)], None),
        ("#/texts/3", "list_item", [(15, 15)], None),
        ("#/texts/4", "list_item", [(16, 16)], "#/texts/3"),
        ("#/texts/5", "list_item", [(17, 17)], "#/texts/3"),
        ("#/texts/6", "list_item", [(18, 18)], None),
        ("#/texts/7", "code", [(20, 22)], "#/texts/6"),
        ("#/texts/8", "list_item", [(24, 24)], None),
        ("#/texts/9", "list_item", [(25, 25)], "#/texts/8"),
        ("#/texts/10", "list_item", [(26, 26)], "#/texts/8"),
        ("#/texts/11", "section_header", [(28, 28)], None),
        ("#/tables/0", "table", [(30, 33)], None),
        ("#/pictures/0", "picture", [(35, 35)], None),
    ]
    omitted = markdown_parse.parse(source.encode())["omitted"]
    assert [(o["reason"], o["locators"]) for o in omitted] == [
        ("FRONT_MATTER", [{"kind": "markdown", "line_start": 1, "line_end": 4}]),
        ("HTML_COMMENT", [{"kind": "markdown", "line_start": 8, "line_end": 8}]),
        ("LINK_DEFINITION", [{"kind": "markdown", "line_start": 37, "line_end": 37}]),
    ]


def test_the_chinese_deployment_document_blocks():
    source = (PARSE_FIXTURES / "deploy-zh.md").read_text()
    assert blocks(source) == [
        ("#/texts/0", "title", [(1, 1)], None),
        ("#/texts/1", "text", [(3, 3)], None),
        ("#/texts/2", "section_header", [(5, 5)], None),
        ("#/texts/3", "list_item", [(7, 7)], None),
        ("#/texts/4", "list_item", [(8, 8)], None),
        ("#/texts/5", "list_item", [(9, 9)], "#/texts/4"),
        ("#/texts/6", "list_item", [(10, 10)], "#/texts/4"),
        ("#/texts/7", "code", [(12, 14)], "#/texts/6"),
        ("#/texts/8", "list_item", [(16, 16)], None),
        ("#/pictures/0", "picture", [(18, 18)], None),
        ("#/texts/9", "section_header", [(20, 20)], None),
        ("#/tables/0", "table", [(22, 25)], None),
        ("#/texts/10", "text", [(27, 27)], None),
    ]
    picture = block(source, 9)
    assert (picture["alt"], picture["title"], picture["source_target"]) == (
        "路由切換示意",
        "切換前後",
        "assets/routing.png",
    )
    assert block(source, 7)["markdown"] == (
        "      ```bash\n      temporal worker deployment describe --name kp\n      ```"
    )
    assert block(source, 12)["markdown"] == "> 注意：舊 build 在排空前不可刪除。"


def test_a_top_level_block_without_images_or_reference_links_is_its_source_lines():
    source = (PARSE_FIXTURES / "deploy-zh.md").read_text()
    for b in markdown_parse.parse(source.encode())["blocks"]:
        loc = b["locators"][0]
        if "parent" not in b and b["kind"] not in ("picture", "list_item"):
            assert b["markdown"] == lines_of(source, loc["line_start"], loc["line_end"])


# --- the parser: every block token has its lines (design §2) --------------------------------

EVERY_CONSTRUCT = """---
a: 1
---
# H

Setext
---

para <span>x</span>

> quote

- item
1. ordered

```
fence
```

    indented

<div>
html
</div>

***

| a |
|---|
| 1 |
"""
BLOCK_TOKENS = {
    "front_matter", "heading_open", "paragraph_open", "inline", "blockquote_open",
    "bullet_list_open", "ordered_list_open", "list_item_open", "fence", "code_block",
    "html_block", "hr", "table_open", "thead_open", "tbody_open", "tr_open", "th_open", "td_open",
}  # fmt: skip


def test_every_block_token_type_carries_its_lines():
    tokens = markdown_parse._parser().parse(EVERY_CONSTRUCT, {})
    opening = [t for t in tokens if t.nesting >= 0]
    assert {t.type for t in opening} == BLOCK_TOKENS
    # A cell's own token has no lines; its inline token holds the row's.
    unmapped = {t.type for t in opening if t.map is None}
    assert unmapped == {"th_open", "td_open"}


def test_a_link_reference_definition_has_no_token_its_lines_come_from_the_reference_table():
    env: dict = {}
    tokens = markdown_parse._parser().parse("[a]: /u\n[A]: /v\n\nx\n", env)
    assert [t.type for t in tokens] == ["paragraph_open", "inline", "paragraph_close"]
    assert env["references"]["A"]["map"] == [0, 1]
    assert [d["map"] for d in env["duplicate_refs"]] == [[1, 2]]


# --- text and markdown (§3.2) -----------------------------------------------------------------


def test_text_drops_the_syntax_and_reads_a_line_break_as_a_space():
    b = block("A *b* **c** `d` [e](/f)\nand \\*g\\* &amp; <span>h</span>\n")
    assert b["text"] == "A b c d e and *g* & <span>h</span>"
    assert b["markdown"] == "A *b* **c** `d` [e](/f)\nand \\*g\\* &amp; <span>h</span>"


def test_a_reference_link_is_written_with_its_target_inline_and_its_definition_omitted():
    source = '[a][r], [r] and [b][]\n\n[r]: <my url> "T"\n[b]: /b\n'
    parsed = markdown_parse.parse(source.encode())
    assert parsed["blocks"][0]["markdown"] == '[a](<my url> "T"), [r](<my url> "T") and [b](/b)'
    assert [(o["reason"], o["locators"][0]["line_start"]) for o in parsed["omitted"]] == [
        ("LINK_DEFINITION", 3),
        ("LINK_DEFINITION", 4),
    ]


def test_a_reference_links_target_is_written_as_its_definition_writes_it():
    source = '[t][x] and [y]\n\n[x]: /中文\n[y]:\n  <my url>\n  "T"\n'
    assert block(source)["markdown"] == '[t](/中文) and [y](<my url>\n  "T")'


def test_a_tab_after_a_quote_marker_gives_up_one_column():
    b = block(">\t\tcode\n")
    assert (b["kind"], b["text"]) == ("code", "  code")
    reparsed = block(b["markdown"] + "\n")
    assert (reparsed["kind"], reparsed["text"]) == ("code", "  code")


def test_a_tab_after_a_list_marker_counts_to_its_tab_stop():
    # "-" ends at column 1, the tabs reach columns 4 and 8: the item's content starts at column
    # 2 and the code's line keeps six of its columns (four for code, two in its text).
    code = block("-\t\tfoo\n", 1)
    assert (code["kind"], code["text"], code["markdown"]) == ("code", "  foo", "        foo")


def test_a_block_in_a_list_item_is_indented_to_the_items_content_and_quoted_once_per_level():
    source = "> 1. first\n>    line\n>\n>    > deep\n>\n>        code\n"
    parsed = markdown_parse.parse(source.encode())
    assert uncovered(source, parsed) == []
    got = [(b["kind"], b["markdown"], b.get("parent"), b["text"]) for b in parsed["blocks"]]
    assert got == [
        ("list_item", "> 1. first\n>    line", None, "first line"),
        ("text", ">    > deep", "#/texts/0", "deep"),
        ("code", ">        code", "#/texts/0", "code"),
    ]


def test_lines_end_at_lf_cr_or_crlf_and_a_bom_is_no_content():
    assert blocks("\ufeff# T\r\na\rb\r\n\r\nc\u2028d\n") == [
        ("#/texts/0", "title", [(1, 1)], None),
        ("#/texts/1", "text", [(2, 3)], None),
        ("#/texts/2", "text", [(5, 5)], None),  # U+2028 is no line end (splitlines takes it)
    ]


def test_the_parsed_document_is_plain_json():
    parsed = markdown_parse.parse((FIXTURES / "runbook.md").read_bytes())
    assert json.loads(json.dumps(parsed)) == parsed
    assert parsed["schema"] == "markdown-parsed-document/v1"


def test_an_empty_main_file_has_no_blocks():
    assert markdown_parse.parse(b"") == {
        "schema": "markdown-parsed-document/v1",
        "blocks": [],
        "omitted": [],
        "html_image_lines": [],
        "heading_levels": {},
    }


def test_each_heading_has_its_level_outside_its_block():
    source = "# Title\n\n### Skipped a level\n\nSetext\n------\n\n> # Quoted\n\n# Again\n"
    parsed = markdown_parse.parse(source.encode())

    headings = [b["ref"] for b in parsed["blocks"] if b["kind"] in ("title", "section_header")]
    assert parsed["heading_levels"] == dict(zip(headings, [1, 3, 2, 1, 1], strict=True))
    assert all("level" not in b for b in parsed["blocks"])  # the block keeps §3.2's fields


# --- footnotes (design §2) -------------------------------------------------------------------


def test_footnote_definitions_stay_text_as_written_and_a_real_link_definition_is_omitted():
    source = "Text[^1] here.\n\n[^1]: word\n\n[^2]: 較長的說明\n\n[real]: /u\n\nSee [real].\n"
    parsed = markdown_parse.parse(source.encode())
    got = [(b["kind"], b["text"], b["markdown"]) for b in parsed["blocks"]]
    assert got == [
        ("text", "Text[^1] here.", "Text[^1] here."),
        ("text", "[^1]: word", "[^1]: word"),
        ("text", "[^2]: 較長的說明", "[^2]: 較長的說明"),
        ("text", "See real.", "See [real](/u)."),
    ]
    assert [(o["reason"], o["locators"][0]["line_start"]) for o in parsed["omitted"]] == [
        ("LINK_DEFINITION", 7)
    ]


def test_control_without_the_rule_a_footnote_definition_is_a_link_definition():
    from markdown_it import MarkdownIt

    env: dict = {}
    tokens = MarkdownIt("commonmark").parse("Text[^1].\n\n[^1]: word\n", env)
    assert "^1" in env["references"]
    assert [c.type for c in tokens[1].children or []][:2] == ["text", "link_open"]


# --- the design's §3 table, one test per row -------------------------------------------------


def test_a_setext_heading_is_a_heading_written_with_its_underline():
    parsed = markdown_parse.parse(b"Title\n=====\n\nPart *one*\n---\n")
    got = [(b["kind"], b["locators"], b["text"], b["markdown"]) for b in parsed["blocks"]]
    assert got == [
        ("title", [{"kind": "markdown", "line_start": 1, "line_end": 2}], "Title", "Title\n====="),
        (
            "section_header",
            [{"kind": "markdown", "line_start": 4, "line_end": 5}],
            "Part one",
            "Part *one*\n---",
        ),
    ]


def test_an_atx_headings_content_may_start_with_a_hash():
    b = block("## #345 title ##\n")
    assert (b["text"], b["markdown"]) == ("#345 title", "## #345 title ##")


def test_an_indented_code_block_is_code_with_its_four_columns():
    b = block("para\n\n    x = 1\n      y\n", 1)
    assert (b["kind"], b["text"], b["markdown"]) == ("code", "x = 1\n  y", "    x = 1\n      y")


def test_a_list_item_with_no_first_paragraph_is_its_marker_on_its_line():
    assert blocks("1. ```\n   x\n   ```\n2. # H\n") == [
        ("#/texts/0", "list_item", [(1, 1)], None),
        ("#/texts/1", "code", [(1, 3)], "#/texts/0"),
        ("#/texts/2", "list_item", [(4, 4)], None),
        ("#/texts/3", "section_header", [(4, 4)], "#/texts/2"),
    ]
    first = block("1. ```\n   x\n   ```\n")
    assert (first["text"], first["markdown"]) == ("", "1.")
    assert block("1. ```\n   x\n   ```\n", 1)["markdown"] == "   ```\n   x\n   ```"


def test_a_list_in_a_block_quote_keeps_its_quote_markers_and_no_quote_is_a_parent():
    source = "> - a\n>   b\n>\n>   c\n> - d\n"
    assert blocks(source) == [
        ("#/texts/0", "list_item", [(1, 2)], None),
        ("#/texts/1", "text", [(4, 4)], "#/texts/0"),
        ("#/texts/2", "list_item", [(5, 5)], None),
    ]
    parsed = markdown_parse.parse(source.encode())
    assert [b["markdown"] for b in parsed["blocks"]] == ["> - a\n>   b", ">   c", "> - d"]


def test_details_around_a_markdown_paragraph_are_html_text_blocks_around_a_text_block():
    source = "<details>\n<summary>More</summary>\n\nSome *md*.\n\n</details>\n"
    parsed = markdown_parse.parse(source.encode())
    got = [(b["kind"], b["text"], b["markdown"]) for b in parsed["blocks"]]
    assert got == [
        ("text", "<details>\n<summary>More</summary>", "<details>\n<summary>More</summary>"),
        ("text", "Some md.", "Some *md*."),
        ("text", "</details>", "</details>"),
    ]


def test_a_task_list_marker_stays_as_written():
    b = block("- [ ] check the gate\n")
    assert (b["kind"], b["text"], b["markdown"]) == (
        "list_item",
        "[ ] check the gate",
        "- [ ] check the gate",
    )


def test_strikethrough_tildes_stay_in_text():
    b = block("Skip ~~step 3~~ now.\n")
    assert (b["text"], b["markdown"]) == ("Skip ~~step 3~~ now.", "Skip ~~step 3~~ now.")


def test_a_display_formula_is_a_text_block_with_its_latex_in_markdown():
    b = block("$$\nE = mc^2\n$$\n")
    assert (b["kind"], b["text"], b["markdown"]) == ("text", "$$ E = mc^2 $$", "$$\nE = mc^2\n$$")


# --- the cases the review of 2026-12-05 found -------------------------------------------------


def test_a_quote_line_of_only_a_marker_between_two_paragraphs_is_blank():
    assert blocks("> one\n>\n> two\n") == [
        ("#/texts/0", "text", [(1, 1)], None),
        ("#/texts/1", "text", [(3, 3)], None),
    ]


def test_a_marker_then_a_paragraph_on_the_next_line_is_the_items_first_paragraph():
    assert blocks("-\n  foo\n") == [("#/texts/0", "list_item", [(1, 2)], None)]
    b = block("-\n  foo\n")
    assert (b["text"], b["markdown"]) == ("foo", "- foo")


def test_an_empty_list_item_is_its_marker():
    assert blocks("- a\n-\n- c\n")[1] == ("#/texts/1", "list_item", [(2, 2)], None)
    b = block("- a\n-\n- c\n", 1)
    assert (b["text"], b["markdown"]) == ("", "-")


def test_an_image_in_a_heading_is_lifted_after_it():
    parsed = markdown_parse.parse(b"# Title ![logo](a.png)\n\n## ![only](b.png)\n")
    got = [(b["ref"], b["kind"], b.get("parent"), b.get("markdown")) for b in parsed["blocks"]]
    assert got == [
        ("#/texts/0", "title", None, "# Title"),
        ("#/pictures/0", "picture", "#/texts/0", None),
        ("#/pictures/1", "picture", None, None),  # a heading of only an image has no block
    ]


def test_an_image_in_a_table_cell_is_lifted_and_the_table_stays_as_written():
    source = "| a | b |\n|---|---|\n| x ![c](c.png) | y |\n"
    table, picture = markdown_parse.parse(source.encode())["blocks"]
    assert table["markdown"] == source.rstrip("\n")
    assert [c["text"] for c in table["grid"]["cells"]] == ["a", "b", "x", "y"]
    assert (picture["parent"], picture["locators"][0]["line_start"]) == ("#/tables/0", 3)


def test_an_image_in_a_link_is_lifted_and_a_link_left_empty_goes_with_it():
    parsed = markdown_parse.parse(
        b"See [![l](l.png)](https://x) or [docs ![m](m.png)](https://y).\n"
    )
    text, first, second = parsed["blocks"]
    assert text["markdown"] == "See  or [docs ](https://y)."
    assert text["text"] == "See  or docs ."  # the space before the image stays
    assert [(p["parent"], p["source_target"]) for p in (first, second)] == [
        ("#/texts/0", "l.png"),
        ("#/texts/0", "m.png"),
    ]


def test_an_html_block_with_text_after_its_comment_is_delivered():
    parsed = markdown_parse.parse(b"<!-- c --> text\n\n<!-- only -->\n")
    assert [(b["kind"], b["text"]) for b in parsed["blocks"]] == [("text", "<!-- c --> text")]
    assert [o["reason"] for o in parsed["omitted"]] == ["HTML_COMMENT"]


def test_html_img_lines_come_from_block_and_inline_html_not_from_code():
    source = 'a <IMG src="x.png">\n`<img y>`\n\n<div>\n<img/>\n</div>\n\n| <img\tsrc=z> |\n|---|\n'
    assert markdown_parse.parse(source.encode())["html_image_lines"] == [1, 5, 8]


def test_an_indented_code_block_in_a_list_item_keeps_its_own_indentation():
    parsed = markdown_parse.parse(b"- item\n\n      code\n")
    code = parsed["blocks"][1]
    assert (code["kind"], code["parent"], code["text"], code["markdown"]) == (
        "code",
        "#/texts/0",
        "code",
        "      code",
    )


def test_an_emphasis_marker_in_a_formula_is_read_as_syntax_in_text_only():
    b = block("$$a*b*c$$\n")
    assert (b["text"], b["markdown"]) == ("$$abc$$", "$$a*b*c$$")


# --- the cases the review of 2026-12-07 found (#440) ------------------------------------------


def nested(depth: int, opener) -> str:
    """`depth` containers, one line each, `opener(i)` writing the i-th from 0, then a text."""
    return "".join(opener(i) for i in range(depth)) + "  " * depth + "secret words\n"


def bullets(i: int) -> str:
    return "  " * i + "- level\n"


def ordered(i: int) -> str:
    return "   " * i + "1. level\n"


DEPTHS = {
    "lists on one line": lambda n: "- " * n + "secret words\n",
    "lists, one a line": lambda n: nested(n, bullets),
    "ordered lists, one a line": lambda n: (
        "".join(ordered(i) for i in range(n)) + "   " * n + "secret words\n"
    ),
    "quotes on one line": lambda n: "> " * n + "secret words\n",
    "quote and list in turn": lambda n: (
        "".join("> " if i % 2 else "- " for i in range(n)) + "secret words\n"
    ),
}


@pytest.mark.parametrize("shape", DEPTHS)
def test_text_a_hundred_containers_deep_is_delivered(shape):
    source = DEPTHS[shape](markdown_parse.NESTING_LIMIT)
    parsed = markdown_parse.parse(source.encode())
    assert any("secret words" in b["text"] for b in parsed["blocks"])
    assert uncovered(source, parsed) == []


@pytest.mark.parametrize("shape", DEPTHS)
def test_one_container_more_fails_the_source_and_names_the_limit(shape):
    with pytest.raises(ProcessingFailure) as caught:
        markdown_parse.parse(DEPTHS[shape](markdown_parse.NESTING_LIMIT + 1).encode())
    err = caught.value
    assert (err.cause, err.category, err.reason, err.retryable) == (
        "source", "source", "NESTING_LIMIT_EXCEEDED", False,
    )  # fmt: skip
    assert err.metadata["limit"] == "100"


def test_the_nesting_failure_names_the_line_of_the_container_past_the_limit():
    for source, line in (
        ("Intro.\n\n" + "> " * 101 + "x\n", "3"),
        (nested(101, bullets), "101"),
        ("- a\n  " + "> " * 100 + "x\n", "2"),  # the item on line 1, its 100 quotes on line 2
    ):
        with pytest.raises(ProcessingFailure) as caught:
            markdown_parse.parse(source.encode())
        assert caught.value.metadata == {"limit": "100", "line": line}, repr(source[:20])


def test_row_1_ten_lists_on_one_line_keep_their_text():
    assert block("- " * 10 + "secret words\n", 9)["text"] == "secret words"


def test_row_1_twelve_lists_indented_keep_their_text():
    assert block(nested(12, bullets), 11)["text"] == "level secret words"


def test_control_markdown_it_s_default_cap_drops_the_text_with_every_line_covered(monkeypatch):
    """What row 1 was: at markdown-it's default cap the text goes and COVERAGE sees nothing."""
    parser = markdown_parse._parser

    def capped():
        md = parser()
        md.options["maxNesting"] = 20
        return md

    monkeypatch.setattr(markdown_parse, "_parser", capped)
    source = "- " * 10 + "secret words\n"
    parsed = markdown_parse.parse(source.encode())
    assert uncovered(source, parsed) == []
    assert not any("secret" in b["text"] for b in parsed["blocks"])


def test_row_2_a_line_of_only_unicode_white_space_is_no_block():
    for space in ("　", " ", " ", "\u0085", "\x0b", "\x0c", "  \t"):
        source = f"第一段\n\n{space}\n\n第二段\n"
        assert blocks(source) == [
            ("#/texts/0", "text", [(1, 1)], None),
            ("#/texts/1", "text", [(5, 5)], None),
        ], repr(space)


def test_row_2_a_white_space_line_in_a_paragraph_keeps_the_paragraphs_text():
    source = "a\n \nb\n"
    assert blocks(source) == [("#/texts/0", "text", [(1, 1), (3, 3)], None)]
    assert block(source)["text"] == "a   b"


def test_every_block_but_a_picture_has_a_locator_when_white_space_surrounds_images():
    for source in ("![a](x.png) ![b](y.png)\n", "> 　\n", "-  \n", "# \n"):
        parsed = markdown_parse.parse(source.encode())
        assert all(b["locators"] for b in parsed["blocks"]), repr(source)
        assert uncovered(source, parsed) == []


def test_row_3_front_matter_may_end_with_the_yaml_document_end_marker():
    parsed = markdown_parse.parse(b"---\ntitle: X\n...\n# H\n")
    assert [(o["reason"], o["locators"]) for o in parsed["omitted"]] == [
        ("FRONT_MATTER", [{"kind": "markdown", "line_start": 1, "line_end": 3}])
    ]
    assert [(b["kind"], b["text"]) for b in parsed["blocks"]] == [("title", "H")]


def test_row_3_dashes_in_a_list_item_or_a_quote_or_with_words_are_no_front_matter():
    cases = (("- ---|\n-\n", "---|"), ("> ---\n> a\n> ---\n", "a"), ("--- x\na\n---\n", "a"))
    for source, text in cases:
        parsed = markdown_parse.parse(source.encode())
        assert parsed["omitted"] == [] or all(
            o["reason"] != "FRONT_MATTER" for o in parsed["omitted"]
        )
        assert any(text in b["text"] for b in parsed["blocks"]), source


def test_row_4_a_tab_after_a_quote_marker_and_its_space_reaches_the_next_tab_stop():
    assert blocks("> \t+\n") == [("#/texts/0", "list_item", [(1, 1)], None)]
    assert block("> \t+\n")["markdown"] == "> +"


def test_a_tab_in_a_nested_container_counts_from_the_source_lines_column():
    # ">" sits at column 2, so the tab after it reaches column 4 and is all the marker's space:
    # the code's line is its four columns, which the old count from the cut text made six.
    code = block("- >\t    code\n", 1)
    assert (code["kind"], code["text"], code["markdown"]) == ("code", "code", "  >     code")


def test_row_6_link_definitions_parse_in_linear_time():
    source = "".join(f"[l{i}]: http://e/{i}\n" for i in range(50_000)).encode()
    started = time.perf_counter()
    parsed = markdown_parse.parse(source)
    assert 0 <= time.perf_counter() - started <= 5
    assert len(parsed["omitted"]) == 50_000


def test_the_title_is_the_files_first_heading_only_when_it_is_level_1():
    assert [b["kind"] for b in markdown_parse.parse(b"## Overview\n\n# Guide\n")["blocks"]] == [
        "section_header",
        "section_header",
    ]


def test_a_tables_grid_splits_cells_as_gfm_and_its_markdown_stays_as_written():
    source = "| Command | Purpose |\n|---|---|\n| `ps aux | grep kp` | find |\n| 1 | 2 | 3 |\n"
    table = block(source)
    assert table["markdown"] == source.rstrip("\n")
    rows = [[c["text"] for c in table["grid"]["cells"] if c["row"] == r] for r in range(3)]
    # an unescaped | in a code span splits the cell; cells past the header's columns are dropped
    assert rows == [["Command", "Purpose"], ["`ps aux", "grep kp`"], ["1", "2"]]
    assert (table["grid"]["num_rows"], table["grid"]["num_cols"]) == (3, 2)


# --- pictures (§3.2 alt, title, source_target) ------------------------------------------------


def test_an_image_alone_on_a_paragraphs_middle_line_leaves_that_line_out():
    assert blocks("a\n![x](<my img.png>)\nb\n") == [
        ("#/texts/0", "text", [(1, 1), (3, 3)], None),
        ("#/pictures/0", "picture", [(2, 2)], "#/texts/0"),
    ]
    assert block("a\n![x](<my img.png>)\nb\n", 1)["source_target"] == "my%20img.png"


def test_an_images_line_counts_the_line_breaks_before_it_in_the_source():
    assert blocks("a `x\ny` <b\nc=1> ![i](i.png)\n")[1] == (
        "#/pictures/0",
        "picture",
        [(3, 3)],
        "#/texts/0",
    )


def test_picture_fields_are_present_only_when_the_source_gives_them():
    parsed = markdown_parse.parse(
        b'![](a.png) ![b](/c%20d.png "T") ![e][r] ![f](data:text/plain,x)\n\n[r]: \\\\x\n'
    )
    got = [
        {k: v for k, v in p.items() if k not in ("ref", "kind", "locators", "prefix")}
        for p in parsed["blocks"]
    ]
    assert got == [
        {"source_target": "a.png"},
        {"alt": "b", "title": "T", "source_target": "/c%20d.png"},
        {"alt": "e", "source_target": "%5Cx"},
        {"alt": "f", "source_target": "data:text/plain,x"},
    ]


def test_a_picture_in_a_list_item_carries_the_items_indentation_as_its_prefix():
    parsed = markdown_parse.parse(b"> 1. step\n>    ![w](w.png)\n")
    assert parsed["blocks"][1]["prefix"] == ">    "


# --- imports (design §6.1) -------------------------------------------------------------------


def heavy_imports(module: str) -> list[str]:
    """The docling, torch and pypdfium2 packages a fresh interpreter holds after importing it."""
    code = (
        f"import sys, {module}\n"
        "print(','.join(sorted({m.split('.')[0] for m in sys.modules} & "
        "{'docling', 'torch', 'pypdfium2'})))"
    )
    loaded = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    return [name for name in loaded.stdout.strip().split(",") if name]


def test_the_package_imports_no_docling_torch_or_pypdfium():
    assert heavy_imports("kp_canonicalization.methods.markdown_parse") == []


def test_control_the_pdf_parse_stage_is_seen_importing_them():
    assert "docling" in heavy_imports("kp_canonicalization.stages.parse")


# The CommonMark 0.31.2 specification's examples (https://spec.commonmark.org/0.31.2/spec.json,
# CC-BY-SA 4.0). A third-party document, so it stays out of git (docs/agents/branching.md): fetch
# it to this path with `curl -o docs/fixtures/commonmark/spec-0.31.2.json <url>`.
COMMONMARK = Path(__file__).parents[1] / "docs" / "fixtures" / "commonmark" / "spec-0.31.2.json"
COMMONMARK_SHA256 = "d431b29d97b6f73e69d547109cf5081578fac931e72afe95639ebe766c1b2a20"


def uncovered(source: str, parsed: dict) -> list[int]:
    """The non-blank lines of `source` (§3.4) that no block's or omitted range's locators hold."""
    held = {
        n
        for entry in parsed["blocks"] + parsed["omitted"]
        for loc in entry["locators"]
        for n in range(loc["line_start"], loc["line_end"] + 1)
    }
    lines = re.split(r"\r\n|\r|\n", source)
    # §3.4: a line of nothing but quote markers and white space (what str.strip removes) is blank
    return [n for n, line in enumerate(lines, 1) if line.replace(">", "").strip() and n not in held]


def test_every_commonmark_example_parses_with_every_non_blank_line_covered():
    if not COMMONMARK.exists():
        pytest.skip(f"{COMMONMARK} is absent: fetch the CommonMark spec.json (see above)")
    data = COMMONMARK.read_bytes()
    assert hashlib.sha256(data).hexdigest() == COMMONMARK_SHA256
    failures = {}
    for example in json.loads(data):
        source = example["markdown"]
        missing = uncovered(source, markdown_parse.parse(source.encode()))
        if missing:
            failures[example["example"]] = missing
    assert len(json.loads(data)) == 652
    assert failures == {}
