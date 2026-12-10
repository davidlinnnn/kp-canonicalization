"""markdown-mapping (#346): build() over markdown-parse's parsed document and a Processing Result
that stands in for the Markdown stages (#348, #349), and validate() over the content it builds;
the mapper's own guards for what the Markdown COVERAGE gives up (content spec §6)."""

import copy
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import unquote

import pytest

from kp_canonicalization.methods import markdown_mapping as mapping
from kp_canonicalization.methods import markdown_parse
from kp_canonicalization.ports.object_store import DictObjectStore
from kp_canonicalization.stages import ProcessingFailure
from tests.stages.test_markdown import (
    md_runtime,  # noqa: F401  a fixture
    start_input,
)
from tests.stages.test_markdown import parsed as stage_parsed

ROOT = Path(__file__).parents[1]
FIXTURES = Path(__file__).parent / "fixtures"
RUNBOOK = FIXTURES / "markdown-content" / "runbook.md"
EXPECTED = json.loads((FIXTURES / "markdown-content" / "runbook.content.json").read_text())
# The prototype's three documents (#311), then the self-made documents of #351's corpus: all in git.
DOCUMENTS = [
    RUNBOOK,
    *sorted((FIXTURES / "markdown-parse").glob("*.md")),
    *sorted((ROOT / "docs" / "validation" / "351" / "corpus").glob("*/*.md")),
]
READ = {".png": "image/png", ".jpg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
EXT = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}
UID = "doc_runbook"
REQUEST = {key: EXPECTED["revision"][key] for key in mapping.REVISION} | {
    "request_id": EXPECTED["revision"]["request_id"]
}
RUNBOOK_ITEM = "822a9d7648a490c94451e832c6a7dea3a9b2dda040874141a46dcb986c9d11eb"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def processed(main: bytes, attachments: dict[str, bytes]) -> tuple[dict, dict, DictObjectStore]:
    """(parse record, result, store) as the Markdown stages leave them (#348's parse.json, #349's
    result): each path target is the attachment of that path (one made up when absent), those of
    a read format registered once by sha256, and one Picture OCR result per distinct image naming
    its first use only. The real stages run in test_the_real_parse_stage_feeds_the_mapper."""
    document = markdown_parse.parse(main)
    store = DictObjectStore()
    files = [{"role": "main", "sha256": digest(main), "size": len(main),
              "media_type": "text/markdown", "custody_ref": "custody/main"}]  # fmt: skip
    images: dict[str, dict] = {}
    lines: dict[str, list[int]] = {"HTML_IMAGE_NOT_CAPTURED": document["html_image_lines"],
                                   "REMOTE_IMAGE_NOT_CAPTURED": [],
                                   "IMAGE_FORMAT_NOT_SUPPORTED": []}  # fmt: skip
    for block in document["blocks"]:
        if block["kind"] != "picture":
            continue
        line = block["locators"][0]["line_start"]
        if markdown_parse.URL.match(block["source_target"]):
            lines["REMOTE_IMAGE_NOT_CAPTURED"].append(line)
            continue
        path = unquote(block["source_target"])
        data = attachments.get(path, b"png-for-" + path.encode())
        media = READ.get(Path(path).suffix.lower(), "image/svg+xml")
        if digest(data) not in {f["sha256"] for f in files}:
            files.append({"role": "attachment", "sha256": digest(data), "size": len(data),
                          "media_type": media, "custody_ref": f"custody/{path}"})  # fmt: skip
        if media not in EXT:
            lines["IMAGE_FORMAT_NOT_SUPPORTED"].append(line)
            continue
        key = f"documents/{UID}/items/{RUNBOOK_ITEM}/attachments/{digest(data)}.{EXT[media]}"
        store.objects[key] = data
        entry = {"ref": key, "sha256": digest(data), "size": len(data), "media_type": media,
                 "pictures": []}  # fmt: skip
        images.setdefault(key, entry)["pictures"].append(block["ref"])
    parse = {
        "document": document,
        "images": list(images.values()),
        "limitations": [
            {"code": code, "detail": "lines " + ", ".join(map(str, sorted(set(found))))}
            for code, found in lines.items()
            if found
        ],
    }
    result = {
        "request": REQUEST | {"files": files},
        "profile": {
            "id": EXPECTED["processing"]["profile"],
            "status_rule": "v1",
            "methods": [m | {"module_digest": "9" * 64} for m in EXPECTED["processing"]["methods"]],
            "runtime_identity": {"python": "3.12", "build_id": "1-r1"},
        },  # fmt: skip
        "enrichments": [ocr(image["pictures"][0]) for image in images.values()],
    }
    return parse, result, store


def ocr(target: str, content: str = "halted_at  cursor") -> dict:
    return {
        "item_id": f"picture-ocr:{target}",
        "method_ref": {"id": "picture-ocr", "version": 1, "digest": "e" * 64},
        "scope": "item",
        "origin": "reconstruction",
        "target_refs": [target],
        "content": content,
        "evidence_refs": [],
        "status": "unverified",
        "status_reason": None,
        "signals": {},
    }


def attachments_of(document: Path) -> dict[str, bytes]:
    return {f"assets/{p.name}": p.read_bytes() for p in (document.parent / "assets").glob("*")}


async def mapped(document: Path) -> tuple[bytes, dict, DictObjectStore]:
    main = document.read_bytes()
    parse, result, store = processed(main, attachments_of(document))
    return main, await mapping.build(result, parse, store), store


def block(content: dict, ref: str) -> dict:
    return next(b for b in content["blocks"] if b["ref"] == ref)


# --- the content (spec §3, §4) ----------------------------------------------------------------


async def test_the_runbook_maps_to_its_hand_written_content():
    _, content, _ = await mapped(RUNBOOK)
    expected = copy.deepcopy(EXPECTED)
    assert content["source_files"] == expected.pop("source_files")
    assert {k: v for k, v in content.items() if k != "source_files"} == expected


@pytest.mark.parametrize("document", DOCUMENTS, ids=lambda p: p.stem)
async def test_each_document_in_git_passes_every_check(document):
    main, content, store = await mapped(document)
    await mapping.validate(content, main, store)


async def test_an_image_used_twice_is_one_artifact_and_its_enrichment_names_both_uses():
    _, content, _ = await mapped(FIXTURES / "markdown-parse" / "m1-sop.md")
    pictures = [b for b in content["blocks"] if b["kind"] == "picture"]
    assert len(pictures) == 2 and pictures[0]["image"] == pictures[1]["image"]
    assert len(content["artifacts"]) == 1
    assert content["artifacts"][0]["ref"].endswith(
        f"/attachments/{digest((FIXTURES / 'markdown-parse/assets/check.png').read_bytes())}.png"
    )
    assert [e["target_refs"] for e in content["enrichments"]] == [["#/pictures/0", "#/pictures/1"]]


async def test_the_limitations_are_the_documents_and_uncaptured_pictures_keep_targets():
    main = b"a <img src=x.png>\n\n![r](https://h/r.png) ![s](s.svg)\n\n![r2](//h/r.png)\n"
    parse, result, store = processed(main, {})
    content = await mapping.build(result, parse, store)
    assert content["limitations"] == [
        {"code": "HTML_IMAGE_NOT_CAPTURED", "scope": "document", "detail": "lines 1"},
        {"code": "REMOTE_IMAGE_NOT_CAPTURED", "scope": "document", "detail": "lines 3, 5"},
        {"code": "IMAGE_FORMAT_NOT_SUPPORTED", "scope": "document", "detail": "lines 3"},
    ]
    assert [(b["image"], b["markdown"]) for b in content["blocks"][1:3]] == [
        (None, "![r](https://h/r.png)"),
        (None, "![s](s.svg)"),
    ]
    await mapping.validate(content, main, store)


async def test_an_evidence_file_the_result_lists_stays_out_of_the_content():
    parse, result, store = processed(RUNBOOK.read_bytes(), attachments_of(RUNBOOK))
    crop = f"{'c' * 64}/crop.png"
    result["enrichments"][0]["evidence_refs"] = [f"documents/{UID}/items/{crop}"]
    store.objects[f"documents/{UID}/items/{crop}"] = b"crop"

    content = await mapping.build(result, parse, store)

    assert crop not in json.dumps(content)
    assert {a["kind"] for a in content["artifacts"]} == {"picture_image"}


@pytest.mark.parametrize("document", DOCUMENTS, ids=lambda p: p.stem)
async def test_the_real_parse_stage_feeds_the_mapper(document, ports, md_runtime):  # noqa: F811
    """#348's prepare and parse over the document and its real attachments, then build and
    validate: the parse record is the mapper's input as it stands."""
    main = document.read_bytes()
    files = {path: (data, READ.get(Path(path).suffix.lower(), "image/svg+xml"))
             for path, data in attachments_of(document).items()}  # fmt: skip
    _, parse = await stage_parsed(ports, md_runtime, main, files)
    start = json.loads(json.dumps(await start_input(ports, main, files)))
    result = {
        "request": start,
        "profile": {
            "id": "markdown@1",
            "status_rule": "v1",
            "methods": [],
            "runtime_identity": {"python": "3.12", "build_id": "test-r1"},
        },  # fmt: skip
        "enrichments": [ocr(image["pictures"][0]) for image in parse["images"]],
    }
    content = await mapping.build(result, parse, ports.store)
    await mapping.validate(content, main, ports.store)
    assert content["artifacts"] == sorted(
        [{"ref": image["ref"].removeprefix("documents/doc_1/items/"), "kind": "picture_image",
          "media_type": image["media_type"], "sha256": image["sha256"], "size": image["size"]}
         for image in parse["images"]], key=lambda a: a["ref"])  # fmt: skip


# --- the mapper's guards for what COVERAGE gives up (spec §6) ---------------------------------

CONTAINER = re.compile(r"^[ \t>]*")
IMAGE = re.compile(r"!\[[^\]]*\](\([^)]*\)|\[[^\]]*\])")
TARGET = re.compile(r"\]\([^)]*\)|\]\[[^\]]*\]")


def lines_of(source: str) -> list[str]:
    return re.split(r"\r\n|\r|\n", source)


def held(entry: dict) -> list[int]:
    return [n for loc in entry["locators"] for n in range(loc["line_start"], loc["line_end"] + 1)]


def normal(text: str) -> str:
    """Text without container markers, images, link targets and spacing: what a delivered block
    and its source lines must both say (a reference link is written inline, an image lifted)."""
    lines = [CONTAINER.sub("", line) for line in text.split("\n")]
    text = TARGET.sub("]", IMAGE.sub("", " ".join(lines)))
    return " ".join(re.sub(r"\[\s*\]", "", text).split())


def misdelivered(content: dict, source: str) -> list[str]:
    """Blocks whose markdown does not say what their source lines say: a text that differs from
    the source, a line delivered only in part, a range wider than its block. A list item with no
    first paragraph shares its marker's line, so only its marker is compared; the item after it
    on that line follows its markers (`- - a`), so only the line's end is compared."""
    lines, found = lines_of(source), []
    by_ref = {b["ref"]: b for b in content["blocks"]}
    for b in content["blocks"]:
        if b["kind"] == "picture":
            continue
        written = normal("\n".join(lines[n - 1] for n in held(b)))
        parent = by_ref.get(b.get("parent"), {})
        if b["kind"] == "list_item" and b["text"] == "":
            ok = written.startswith(normal(b["markdown"]))
        elif (
            parent.get("kind") == "list_item"
            and parent["text"] == ""
            and min(held(parent)) == min(held(b))
        ):
            ok = written.endswith(normal(b["markdown"]))
        else:
            ok = written == normal(b["markdown"])
        if not ok:
            found.append(b["ref"])
    return found


def delivered_twice(content: dict) -> list[int]:
    """Lines in the locators of two delivered blocks, other than the two sharings spec §6 allows:
    a picture with the block it was lifted from (or a sibling lifted from the same block), and a
    list item with no first paragraph with the block after its marker."""
    owners: dict[int, list[dict]] = {}
    for b in content["blocks"]:
        for n in held(b):
            owners.setdefault(n, []).append(b)
    twice = []
    for n, blocks in owners.items():
        others = [b for b in blocks if b["kind"] != "picture"]
        lifted_from = {b.get("parent") for b in blocks if b["kind"] == "picture"}
        chained = all(b.get("parent") == a["ref"] and a["kind"] == "list_item" and a["text"] == ""
                      for a, b in zip(others, others[1:], strict=False))  # fmt: skip
        if not chained or (len(others) == 0 and len(lifted_from) > 1):
            twice.append(n)
    return twice


def setext_read_as_breaks(content: dict, source: str) -> list[int]:
    """THEMATIC_BREAK ranges on a line of dashes right under a delivered paragraph's line: that
    line is a setext underline (CommonMark §4.3), which the form check cannot tell apart."""
    lines, text_lines = lines_of(source), set()
    for b in content["blocks"]:
        if b["kind"] == "text":
            text_lines |= set(held(b))
    return [
        n
        for o in content["omitted"]
        if o["reason"] == "THEMATIC_BREAK"
        for n in held(o)
        if re.fullmatch(r"-+[ \t]*", CONTAINER.sub("", lines[n - 1])) and n - 1 in text_lines
    ]


@pytest.mark.parametrize("document", DOCUMENTS, ids=lambda p: p.stem)
async def test_delivered_text_equals_the_source_and_no_line_is_delivered_in_part_or_twice(document):
    _, content, _ = await mapped(document)
    source = document.read_text()
    assert misdelivered(content, source) == []
    assert delivered_twice(content) == []
    assert setext_read_as_breaks(content, source) == []


async def test_the_allowed_sharings_of_a_line_are_not_counted_as_delivered_twice():
    main = b"1. ```\n   x\n   ```\n- - ![a](a.png) b ![c](c.png)\n\n![d](d.png) ![e](e.png)\n"
    parse, result, store = processed(main, {})
    content = await mapping.build(result, parse, store)
    assert delivered_twice(content) == []
    content["blocks"][1].pop("parent")  # the code no longer comes after the item's marker
    assert delivered_twice(content) == [1]


# --- controls: each change is caught by its check and passes without it -----------------------


async def passes_the_other_checks(content: dict, main: bytes, store, skip: str) -> None:
    mapping.check_content(content)
    if skip != "COVERAGE":
        mapping._coverage(content, main)


async def test_control_a_dropped_block_fails_coverage():
    main, content, store = await mapped(RUNBOOK)
    content["blocks"].remove(block(content, "#/texts/10"))
    await passes_the_other_checks(content, main, store, skip="COVERAGE")
    with pytest.raises(ProcessingFailure) as caught:
        await mapping.validate(content, main, store)
    assert caught.value.metadata == {"check": "COVERAGE", "detail": "line 27"}


async def test_control_a_range_widened_over_a_dropped_line_is_caught_by_the_text_guard():
    main, content, store = await mapped(RUNBOOK)
    content["blocks"].remove(block(content, "#/texts/10"))
    block(content, "#/texts/9")["locators"] = [{"kind": "markdown", "line_start": 26,
                                                "line_end": 27}]  # fmt: skip
    await mapping.validate(content, main, store)  # COVERAGE gives this up (spec §6)
    assert misdelivered(content, main.decode()) == ["#/texts/9"]


async def test_control_a_text_line_marked_as_a_thematic_break_fails_coverage():
    main, content, store = await mapped(RUNBOOK)
    content["blocks"].remove(block(content, "#/texts/10"))
    line_27 = [{"kind": "markdown", "line_start": 27, "line_end": 27}]
    content["omitted"].append({"ref": None, "reason": "THEMATIC_BREAK", "locators": line_27})
    await passes_the_other_checks(content, main, store, skip="COVERAGE")
    with pytest.raises(ProcessingFailure) as caught:
        await mapping.validate(content, main, store)
    assert caught.value.metadata == {"check": "COVERAGE", "detail": "THEMATIC_BREAK lines 27-27"}


async def test_control_a_setext_heading_read_as_a_paragraph_and_a_break_is_caught_by_its_guard():
    main = b"Steps\n-----\n\nDo it.\n"
    parse, result, store = processed(main, {})
    content = await mapping.build(result, parse, store)
    assert setext_read_as_breaks(content, main.decode()) == []
    heading = content["blocks"][0]
    heading |= {"kind": "text", "markdown": "Steps", "locators": [{"kind": "markdown",
                "line_start": 1, "line_end": 1}]}  # fmt: skip
    line_2 = [{"kind": "markdown", "line_start": 2, "line_end": 2}]
    content["omitted"].append({"ref": None, "reason": "THEMATIC_BREAK", "locators": line_2})
    await mapping.validate(content, main, store)  # COVERAGE cannot tell them apart (spec §6)
    assert misdelivered(content, main.decode()) == []
    assert setext_read_as_breaks(content, main.decode()) == [2]


async def test_control_an_attachment_whose_bytes_changed_fails_artifact():
    main, content, store = await mapped(RUNBOOK)
    key = f"documents/{UID}/items/{content['artifacts'][0]['ref']}"
    store.objects[key] = b"other"
    entry = content["artifacts"][0]
    await passes_the_other_checks(content, main, store, skip="ARTIFACT")
    with pytest.raises(ProcessingFailure) as caught:
        await mapping.validate(content, main, store)
    assert (caught.value.reason, caught.value.retryable) == ("ARTIFACT_MISMATCH", True)
    # The manifest agreeing with the changed bytes is still not an attachment of the request.
    entry.update(sha256=digest(b"other"), size=5)
    with pytest.raises(ProcessingFailure) as caught:
        await mapping.validate(content, main, store)
    assert caught.value.reason == "ARTIFACT_MISMATCH"


@pytest.mark.parametrize(
    "reason,lines,source",
    [
        ("FRONT_MATTER", (2, 4), "\n---\na: 1\n---\n"),
        ("FRONT_MATTER", (1, 2), "---\na: 1\n"),
        ("HTML_COMMENT", (1, 1), "<!-- c --> text\n"),
        ("LINK_DEFINITION", (1, 1), "[a] /u\n"),
        ("THEMATIC_BREAK", (1, 1), "-- \n"),
    ],
)
def test_a_range_without_its_reasons_form_fails_coverage(reason, lines, source):
    locators = [{"kind": "markdown", "line_start": lines[0], "line_end": lines[1]}]
    content = {"blocks": [], "omitted": [{"ref": None, "reason": reason, "locators": locators}]}
    with pytest.raises(ProcessingFailure) as caught:
        mapping._coverage(content, source.encode())
    assert caught.value.metadata["detail"] == f"{reason} lines {lines[0]}-{lines[1]}"


@pytest.mark.parametrize(
    "source",
    [
        "---\na: 1\n---\n",
        "----\na: 1\n-----  \n",
        "---\t\na: 1\n   ---\n",
        "---\r\na\r\n---\r\n",
        "---\ntitle: X\n...\n# H\n",
        "---\na: 1\n...  \n",
    ],
)
def test_every_front_matter_the_parser_omits_has_its_form(source):
    parsed = markdown_parse.parse(source.encode())
    assert [o["reason"] for o in parsed["omitted"]] == ["FRONT_MATTER"]
    mapping._coverage(parsed, source.encode())


def test_a_line_of_quote_markers_and_any_white_space_str_strip_removes_is_blank():
    source = "\u00a0\n> \u3000\n\u2028\u0085\x0b\x0c\n>\t\u00a0>\n"
    mapping._coverage({"blocks": [], "omitted": []}, source.encode())
    with pytest.raises(ProcessingFailure):
        mapping._coverage({"blocks": [], "omitted": []}, "\u00a0x\n".encode())


# The minimal inputs of #440's table, rows 1 to 4: each completes, its text delivered.
REVIEW_INPUTS = {
    "1: ten lists on one line": ("- " * 10 + "secret words\n", "secret words"),
    "1: twelve lists indented": (
        "".join("  " * i + "- level\n" for i in range(12)) + "  " * 12 + "secret words\n",
        "secret words",
    ),
    "2: an ideographic space line": ("第一段\n\n\u3000\n\n第二段\n", "第二段"),
    "2: a no-break space line in a paragraph": ("a\n\u00a0\nb\n", "b"),
    "3: front matter ended by ...": ("---\ntitle: X\n...\n# H\n", "H"),
    "3: dashes in a list item": ("- ---|\n-\n", "---|"),
    "4: a tab after a quote marker's space": ("> \t+\n", "+"),
    # found by tests/test_markdown_fuzz.py, of the same classes
    "2: a white space line before a paragraph's text": ("\u3000\n`x\n", "`x"),
    "2: a white space line after a list marker": ("- \u3000\nx\n", "x"),
    "2: a line the parser keeps but str.strip blanks": ("\x85\n)\n", ")"),
    "4: a tab before a quote marker": (">\n\t>+\n", "+"),
    "4: a tab after a third quote marker": (">\t> > \t-\n", "-"),
}


@pytest.mark.parametrize("row", REVIEW_INPUTS)
async def test_each_review_input_maps_and_validates_with_its_text_delivered(row):
    source, text = REVIEW_INPUTS[row]
    parse, result, store = processed(source.encode(), {})
    content = await mapping.build(result, parse, store)
    await mapping.validate(content, source.encode(), store)
    assert any(text in b.get("text", "") or text in b["markdown"] for b in content["blocks"])
    assert misdelivered(content, source) == []


async def test_one_image_used_5000_times_maps_and_validates_within_two_seconds():
    main = "\n\n".join(f"Step {i} ![a](a.png)" for i in range(5000)).encode()
    parse, result, store = processed(main, {"a.png": b"png"})
    (image,) = parse["images"]
    result["enrichments"] = [
        ocr(image["pictures"][0]) | {"item_id": f"x:{n}", "target_refs": image["pictures"]}
        for n in range(5)
    ]
    started = time.perf_counter()
    content = await mapping.build(result, parse, store)
    await mapping.validate(content, main, store)
    assert 0 <= time.perf_counter() - started <= 2
    assert [e["target_refs"] for e in content["enrichments"]] == [image["pictures"]] * 5


def test_ranges_in_containers_have_their_form_once_the_markers_are_removed():
    source = "> - ---\n> - <!-- a\n>   b -->\n- [l]:\n  /u\n- * * *\n"
    parsed = markdown_parse.parse(source.encode())
    assert [o["reason"] for o in parsed["omitted"]] == [
        "THEMATIC_BREAK", "HTML_COMMENT", "LINK_DEFINITION", "THEMATIC_BREAK",
    ]  # fmt: skip
    mapping._coverage(parsed, source.encode())


# --- the body Markdown parsed again (spec §3.2) -----------------------------------------------

QUOTED = re.compile(r"[ \t]*(?:(?:\d{1,9}[.)]|[-+*])[ \t]+)*>")
MARKER_ALONE = re.compile(r"[ >]*(?:\d{1,9}[.)]|[-+*])")


def body(content: dict) -> str:
    return "\n\n".join(b["markdown"] for b in content["blocks"])


def shape(blocks: list[dict]) -> list[tuple]:
    """(kind, text or alt, index of the containing block) per block. A picture's container is the
    list item its lifted-from block is in: lifting is `parent`'s to say (spec §3.2)."""
    index = {b["ref"]: i for i, b in enumerate(blocks)}
    by_ref = {b["ref"]: b for b in blocks}
    rows = []
    for b in blocks:
        parent = b.get("parent")
        if b["kind"] == "picture" and parent and by_ref[parent]["kind"] != "list_item":
            parent = by_ref[parent].get("parent")
        rows.append((b["kind"], b.get("text", b.get("alt", "")), index.get(parent)))
    return rows


def reparse_differences(content: dict, source: str) -> list[str]:
    """How the body Markdown, parsed again, differs from the blocks, beyond the nesting and the
    table images spec §3.2 lets differ: the nesting of a block in a block quote or under a list
    item whose `markdown` is its marker alone, and an image lifted from a table cell, there
    twice. Kind and text differences (§3.2's other classes) are reported, not excused."""
    lines, blocks = lines_of(source), content["blocks"]
    by_ref = {b["ref"]: b for b in blocks}

    def free(b: dict) -> bool:  # its nesting is one §3.2 names as not kept
        if QUOTED.match(lines[b["locators"][0]["line_start"] - 1]):
            return True
        while (b := by_ref.get(b.get("parent", ""), {})) and b:
            if b["kind"] == "list_item" and MARKER_ALONE.fullmatch(b["markdown"]):
                return True
        return False

    rows, want, frees, position = shape(blocks), [], [], {}
    for i, b in enumerate(blocks):
        position[i] = len(want)
        lifted = [j for j, x in enumerate(blocks) if x.get("parent") == b["ref"]
                  and x["kind"] == "picture" and b["kind"] == "table"]  # fmt: skip
        for j in [i, *lifted]:  # a table's images, lifted again from its markdown, follow it
            kind, text, parent = rows[j]
            want.append((kind, text, None if parent is None else position[parent]))
            frees.append(free(b) if j == i else False)
    got = shape(markdown_parse.parse(body(content).encode())["blocks"])
    if [(k, t) for k, t, _ in want] != [(k, t) for k, t, _ in got]:
        return ["kinds or texts"]
    return [
        f"nesting of block {i}"
        for i, ((_, _, p), (_, _, q), f) in enumerate(zip(want, got, frees, strict=True))
        if p != q and not f
    ]


@pytest.mark.parametrize(
    "source",
    [
        "1.\n       code\n",  # marker alone: the code keeps the item's columns
        "- a\n\n[l]: /u\n\n    code\n",  # into the list: the omitted definition ended it
        "- a\n\n***\n\n    code\n",  # into the list: so did the omitted break
        ">  step\nnext\n==\n",  # lazy line: quoted, its underline makes a heading
        "![t](<https://h/u(v>)\n",  # not captured: an unbalanced parenthesis in the target
    ],
)
async def test_each_class_spec_32_names_is_seen_as_a_kind_or_text_difference(source):
    parse, result, store = processed(source.encode(), {})
    content = await mapping.build(result, parse, store)
    assert reparse_differences(content, source) == ["kinds or texts"]


@pytest.mark.parametrize("document", DOCUMENTS, ids=lambda p: p.stem)
async def test_the_body_markdown_parses_back_to_the_same_kinds_texts_and_nesting(document):
    _, content, _ = await mapped(document)
    assert reparse_differences(content, document.read_text()) == []


# --- the CommonMark specification's examples (test_markdown_parse.py has the file's rules) -----

COMMONMARK = ROOT / "docs" / "fixtures" / "commonmark" / "spec-0.31.2.json"
# Examples whose body Markdown parses back otherwise, each in a class spec §3.2 names.
REPARSED_OTHERWISE = {
    # Under a list item whose markdown is its marker alone, a block is read outside the item.
    7: "marker alone", 175: "marker alone", 273: "marker alone", 274: "marker alone",
    278: "marker alone", 299: "marker alone", 300: "marker alone",
    # A block after a list, indented as far as an item's content in the body Markdown.
    257: "into the list", 309: "into the list", 313: "into the list",
    # A lazy continuation line, written with its block's prefix.
    93: "lazy line", 312: "lazy line",
}  # fmt: skip


def commonmark_examples() -> list[dict]:
    if not COMMONMARK.exists():
        pytest.skip(f"{COMMONMARK} is absent: see test_markdown_parse.py")
    return json.loads(COMMONMARK.read_bytes())


async def test_no_commonmark_example_ends_canonical_invalid_and_only_the_named_reparse_otherwise():
    examples = commonmark_examples()
    otherwise, misdelivered_twice = set(), {}
    for example in examples:
        main = example["markdown"].encode()
        parse, result, store = processed(main, {})
        content = await mapping.build(result, parse, store)
        await mapping.validate(content, main, store)
        if twice := delivered_twice(content):
            misdelivered_twice[example["example"]] = twice
        if reparse_differences(content, example["markdown"]):
            otherwise.add(example["example"])
    assert len(examples) == 652
    assert misdelivered_twice == {}
    assert otherwise == set(REPARSED_OTHERWISE)
