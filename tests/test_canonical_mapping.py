"""The canonical-mapping seam (#81; docs/design/knowledge-platform-canonical-content-spec.md):
build() over a docling document made with docling-core's own API, and validate() over the
content it builds, changed one way per check."""

import copy
import hashlib
import json
from pathlib import Path

import pytest
from docling_core.types.doc.base import BoundingBox, CoordOrigin, Size
from docling_core.types.doc.common.content_layer import ContentLayer
from docling_core.types.doc.common.reference import ProvenanceItem
from docling_core.types.doc.document import DoclingDocument
from docling_core.types.doc.items.table.table_data import TableCell, TableData
from docling_core.types.doc.labels import DocItemLabel, GroupLabel

from kp_canonicalization.methods import canonical_mapping as mapping
from kp_canonicalization.ports.object_store import DictObjectStore
from kp_canonicalization.stages import ProcessingFailure

UID = "doc_7"
ITEMS = f"documents/{UID}/items/"
PAGE_KEY, PICTURE_KEY, CROP_KEY = "a" * 64, "b" * 64, "c" * 64
PAGE_PNG, PICTURE_PNG, CROP_PNG = b"page-png", b"picture-png", b"crop-png"
DESCRIPTION = "A generated description of the bar chart"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def prov(top: float) -> ProvenanceItem:
    box = BoundingBox(l=72, t=top, r=300, b=top - 10, coord_origin=CoordOrigin.BOTTOMLEFT)
    return ProvenanceItem(page_no=1, bbox=box, charspan=(0, 1))


def cell(text: str, row: int, col: int, cols: int = 1, header: bool = False) -> TableCell:
    return TableCell(text=text, start_row_offset_idx=row, end_row_offset_idx=row + 1,
                     start_col_offset_idx=col, end_col_offset_idx=col + cols, col_span=cols,
                     column_header=header)  # fmt: skip


def document() -> dict:
    doc = DoclingDocument(name="paper")
    doc.add_page(page_no=1, size=Size(width=612, height=792))
    doc.add_text(DocItemLabel.PAGE_HEADER, "Running head", prov=prov(780),
                 content_layer=ContentLayer.FURNITURE)  # fmt: skip  # texts/0
    doc.add_title("A paper", prov=prov(760))  # texts/1
    doc.add_heading("Method", level=1, prov=prov(740))  # texts/2
    doc.add_text(DocItemLabel.TEXT, "", orig="native words of a node", prov=prov(720))  # texts/3
    picture = doc.add_picture(prov=prov(600))  # pictures/0
    doc.add_text(DocItemLabel.TEXT, "axis label", parent=picture, prov=prov(590))  # texts/4
    caption = doc.add_text(DocItemLabel.CAPTION, "Figure 1: bars", parent=picture,
                           prov=prov(500))  # fmt: skip  # texts/5
    picture.captions.append(caption.get_ref())
    spanning = TableData(num_rows=2, num_cols=2, table_cells=[
        cell("Group", 0, 0, cols=2, header=True), cell("a", 1, 0), cell("b", 1, 1)])  # fmt: skip
    table = doc.add_table(data=spanning, prov=prov(400))  # tables/0
    table_caption = doc.add_text(DocItemLabel.CAPTION, "Table 1: spans", parent=table,
                                 prov=prov(300))  # fmt: skip  # texts/6
    table.captions.append(table_caption.get_ref())
    simple = TableData(num_rows=2, num_cols=2, table_cells=[
        cell("k", 0, 0, header=True), cell("v", 0, 1, header=True),
        cell("1", 1, 0), cell("2", 1, 1)])  # fmt: skip
    doc.add_table(data=simple, prov=prov(250))  # tables/1
    doc.add_text(DocItemLabel.FORMULA, "x = y + 1", prov=prov(200))  # texts/7
    doc.add_code("for i in x:\n    f(i)", prov=prov(150))  # texts/8
    items = doc.add_group(label=GroupLabel.LIST, name="list")  # groups/0: a container, no prov
    doc.add_list_item("first point", parent=items, prov=prov(100))  # texts/9
    doc.add_code("You are a judge.", parent=picture, prov=prov(560))  # texts/10: a boxed prompt
    return doc.export_to_dict()


def table(*rows: tuple[str, ...]) -> dict:
    """table-status content (spec §3.3): docling's HTML and the native grid, first row a header."""
    cells = [
        {"row": r, "col": c, "row_span": 1, "col_span": 1, "text": text,
         "column_header": r == 0, "row_header": False}
        for r, row in enumerate(rows) for c, text in enumerate(row)
    ]  # fmt: skip
    grid = {"num_rows": len(rows), "num_cols": len(rows[0]), "cells": cells}
    return {"html": "<table>…</table>", "grid": grid}


# The scores read under the wrong model: d3 judged the table unfaithful to its page (#84 U2).
WRONGLY_ASSOCIATED = table(("Model", "Score"), ("A", "0.9"), ("B", "0.4"))
D3_SIGNALS = {"d3": {"question": "Q2", "score": 0.14, "p": 0.012, "t_d": 0.31,
                     "model": "vllm-sr/d3-mini", "revision": "bd0090dd"}}  # fmt: skip


def enrichment(item_id: str, method: str, target: str, content, **fields) -> dict:
    return {
        "item_id": item_id,
        "result_ref": f"{ITEMS}{'d' * 64}/outcome.json",
        "method_ref": {"id": method, "version": 1, "digest": "e" * 64},
        "scope": "document" if target == "#" else "item",
        "origin": "interpretation" if method in ("picture-interpretation", "document-summary")
        else "reconstruction",
        "target_refs": [target],
        "input_refs": [f"{ITEMS}{PAGE_KEY}/pages/1.png"],
        "content": content,
        "evidence_refs": [],
        "status": "unverified",
        "status_reason": None,
        "signals": {},
        "provider_artifact_ref": f"{ITEMS}{'d' * 64}/response.json",
        "reused": False,
    } | fields  # fmt: skip


def result() -> dict:
    page = f"{ITEMS}{PAGE_KEY}/pages/{hashlib.sha256(PAGE_PNG).hexdigest()}.png"
    picture = f"{ITEMS}{PICTURE_KEY}/pictures/{hashlib.sha256(PICTURE_PNG).hexdigest()}.png"
    summary = {
        "overview": [{"text": "It measures bars.", "evidence": [{"section_id": "#/texts/2"}]},
                     {"text": "量測長條。", "evidence": [{"section_id": "#/texts/2"}]}],
        "overview_text": "It measures bars. 量測長條。",
        "sections": [{"section_id": "#/texts/2", "heading": "Method",
                      "sentences": [{"text": "Bars."}]}],
    }  # fmt: skip
    return {
        "schema": "pdf-processing-result/v1",
        "request": {
            "request_id": "req_0123456789abcdef0123456789abcdef",
            "document_uid": UID,
            "source_revision_id": "srv_7",
            "adopted_version": "paper-pdf@1",
            "adoption_sequence": 3,
            "files": [
                {
                    "role": "main",
                    "custody_ref": "s3://kp-custody/custody/f",
                    "sha256": "f" * 64,
                    "size": 10,
                    "media_type": "application/pdf",
                }
            ],
        },  # fmt: skip
        "profile": {
            "id": "paper-pdf@1",
            "status_rule": "v1",
            "methods": [
                {
                    "id": "canonical-mapping",
                    "version": 1,
                    "components": [],
                    "module_digest": "9" * 64,
                }
            ],
            "runtime_identity": {"python": "3.12", "docling_slim": "2.132.0", "build_id": "1-r1"},
        },  # fmt: skip
        "outcome": "complete",
        "native": {
            "assembly_ref": f"{ITEMS}{PICTURE_KEY}/assembly.json",
            "page_groups": [],
            "page_images": [
                {"page": 1, "ref": page, "sha256": hashlib.sha256(PAGE_PNG).hexdigest()}
            ],
            "picture_images": [
                {
                    "picture_id": "#/pictures/0",
                    "page": 1,
                    "bbox": {},
                    "ref": picture,
                    "sha256": hashlib.sha256(PICTURE_PNG).hexdigest(),
                }
            ],
        },  # fmt: skip
        "inventory": {"ref": "inv", "counts": {}},
        "enrichments": [
            enrichment("picture-ocr:#/pictures/0", "picture-ocr", "#/pictures/0", "12 34"),
            enrichment(
                "picture-interpretation:#/pictures/0/description",
                "picture-interpretation",
                "#/pictures/0",
                DESCRIPTION,
            ),
            enrichment(
                "table-status:#/tables/0",
                "table-status",
                "#/tables/0",
                WRONGLY_ASSOCIATED,
                status="disputed",
                status_reason="TABLE_D3_UNFAITHFUL",
                signals=D3_SIGNALS,
            ),
            enrichment(
                "table-status:#/tables/1",
                "table-status",
                "#/tables/1",
                table(("k", "v"), ("a", "1")),
            ),
            enrichment(
                "formula:#/texts/7",
                "formula",
                "#/texts/7",
                "x = y + 1 \\quad",
                status="disputed",
                status_reason="FORMULA_NATIVE_MISMATCH",
                evidence_refs=[f"{ITEMS}{CROP_KEY}/crop.png"],
            ),
            enrichment("code:#/texts/8", "code", "#/texts/8", "for i in x:\n    f(i)"),
            enrichment("code:#/texts/10", "code", "#/texts/10", "You are a judge."),
            enrichment("document-summary:#", "document-summary", "#", summary),
        ],  # fmt: skip
        "limitations": [
            {"code": "NO_TEXT_LAYER_PAGES", "scope": "document", "detail": "pages 3"},
        ],
    }


@pytest.fixture
def store() -> DictObjectStore:
    store = DictObjectStore()
    native = result()["native"]
    store.objects[native["page_images"][0]["ref"]] = PAGE_PNG
    store.objects[native["picture_images"][0]["ref"]] = PICTURE_PNG
    store.objects[f"{ITEMS}{CROP_KEY}/crop.png"] = CROP_PNG
    return store


async def built(store) -> dict:
    return json.loads(json.dumps(await mapping.build(result(), document(), store)))


def block(content: dict, ref: str) -> dict:
    return next(b for b in content["blocks"] if b["ref"] == ref)


# --- build: one test per row of #81 scope §2 --------------------------------------------------


async def test_blocks_follow_reading_order_and_render_the_body_markdown(store):
    content = await built(store)

    assert [b["ref"] for b in content["blocks"]] == [
        "#/texts/1", "#/texts/2", "#/texts/3", "#/pictures/0", "#/texts/5",
        "#/tables/0", "#/texts/6", "#/tables/1", "#/texts/7", "#/texts/8", "#/texts/9",
    ]  # fmt: skip
    assert block(content, "#/texts/9")["markdown"] == "- first point"
    assert [b["markdown"] for b in content["blocks"][:2]] == ["# A paper", "## Method"]
    box = {"l": 72.0, "t": 760.0, "r": 300.0, "b": 750.0}
    assert block(content, "#/texts/1")["locators"] == [{"kind": "pdf", "page": 1, "bbox": box}]
    assert content["pages"] == [{"page": 1, "width": 612.0, "height": 792.0,
                                 "image": content["artifacts"][0]["ref"]}]  # fmt: skip


async def test_a_box_docling_gives_from_the_top_left_is_delivered_from_the_bottom_left(store):
    doc = document()
    doc["texts"][1]["prov"][0]["bbox"] = {"l": 72.0, "t": 220.2, "r": 300.0, "b": 230.2,
                                          "coord_origin": "TOPLEFT"}  # fmt: skip

    content = await mapping.build(result(), doc, store)

    box = block(content, "#/texts/1")["locators"][0]["bbox"]
    assert box == {"l": 72.0, "t": pytest.approx(571.8), "r": 300.0, "b": pytest.approx(561.8)}
    assert box["t"] > box["b"]


async def test_an_empty_text_delivers_orig_marked_role_uncertain(store):
    content = await built(store)

    node = block(content, "#/texts/3")
    assert (node["text"], node["role_uncertain"], node["markdown"]) == (
        "native words of a node", True, "native words of a node",
    )  # fmt: skip
    assert block(content, "#/texts/1")["role_uncertain"] is False


async def test_text_inside_a_picture_is_its_native_text_and_its_caption_a_block(store):
    content = await built(store)

    picture = block(content, "#/pictures/0")
    assert [(t["ref"], t["text"]) for t in picture["native_text"]] == [
        ("#/texts/4", "axis label"), ("#/texts/10", "You are a judge."),
    ]  # fmt: skip
    assert picture["markdown"] == f"![]({picture['image']})"
    assert "axis label" not in "\n\n".join(b["markdown"] for b in content["blocks"])
    assert block(content, "#/texts/5")["kind"] == "caption"


async def test_a_spanning_table_is_html_once_and_a_simple_one_markdown_without_captions(store):
    content = await built(store)

    spanning = block(content, "#/tables/0")["markdown"]
    assert spanning.startswith("<table>")
    assert spanning.count("Group") == 1 and 'colspan="2"' in spanning
    simple = block(content, "#/tables/1")["markdown"]
    assert [c.strip() for c in simple.splitlines()[0].split("|")[1:3]] == ["k", "v"]
    assert "Table 1" not in spanning + simple  # the caption is its own block
    assert "text" not in block(content, "#/tables/0")


async def test_generated_content_is_only_in_the_pictures_supplement(store):
    content = await built(store)

    body = json.dumps(content["blocks"])
    assert DESCRIPTION not in body and "12 34" not in body
    supplement = [e["item_id"] for e in content["enrichments"]
                  if e["target_refs"] == ["#/pictures/0"]]  # fmt: skip
    assert supplement == ["picture-ocr:#/pictures/0",
                          "picture-interpretation:#/pictures/0/description"]  # fmt: skip


async def test_formula_and_code_take_their_enrichment_and_keep_the_native_text(store):
    content = await built(store)

    formula = block(content, "#/texts/7")
    assert formula["markdown"] == "$$\nx = y + 1 \\quad\n$$"
    assert formula["text"] == "x = y + 1"
    assert block(content, "#/texts/8")["markdown"] == "```\nfor i in x:\n    f(i)\n```"


async def test_a_table_known_to_be_wrongly_associated_keeps_its_grid_and_status(store):
    content = await built(store)

    table = next(e for e in content["enrichments"] if e["item_id"] == "table-status:#/tables/0")
    assert table == {
        "item_id": "table-status:#/tables/0",
        "method_ref": {"id": "table-status", "version": 1},
        "scope": "item",
        "origin": "reconstruction",
        "target_refs": ["#/tables/0"],
        "content": {"grid": WRONGLY_ASSOCIATED["grid"]},  # no model, metric or value association
        "status": "disputed",  # delivered all the same (#84 U2)
        "status_reason": "TABLE_D3_UNFAITHFUL",
    }


async def test_a_result_s_evidence_digests_and_runtime_stay_out_of_the_content(store):
    content = await built(store)

    formula = next(e for e in content["enrichments"] if e["item_id"] == "formula:#/texts/7")
    assert set(formula) == {"item_id", "method_ref", "scope", "origin", "target_refs",
                            "content", "status", "status_reason"}  # fmt: skip
    assert content["processing"] == {
        "profile": "paper-pdf@1",
        "status_rule": "v1",
        "methods": [{"id": "canonical-mapping", "version": 1, "components": []}],
    }
    assert f"{CROP_KEY}/crop.png" not in json.dumps(content)
    assert "documents/" not in json.dumps(content)


async def test_the_documents_limitation_and_furniture_left_out_by_rule(store):
    content = await built(store)

    assert content["limitations"] == [
        {"code": "NO_TEXT_LAYER_PAGES", "scope": "document", "detail": "pages 3"}
    ]
    assert content["omitted"] == [{"ref": "#/texts/0", "reason": "FURNITURE"}]
    assert "Running head" not in json.dumps(content["blocks"])


async def test_every_referenced_artifact_is_in_the_manifest_with_its_digest_and_size(store):
    content = await built(store)

    page = result()["native"]["page_images"][0]["ref"].removeprefix(ITEMS)
    picture = result()["native"]["picture_images"][0]["ref"].removeprefix(ITEMS)
    assert content["artifacts"] == [
        {"ref": page, "kind": "page_image", "media_type": "image/png",
         "sha256": hashlib.sha256(PAGE_PNG).hexdigest(), "size": len(PAGE_PNG)},
        {"ref": picture, "kind": "picture_image", "media_type": "image/png",
         "sha256": hashlib.sha256(PICTURE_PNG).hexdigest(), "size": len(PICTURE_PNG)},
    ]  # fmt: skip
    assert [a["ref"] for a in content["artifacts"]] == sorted(
        a["ref"] for a in content["artifacts"]
    )
    assert content["revision"]["canonical_revision_id"] == "crv_0123456789abcdef0123456789abcdef"


async def test_a_pdf_s_attachment_is_listed_in_source_files_and_adds_no_content(store):
    with_attachment = result()
    with_attachment["request"]["files"].insert(0, {
        "role": "attachment", "custody_ref": "s3://kp-custody/custody/a", "sha256": "a" * 64,
        "size": 4, "media_type": "image/png"})  # fmt: skip

    content = json.loads(json.dumps(await mapping.build(with_attachment, document(), store)))

    assert [(f["role"], f["sha256"]) for f in content["source_files"]] == [
        ("attachment", "a" * 64),
        ("main", "f" * 64),
    ]
    alone = await built(store)
    assert {k: v for k, v in content.items() if k != "source_files"} == {
        k: v for k, v in alone.items() if k != "source_files"
    }
    await mapping.validate(content, with_attachment, document(), store)


# --- validate: each check has a candidate that fails it (spec §6) ----------------------------


async def test_the_built_content_passes_validation(store):
    await mapping.validate(await built(store), result(), document(), store)


async def test_a_summary_with_no_text_is_delivered_empty_and_passes(store):
    # A short document, such as the adoption gate's test file: no section reaches the target.
    short = result()
    short["enrichments"][-1] |= {"content": "", "status_reason": "NO_TEXT"}
    content = json.loads(json.dumps(await mapping.build(short, document(), store)))

    await mapping.validate(content, short, document(), store)

    assert content["enrichments"][-1]["content"] == ""


async def test_a_body_node_v1_does_not_map_fails_coverage_before_any_content(store):
    # docling's key-value and form regions: not produced for paper-pdf@1, never delivered empty.
    doc = document()
    region = {"self_ref": "#/key_value_items/0", "parent": {"$ref": "#/body"}, "children": [],
              "content_layer": "body", "label": "key_value_region", "prov": [],
              "graph": {"cells": [], "links": []}}  # fmt: skip
    doc["key_value_items"] = [region]
    doc["body"]["children"].append({"$ref": "#/key_value_items/0"})

    with pytest.raises(ProcessingFailure) as failed:
        await mapping.build(result(), doc, store)

    assert (failed.value.reason, failed.value.metadata) == (
        "CANONICAL_INVALID", {"check": "COVERAGE", "detail": "#/key_value_items/0"},
    )  # fmt: skip


def grouped(content: dict, merged: str = "#/texts/3", sentences: list | None = None) -> None:
    """The summary's "Method" section with the section merged into it (#373) listed after it."""
    summary = content["enrichments"][-1]["content"]
    summary["sections"][0]["merged"] = [{"section_id": merged}]
    summary["sections"].append({"section_id": "#/texts/3", "heading": "Results",
                                "sentences": sentences or []})  # fmt: skip


async def test_a_summary_section_that_lists_the_sections_merged_into_it_passes(store):
    content = broken(await built(store), grouped)

    await mapping.validate(content, result(), document(), store)


def broken(content: dict, change) -> dict:
    copied = copy.deepcopy(content)
    change(copied)
    return copied


CHANGES = {
    "SCHEMA": [
        lambda c: c.update(extra=1),
        lambda c: c["limitations"][0].update(scope="profile"),  # method-level: spec §3.5 (#516)
        lambda c: c["enrichments"][0].update(status="failed"),
        lambda c: c["enrichments"][0].update(status="verified"),
        lambda c: block(c, "#/tables/0").update(text="cells"),
        lambda c: block(c, "#/pictures/0").update(image=None),  # a picture without its image
        lambda c: block(c, "#/texts/1")["locators"][0].pop("kind"),
        # a box left from the top left: its top below its bottom (spec §3.2)
        lambda c: block(c, "#/texts/1")["locators"][0]["bbox"].update(t=700.0),
        lambda c: c["enrichments"][2]["content"].update(association={"A": "0.9"}),
        lambda c: c["enrichments"][2]["content"]["grid"]["cells"][0].pop("row_span"),
        lambda c: c["enrichments"][-1]["content"]["sections"][0]["sentences"][0].pop("text"),
        lambda c: grouped(c) or c["enrichments"][-1]["content"]["sections"][0]["merged"][0].update(
            heading="Results"),
        lambda c: c["enrichments"][-1]["content"]["sections"][0].update(merged=[]),
        # overview_text (#383) missing, or not the overview's sentences joined by spec §3.3's rule
        lambda c: c["enrichments"][-1]["content"].pop("overview_text"),
        lambda c: c["enrichments"][-1]["content"].update(
            overview_text="It measures bars.量測長條。"),
        lambda c: c["enrichments"][-1]["content"]["overview"].pop(),
    ],
    "REFERENCE_FORM": [
        lambda c: [a.update(ref=ITEMS + a["ref"]) for a in c["artifacts"]]
        and c["pages"][0].update(image=ITEMS + c["pages"][0]["image"]),
        lambda c: block(c, "#/pictures/0").update(image=f"{PICTURE_KEY}/../x.png"),
    ],
    "REFERENCE_UNLISTED": [
        lambda c: c["artifacts"].pop(),
        lambda c: c["artifacts"].append({**c["artifacts"][0], "ref": f"{CROP_KEY}/other.png"}),
    ],
    "REFERENCE_UNRESOLVED": [
        lambda c: c["enrichments"][0].update(target_refs=["#/pictures/9"]),
        lambda c: c["enrichments"][-1]["content"]["sections"][0].update(section_id="#/texts/99"),
        # a merged section (#373) not listed, with sentences, the section itself, or merged twice
        lambda c: grouped(c, merged="#/texts/5"),
        lambda c: grouped(c, sentences=[{"text": "Bars rose."}]),
        lambda c: grouped(c, merged="#/texts/2"),
        lambda c: grouped(c) or c["enrichments"][-1]["content"]["sections"][0]["merged"].append(
            {"section_id": "#/texts/3"}),
        # a merged section with its own merged list
        lambda c: grouped(c) or c["enrichments"][-1]["content"]["sections"][0].update(
            sentences=[]) or c["enrichments"][-1]["content"]["sections"][1].update(
            merged=[{"section_id": "#/texts/2"}]),
        lambda c: c["enrichments"].pop(3),  # tables/1 would have no status
        lambda c: c["blocks"].append(copy.deepcopy(c["blocks"][0])),
    ],
    "COVERAGE": [
        lambda c: c["blocks"].pop(2),  # a paragraph dropped
        lambda c: block(c, "#/texts/2").update(text="Methods"),  # a native text changed
        lambda c: block(c, "#/pictures/0")["native_text"].append(
            {**block(c, "#/pictures/0")["native_text"][0], "ref": "#/texts/1"}),  # delivered twice
        lambda c: c["omitted"].clear(),  # furniture neither delivered nor left out
        lambda c: c["omitted"].append({"ref": "#/texts/2", "reason": "FURNITURE"}),
        lambda c: c["omitted"].append({"ref": None, "reason": "FRONT_MATTER", "locators": [
            {"kind": "markdown", "line_start": 1, "line_end": 3}]}),  # a source range: no PDF rule
    ],
}  # fmt: skip


@pytest.mark.parametrize(
    "check,change",
    [(check, change) for check, changes in CHANGES.items() for change in changes],
    ids=[f"{check}-{n}" for check, changes in CHANGES.items() for n in range(len(changes))],
)
async def test_a_candidate_that_breaks_a_check_fails_it_not_retryable(store, check, change):
    content = broken(await built(store), change)

    with pytest.raises(ProcessingFailure) as caught:
        await mapping.validate(content, result(), document(), store)

    failure = caught.value
    assert (failure.cause, failure.category, failure.reason, failure.retryable) == (
        "platform", "method", "CANONICAL_INVALID", False,
    )  # fmt: skip
    assert failure.metadata["check"] == check


# Each field #512 removed, added back to valid content, and the end of the SCHEMA detail that
# names it. The old checks passed each of these values (docs/validation/512/old_controls.txt).
TABLE = 2  # the table-status entry of #/tables/0
REMOVED = {
    "bbox.unit": (".bbox.unit", lambda c: block(c, "#/texts/1")["locators"][0]["bbox"].update(
        unit="pt")),
    "bbox.coord_origin": (".bbox.coord_origin", lambda c: block(c, "#/texts/1")["locators"][0][
        "bbox"].update(coord_origin="BOTTOMLEFT")),
    "native_text bbox.unit": (".bbox.unit", lambda c: block(c, "#/pictures/0")["native_text"][0][
        "locators"][0]["bbox"].update(unit="pt")),
    "table-status html": (".content.html", lambda c: c["enrichments"][TABLE]["content"].update(
        html="<table/>")),
    "method_ref.digest": (".method_ref.digest", lambda c: c["enrichments"][0]["method_ref"].update(
        digest="e" * 64)),
    "module_digest": (".module_digest", lambda c: c["processing"]["methods"][0].update(
        module_digest="9" * 64)),
    "runtime_identity": ("processing.runtime_identity", lambda c: c["processing"].update(
        runtime_identity={"python": "3.12", "build_id": "1-r1"})),
    "evidence_refs": (".evidence_refs", lambda c: c["enrichments"][0].update(evidence_refs=[])),
    "signals": (".signals", lambda c: c["enrichments"][TABLE].update(signals=D3_SIGNALS)),
    "an evidence artifact": (".kind", lambda c: c["artifacts"].append(
        {**c["artifacts"][0], "ref": f"{CROP_KEY}/crop.png", "kind": "evidence"})),
}  # fmt: skip


@pytest.mark.parametrize("field", REMOVED)
async def test_a_removed_field_added_back_fails_the_schema_check_at_that_field(store, field):
    named, change = REMOVED[field]
    content = broken(await built(store), change)

    with pytest.raises(ProcessingFailure) as caught:
        await mapping.validate(content, result(), document(), store)

    assert caught.value.metadata["check"] == "SCHEMA"
    assert caught.value.metadata["detail"].endswith(named)


@pytest.mark.parametrize(
    "damage",
    [
        lambda s, key: s.objects.pop(key),
        lambda s, key: s.objects.update({key: b"changed"}),
    ],
    ids=["missing", "changed"],
)
async def test_an_artifact_missing_or_changed_fails_retryable(store, damage):
    content = await built(store)
    picture = result()["native"]["picture_images"][0]["ref"]
    damage(store, picture)

    with pytest.raises(ProcessingFailure) as caught:
        await mapping.validate(content, result(), document(), store)

    failure = caught.value
    assert (failure.category, failure.reason, failure.retryable) == (
        "integrity", "ARTIFACT_MISMATCH", True,
    )  # fmt: skip
    assert failure.metadata == {"check": "ARTIFACT", "detail": picture.removeprefix(ITEMS)}


async def test_a_page_image_that_differs_from_its_declared_digest_fails(store):
    content = await built(store)
    page = result()["native"]["page_images"][0]["ref"]
    store.objects[page] = b"other"
    entry = next(a for a in content["artifacts"] if a["kind"] == "page_image")
    entry.update(sha256=hashlib.sha256(b"other").hexdigest(), size=5)  # manifest agrees, group not

    with pytest.raises(ProcessingFailure) as caught:
        await mapping.validate(content, result(), document(), store)

    assert caught.value.reason == "ARTIFACT_MISMATCH"


async def test_an_image_no_group_or_assembly_declared_fails_even_when_the_manifest_agrees(store):
    content = await built(store)
    other = f"{'e' * 64}/pages/1.png"  # stored, referenced and listed, but no group declares it
    store.objects[ITEMS + other] = b"other"
    content["pages"][0]["image"] = other
    entry = next(a for a in content["artifacts"] if a["kind"] == "page_image")
    entry.update(ref=other, sha256=hashlib.sha256(b"other").hexdigest(), size=5)
    content["artifacts"].sort(key=lambda a: a["ref"])

    with pytest.raises(ProcessingFailure) as caught:
        await mapping.validate(content, result(), document(), store)

    assert caught.value.metadata == {"check": "ARTIFACT", "detail": other}


# --- a Markdown content (spec §3, #316): the checks that read the content alone ---------------

# Hand-written to the spec over runbook.md beside it; the Markdown mapper is #312's.
MARKDOWN = json.loads(
    (Path(__file__).parent / "fixtures/markdown-content/runbook.content.json").read_text()
)
LINE_6 = {"kind": "markdown", "line_start": 6, "line_end": 6}


def test_a_markdown_content_passes_the_checks_that_read_the_content_alone():
    mapping.check_content(copy.deepcopy(MARKDOWN))


MARKDOWN_CHANGES = {
    "SCHEMA": [
        lambda c: c["omitted"][0].update(reason="FOOTNOTE"),  # not in the closed set
        lambda c: block(c, "#/texts/0")["locators"][0].update(page=1),
        lambda c: block(c, "#/texts/0")["locators"][0].pop("line_end"),
        lambda c: block(c, "#/texts/1")["locators"][0].update(line_start=12),  # ends before
        lambda c: block(c, "#/texts/0")["locators"][0].update(line_start=0),
        lambda c: block(c, "#/texts/0").update(locators=[LINE_6 | {"kind": "pdf"}]),
        lambda c: block(c, "#/texts/0").update(locators=[{"kind": "video", "start_ms": 0}]),
        lambda c: block(c, "#/pictures/1").pop("source_target"),  # no image and no target
        lambda c: block(c, "#/pictures/0").update(alt=None),
        lambda c: block(c, "#/texts/0").update(grid=block(c, "#/tables/0")["grid"]),
        lambda c: block(c, "#/tables/0").update(alt="cells"),
        lambda c: block(c, "#/texts/4").update(parent=None),
        lambda c: c["omitted"][0].pop("locators"),  # a source range must say where
        lambda c: c["omitted"][0].update(locators=[]),
        lambda c: c["omitted"].append({"ref": "#/texts/0", "reason": "FURNITURE",
                                       "locators": [LINE_6]}),  # fmt: skip
        lambda c: c["omitted"][0].update(reason="FURNITURE"),  # furniture is a node
        lambda c: c["omitted"].append({"ref": "#/texts/0", "reason": "FRONT_MATTER"}),  # a range
        lambda c: c["omitted"].append({"ref": "#/texts/0", "reason": "THEMATIC_BREAK"}),  # a range
    ],
    "REFERENCE_FORM": [
        lambda c: block(c, "#/pictures/0").update(image="assets/report.png"),
        lambda c: block(c, "#/pictures/0").update(image=""),
    ],
    "REFERENCE_UNLISTED": [
        lambda c: c["artifacts"].clear(),
    ],
    "REFERENCE_UNRESOLVED": [
        lambda c: block(c, "#/tables/0").pop("grid"),  # a table of the parser's: needs a status
        lambda c: c["enrichments"].clear(),  # a captured picture: needs its supplement
        lambda c: block(c, "#/texts/4").update(parent="#/texts/99"),
        lambda c: block(c, "#/texts/3").update(parent="#/texts/8"),  # a later block
        lambda c: c["enrichments"].append({  # a status on the source's own cells
            **c["enrichments"][0], "target_refs": ["#/tables/0"], "content": "",
            "method_ref": {"id": "table-status", "version": 1}}),
        lambda c: c["enrichments"][0]["target_refs"].append("#/pictures/1"),  # not captured
    ],
}  # fmt: skip


@pytest.mark.parametrize(
    "check,change",
    [(check, change) for check, changes in MARKDOWN_CHANGES.items() for change in changes],
    ids=[f"{check}-{n}" for check, ch in MARKDOWN_CHANGES.items() for n in range(len(ch))],
)
def test_a_markdown_content_that_breaks_a_check_fails_it(check, change):
    with pytest.raises(ProcessingFailure) as caught:
        mapping.check_content(broken(MARKDOWN, change))

    assert (caught.value.reason, caught.value.metadata["check"]) == ("CANONICAL_INVALID", check)


# --- a PPTX content (spec §3, #337): the checks that read the content alone ------------------

# Hand-written to the spec over #339's decks (tag prototype/339-pptx-grounding); the PPTX mapper
# is #338's.
PPTX = {
    deck: json.loads(
        (Path(__file__).parent / f"fixtures/pptx-content/{deck}.content.json").read_text()
    )
    for deck in ("t1-flow-zh", "d2-review-en")
}


@pytest.mark.parametrize("deck", PPTX)
def test_a_pptx_content_passes_the_checks_that_read_the_content_alone(deck):
    mapping.check_content(copy.deepcopy(PPTX[deck]))


PPTX_CHANGES = {
    "SCHEMA": [
        lambda c: block(c, "#/texts/0")["locators"][0].update(shape=2),  # no shape in v1
        lambda c: block(c, "#/texts/0")["locators"][0].update(page=1),
        lambda c: block(c, "#/texts/0")["locators"][0].update(slide=0),
        lambda c: block(c, "#/texts/0")["locators"][0].pop("slide"),
        lambda c: block(c, "#/texts/0")["locators"][0].update(bbox=None),  # absent, never null
        lambda c: block(c, "#/texts/0")["locators"][0]["bbox"].update(coord_origin="TOPLEFT"),
        lambda c: c["omitted"].append({"ref": "#/texts/99", "reason": "HIDDEN_SLIDE"}),  # a range
        lambda c: c["omitted"][0].update(reason="HIDDEN_SLIDES"),
    ],
}  # fmt: skip


@pytest.mark.parametrize(
    "check,change",
    [(check, change) for check, changes in PPTX_CHANGES.items() for change in changes],
    ids=[f"{check}-{n}" for check, ch in PPTX_CHANGES.items() for n in range(len(ch))],
)
def test_a_pptx_content_that_breaks_a_check_fails_it(check, change):
    with pytest.raises(ProcessingFailure) as caught:
        mapping.check_content(broken(PPTX["t1-flow-zh"], change))

    assert (caught.value.reason, caught.value.metadata["check"]) == ("CANONICAL_INVALID", check)
