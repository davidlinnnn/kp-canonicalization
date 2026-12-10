"""canonical-mapping: the Processing Result of a paper PDF mapped to its Canonical content,
the validation of that content, and the completeness rule a result must pass first
(docs/design/knowledge-platform-canonical-content-spec.md; #81, #57 B2, B7, B9).

A method without inventory items, like docling-parse: the profile lists it so that its version
and module digest are the Processing Profile's (spec §8), and finalize runs it.

    incomplete(failed, unjudged) -> ProcessingFailure | None   the completeness rule
    content_key(document_uid, request_id) -> str               the content object's key
    build(result, document, store) -> dict                     the content (spec §3, §4)
    enrichment(e) -> dict, processing(profile) -> dict         a Processing Result's enrichment
                                                               and profile as the content
                                                               delivers them, for every mapper
    check_content(content) -> None                             spec §6's checks of the content
                                                               alone, for every source format
    validate(content, result, document, store) -> None         spec §6; raises ProcessingFailure
"""

import re
from collections import Counter
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal

from docling_core.types.doc.document import DoclingDocument
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    ValidationError,
    model_validator,
)

from kp_canonicalization.methods.document_summary import joined
from kp_canonicalization.ports.object_store import ObjectNotFound, ObjectStore
from kp_canonicalization.stages import ProcessingFailure, in_thread, sha256

ID = "canonical-mapping"
VERSION = 1
SCHEMA = "canonical-content/v1"
REFERENCE = re.compile(r"[0-9a-f]{64}(/[A-Za-z0-9_-][A-Za-z0-9._-]*)+")  # spec §4
MEDIA_TYPES = {".png": "image/png", ".json": "application/json", ".jpg": "image/jpeg",
               ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}  # fmt: skip
NATIVE = ("texts", "tables", "pictures", "key_value_items", "form_items")  # every native node
DETAIL_MAX = 200  # metadata.detail reaches the Source (admission spec §5.5): bounded
OMITTED = {"furniture": "FURNITURE"}  # a content layer -> its reason in `omitted` (§3.4)
KEPT = ("item_id", "scope", "origin", "target_refs", "status")
REVISION = ("document_uid", "source_revision_id", "request_id", "adopted_version",
            "adoption_sequence")  # fmt: skip


def incomplete(
    failed: list[tuple[str, str]], unjudged: list[tuple[str, str]]
) -> ProcessingFailure | None:
    """The failure of a Document with a missing result (#57 B7, B9), given (item_id, reason) of
    each failed enrichment and of each check without a judgement; None when there is none."""
    missing = failed or unjudged
    if not missing:
        return None
    # Only an unanswered result is never registered; a rerun reuses any other and fails again.
    transient = all(reason == "SERVICE_UNAVAILABLE" for _, reason in failed + unjudged)
    return ProcessingFailure(
        "platform",
        "platform" if transient else "method",
        "ENRICHMENT_INCOMPLETE" if failed else "QUALITY_CHECK_INCOMPLETE",
        "An Enrichment item has no result" if failed else "A Quality Check has no judgement",
        retryable=transient,
        metadata={
            "failed": str(len(failed)),
            "not_run": str(len(unjudged)),
            "item_id": missing[0][0],
        },
    )


def revision_id(request_id: str) -> str:
    """crv_ and the request id's 32 hex digits (#57 B3)."""
    return f"crv_{request_id.removeprefix('req_')}"


def content_key(document_uid: str, request_id: str) -> str:
    return f"documents/{document_uid}/revisions/{revision_id(request_id)}.json"


def enrichment(e: dict[str, Any]) -> dict[str, Any]:
    """A Processing Result's enrichment as the content delivers it (spec §3.3): its evidence,
    signals and method digest stay in the Processing Result, and a table's status keeps its grid."""
    content = e["content"]
    if e["method_ref"]["id"] == "table-status" and content:
        content = {"grid": content["grid"]}
    return {key: e[key] for key in KEPT} | {
        "method_ref": {"id": e["method_ref"]["id"], "version": e["method_ref"]["version"]},
        "content": content,
        "status_reason": e["status_reason"] or "",
    }


def processing(profile: dict[str, Any]) -> dict[str, Any]:
    """The content's `processing` (spec §3.1): no module digest and no runtime identity."""
    return {
        "profile": profile["id"],
        "status_rule": profile["status_rule"],
        "methods": [
            {key: m[key] for key in ("id", "version", "components")} for m in profile["methods"]
        ],  # fmt: skip
    }


def _invalid(check: str, detail: str) -> ProcessingFailure:
    """Spec §6: the inputs are registered and reused, so a rerun fails the same way."""
    return ProcessingFailure(
        "platform",
        "method",
        "CANONICAL_INVALID",
        f"Canonical content failed its {check} check",
        metadata={"check": check, "detail": detail[:DETAIL_MAX]},
    )


def _mismatch(ref: str) -> ProcessingFailure:
    """Spec §6: a repaired store passes on a rerun."""
    return ProcessingFailure(
        "platform",
        "integrity",
        "ARTIFACT_MISMATCH",
        "An artifact of the Canonical content is missing or differs from its manifest entry",
        retryable=True,
        metadata={"check": "ARTIFACT", "detail": ref},
    )


def _resolve(document: dict[str, Any], ref: str) -> dict[str, Any]:
    _, collection, *index = ref.split("/")  # "#/body" or "#/texts/3"
    return document[collection][int(index[0])] if index else document[collection]


def _collection(ref: str) -> str:
    return ref.split("/")[1]


def _native_text(node: dict[str, Any]) -> tuple[str, bool]:
    """docling's text, or its orig when text is empty; and whether orig had to stand in (#84)."""
    if node["text"]:
        return node["text"], False
    return node.get("orig") or "", bool(node.get("orig"))


def _layer(node: dict[str, Any]) -> str:
    return node.get("content_layer", "body")


def _inside(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The native_text entries of every picture block."""
    return [entry for block in blocks for entry in block.get("native_text", [])]


def _tables(document: dict[str, Any]) -> dict[str, str]:
    """Each table's Markdown, or docling's HTML when a cell spans (spec §3.2). CPU-bound."""
    docling = DoclingDocument.model_validate(document)
    rendered = {}
    for table in docling.tables:
        # Its captions and footnotes are blocks of their own; exported here they would repeat.
        bare = table.model_copy(update={"captions": [], "footnotes": []})
        spans = any(c.row_span > 1 or c.col_span > 1 for c in table.data.table_cells)
        rendered[table.self_ref] = (
            bare.export_to_html(docling) if spans else bare.export_to_markdown(docling)
        )
    return rendered


def _locators(node: dict[str, Any], document: dict[str, Any]) -> list[dict[str, Any]]:
    """One per provenance, its box in points from the page's bottom-left corner (spec §3.2)."""
    locators = []
    for p in node["prov"]:
        box = p["bbox"]
        top, bottom = box["t"], box["b"]
        if box["coord_origin"] == "TOPLEFT":
            height = document["pages"][str(p["page_no"])]["size"]["height"]
            top, bottom = height - top, height - bottom
        bbox = {"l": box["l"], "t": top, "r": box["r"], "b": bottom}
        locators.append({"kind": "pdf", "page": p["page_no"], "bbox": bbox})
    return locators


async def build(result: dict[str, Any], document: dict[str, Any], store: ObjectStore) -> dict:
    """The content of `result` (a Processing Result whose enrichments carry their whole content)
    over its assembly's docling `document`, spec §3 and §4. Reads the size of each artifact;
    a missing one raises ProcessingFailure ARTIFACT_MISMATCH."""
    request, native = result["request"], result["native"]
    prefix = f"documents/{request['document_uid']}/items/"
    artifacts: dict[str, dict[str, Any]] = {}

    async def artifact(key: str, kind: str, declared: str) -> str:
        ref = key.removeprefix(prefix)  # a key outside the prefix stays whole: REFERENCE_FORM
        if ref not in artifacts:
            size, digest = await store.head(key), declared
            if size is None:
                raise _mismatch(ref)
            suffix = PurePosixPath(ref).suffix.lower()
            media = MEDIA_TYPES.get(suffix, "application/octet-stream")
            artifacts[ref] = {"ref": ref, "kind": kind, "media_type": media,
                              "sha256": digest, "size": size}  # fmt: skip
        return ref

    targeting: dict[str, Any] = {}  # "<target> <method id>" -> its enrichment's content
    for e in result["enrichments"]:
        for target in e["target_refs"]:
            targeting[f"{target} {e['method_ref']['id']}"] = e["content"]
    pictures = {p["picture_id"]: p for p in native["picture_images"]}
    tables = await in_thread(_tables, document) if document.get("tables") else {}

    def text_markdown(ref: str, node: dict[str, Any], text: str) -> str:
        match node["label"]:
            case "title":
                return f"# {text}"
            case "section_header":
                return f"{'#' * min(node.get('level', 1) + 1, 6)} {text}"
            case "list_item":
                return f"- {text}"
            case "formula":
                return f"$$\n{targeting.get(f'{ref} formula', text)}\n$$"
            case "code":
                return f"```\n{targeting.get(f'{ref} code', text)}\n```"
        return text

    blocks: list[dict[str, Any]] = []

    async def visit(ref: str) -> None:
        node = _resolve(document, ref)
        if _layer(node) != "body":
            return  # listed in omitted
        collection = _collection(ref)
        later = [child["$ref"] for child in node.get("children", [])]
        if collection == "groups":  # a container (a list, an inline group), not delivered
            for child in later:
                await visit(child)
            return
        block: dict[str, Any] = {
            "ref": ref,
            "kind": node["label"],
            "locators": _locators(node, document),
        }
        if collection == "texts":
            text, uncertain = _native_text(node)
            block |= {"text": text, "role_uncertain": uncertain,
                      "markdown": text_markdown(ref, node, text)}  # fmt: skip
        elif collection == "tables":
            block["markdown"] = tables[ref]
        elif collection == "pictures":
            picture = pictures.get(ref)
            image = None
            if picture:
                image = await artifact(picture["ref"], "picture_image", picture["sha256"])
            # Text docling placed inside the picture is native text of the picture, not body.
            attached = {c["$ref"] for c in node.get("captions", []) + node.get("footnotes", [])}
            inside: list[dict[str, Any]] = []
            later = []

            def collect(child: str) -> None:
                found = _resolve(document, child)
                own = _collection(child) in ("tables", "pictures")
                if child in attached or own or _layer(found) != "body":
                    later.append(child)
                    return
                if _collection(child) == "texts":
                    text, uncertain = _native_text(found)
                    inside.append({"ref": child, "text": text, "role_uncertain": uncertain,
                                   "locators": _locators(found, document)})  # fmt: skip
                for grandchild in found.get("children", []):
                    collect(grandchild["$ref"])

            for child in node.get("children", []):
                collect(child["$ref"])
            block |= {"image": image, "native_text": inside,
                      "markdown": f"![]({image})" if image else ""}  # fmt: skip
        else:  # key-value and form regions: no v1 mapping, so never delivered empty (spec §3.4)
            raise _invalid("COVERAGE", ref)
        blocks.append(block)
        for child in later:
            await visit(child)

    for child in document["body"]["children"]:
        await visit(child["$ref"])

    pages = []
    for image in native["page_images"]:
        size = document["pages"][str(image["page"])]["size"]
        ref = await artifact(image["ref"], "page_image", image["sha256"])
        pages.append({"page": image["page"], "width": size["width"], "height": size["height"],
                      "image": ref})  # fmt: skip
    return {
        "schema": SCHEMA,
        "revision": {"canonical_revision_id": revision_id(request["request_id"])}
        | {key: request[key] for key in REVISION},
        "source_files": [
            {key: f[key] for key in ("role", "sha256", "size", "media_type")}
            for f in request["files"]
        ],
        "processing": processing(result["profile"]),
        "pages": pages,
        "blocks": blocks,
        "enrichments": [enrichment(e) for e in result["enrichments"]],
        "limitations": result["limitations"],
        "omitted": [
            {"ref": node["self_ref"], "reason": OMITTED[layer]}
            for collection in NATIVE
            for node in document.get(collection, [])
            if (layer := _layer(node)) in OMITTED
        ],
        "artifacts": sorted(artifacts.values(), key=lambda a: a["ref"]),
    }


# --- the schema (spec §3) -----------------------------------------------------------------


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Box(_Model):
    l: float  # noqa: E741  docling's names
    t: float
    r: float
    b: float

    @model_validator(mode="after")
    def _from_the_bottom_left(self) -> "_Box":
        if self.t < self.b:  # a box left from the top left; a zero-height box passes
            raise ValueError(f"t {self.t} below b {self.b}")
        return self


class _PdfLocator(_Model):
    kind: Literal["pdf"]
    page: StrictInt = Field(ge=1)
    bbox: _Box


class _MarkdownLocator(_Model):
    kind: Literal["markdown"]
    line_start: StrictInt = Field(ge=1)
    line_end: StrictInt = Field(ge=1)

    @model_validator(mode="after")
    def _in_order(self) -> "_MarkdownLocator":
        if self.line_end < self.line_start:
            raise ValueError(f"lines {self.line_start}-{self.line_end}")
        return self


class _PptxLocator(_Model):
    kind: Literal["pptx"]
    slide: StrictInt = Field(ge=1)
    bbox: _Box | None = None  # only when the block has a position: absent, never null

    @model_validator(mode="after")
    def _bbox_absent_or_given(self) -> "_PptxLocator":
        if "bbox" in self.model_fields_set and self.bbox is None:
            raise ValueError("bbox null")
        return self


# The writer is held to the kinds §3.2 lists; a reader skips a kind it does not know (§7).
_Locator = Annotated[_PdfLocator | _MarkdownLocator | _PptxLocator, Field(discriminator="kind")]


class _Cell(_Model):
    row: StrictInt = Field(ge=0)
    col: StrictInt = Field(ge=0)
    row_span: StrictInt = Field(ge=1)
    col_span: StrictInt = Field(ge=1)
    text: StrictStr
    column_header: StrictBool
    row_header: StrictBool


class _Grid(_Model):
    num_rows: StrictInt = Field(ge=0)
    num_cols: StrictInt = Field(ge=0)
    cells: list[_Cell]


class _NativeText(_Model):
    ref: StrictStr
    text: StrictStr
    role_uncertain: StrictBool
    locators: list[_Locator]


# A collection's fields: those every block of it has, and those it has only when (§3.2).
_BY_COLLECTION = {
    "texts": ({"text", "role_uncertain"}, set()),
    "tables": (set(), {"grid"}),
    "pictures": ({"image", "native_text"}, {"alt", "source_target", "title"}),
}
_ALWAYS = {"ref", "kind", "locators", "markdown"}


class _Block(_Model):
    ref: StrictStr
    kind: StrictStr
    locators: list[_Locator]
    markdown: StrictStr
    parent: StrictStr | None = None
    text: StrictStr | None = None
    role_uncertain: StrictBool | None = None
    image: StrictStr | None = None
    native_text: list[_NativeText] | None = None
    alt: StrictStr | None = None
    source_target: StrictStr | None = None
    title: StrictStr | None = None
    grid: _Grid | None = None

    @model_validator(mode="after")
    def _fields_of_its_collection(self) -> "_Block":
        every, only_when = _BY_COLLECTION.get(_collection(self.ref), (set(), set()))
        given = self.model_fields_set - _ALWAYS
        if not every <= given <= every | only_when | {"parent"}:
            raise ValueError(f"{self.ref}: fields {sorted(given)}, required {sorted(every)}, "
                             f"allowed {sorted(only_when | {'parent'})}")  # fmt: skip
        # Only a picture's image may be null, and only when the source names its target (§3.2).
        if null := {name for name in given if getattr(self, name) is None} - {"image"}:
            raise ValueError(f"{self.ref}: {sorted(null)} null")
        if "image" in given and self.image is None and self.source_target is None:
            raise ValueError(f"{self.ref}: no image and no source target")
        return self


class _Page(_Model):
    page: StrictInt = Field(ge=1)
    width: float
    height: float
    image: StrictStr


class _MethodRef(_Model):
    id: StrictStr
    version: StrictInt


class _Enrichment(_Model):
    item_id: StrictStr
    method_ref: _MethodRef
    scope: Literal["item", "document"]
    origin: Literal["reconstruction", "interpretation"]
    target_refs: list[StrictStr] = Field(min_length=1)
    content: Any
    status: Literal["unverified", "disputed"]  # no verified in v1; no failed when accepted
    status_reason: StrictStr


class _Revision(_Model):
    canonical_revision_id: StrictStr
    document_uid: StrictStr
    source_revision_id: StrictStr
    request_id: StrictStr
    adopted_version: StrictStr
    adoption_sequence: StrictInt


class _SourceFile(_Model):
    role: StrictStr
    sha256: StrictStr = Field(pattern=r"^[0-9a-f]{64}$")
    size: StrictInt = Field(ge=0)
    media_type: StrictStr


class _Method(_Model):
    id: StrictStr
    version: StrictInt
    components: list[StrictStr]


class _Processing(_Model):
    profile: StrictStr
    status_rule: StrictStr
    methods: list[_Method]


class _Limitation(_Model):
    code: StrictStr
    scope: Literal["document"]  # a fact of this document; the methods' limits are spec §3.5's
    detail: StrictStr


class _Omitted(_Model):
    ref: StrictStr | None  # null for a source range that is no node
    # The writer is held to the reasons §3.4 lists; the set is open to readers (§7). A new
    # reason is added here and in _a_node_or_a_range's node/range split.
    reason: Literal[
        "FURNITURE", "FRONT_MATTER", "HTML_COMMENT", "LINK_DEFINITION", "THEMATIC_BREAK",
        "HIDDEN_SLIDE",
    ]  # fmt: skip
    locators: list[_Locator] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def _a_node_or_a_range(self) -> "_Omitted":
        ranged = "locators" in self.model_fields_set
        if (self.ref is None) != ranged or (ranged and self.locators is None):
            raise ValueError("a node has a ref and no locators; a source range the reverse")
        if ranged == (self.reason == "FURNITURE"):  # §3.4: furniture is a node, the rest ranges
            raise ValueError(f"{self.reason} is not a {'range' if ranged else 'node'}")
        return self


class _Artifact(_Model):
    ref: StrictStr
    kind: Literal["page_image", "picture_image"]
    media_type: StrictStr
    sha256: StrictStr = Field(pattern=r"^[0-9a-f]{64}$")
    size: StrictInt = Field(ge=0)


class _Content(_Model):
    schema_: Literal["canonical-content/v1"] = Field(alias="schema")
    revision: _Revision
    source_files: list[_SourceFile]
    processing: _Processing
    pages: list[_Page]
    blocks: list[_Block]
    enrichments: list[_Enrichment]
    limitations: list[_Limitation]
    omitted: list[_Omitted]
    artifacts: list[_Artifact]


class _Table(_Model):
    grid: _Grid


class _SectionRef(_Model):
    section_id: StrictStr


class _Overview(_Model):
    text: StrictStr
    evidence: list[_SectionRef]


class _Sentence(_Model):
    text: StrictStr


class _Section(_Model):
    section_id: StrictStr
    heading: StrictStr
    sentences: list[_Sentence]
    # only on a section with sections merged into it (#373)
    merged: list[_SectionRef] = Field(default=[], min_length=1)


class _Summary(_Model):
    overview: list[_Overview]
    overview_text: StrictStr
    sections: list[_Section]

    @model_validator(mode="after")
    def _joined(self) -> "_Summary":
        if self.overview_text != joined([o.text for o in self.overview]):
            raise ValueError("overview_text is not the overview's sentences joined (spec §3.3)")
        return self


CONTENT_OF = {"table-status": _Table, "document-summary": _Summary}  # spec §3.3


# --- validation (spec §6) -----------------------------------------------------------------


def check_content(content: dict[str, Any]) -> None:
    """Spec §6's SCHEMA and REFERENCE_* checks, in its order: they read the content alone, so
    they hold for every source format. Raises ProcessingFailure CANONICAL_INVALID. CPU-bound."""
    try:
        _Content.model_validate(content)
    except ValidationError as exc:
        raise _invalid("SCHEMA", ".".join(str(part) for part in exc.errors()[0]["loc"])) from None
    for i, e in enumerate(content["enrichments"]):
        if e["content"] == "":
            continue  # a method's no_text outcome (§3.3): nothing to read, delivered empty
        if model := CONTENT_OF.get(e["method_ref"]["id"]):
            try:
                model.model_validate(e["content"])
            except ValidationError as exc:
                raise _invalid("SCHEMA", ".".join(
                    ["enrichments", str(i), "content"]
                    + [str(part) for part in exc.errors()[0]["loc"]]
                )) from None  # fmt: skip

    blocks, enrichments = content["blocks"], content["enrichments"]
    used = [page["image"] for page in content["pages"]]
    used += [block["image"] for block in blocks if block.get("image") is not None]
    listed = [entry["ref"] for entry in content["artifacts"]]
    for ref in used + listed:
        if not REFERENCE.fullmatch(ref):
            raise _invalid("REFERENCE_FORM", ref)
    if set(used) != set(listed) or len(set(listed)) != len(listed):
        raise _invalid("REFERENCE_UNLISTED", ", ".join(sorted(set(used) ^ set(listed))))

    refs = [block["ref"] for block in blocks]
    if len(set(refs)) != len(refs):
        raise _invalid("REFERENCE_UNRESOLVED", "a block ref repeats")
    targets = {target for e in enrichments for target in e["target_refs"]}
    # A code or formula docling placed inside a picture stays the picture's native text.
    inside = _inside(blocks)
    if unknown := targets - set(refs) - {i["ref"] for i in inside} - {"#"}:
        raise _invalid("REFERENCE_UNRESOLVED", min(unknown))
    sections = set()
    for e in enrichments:
        if e["method_ref"]["id"] == "document-summary" and e["content"]:
            sections |= {s["section_id"] for s in e["content"]["sections"]}
            sections |= {x["section_id"] for o in e["content"]["overview"] for x in o["evidence"]}
    if unknown := sections - set(refs) - {"#/body"}:
        raise _invalid("REFERENCE_UNRESOLVED", min(unknown))
    for e in enrichments:
        if e["method_ref"]["id"] == "document-summary" and e["content"]:
            _check_merged(e["content"]["sections"])
    # A table's status or a picture's supplement is found by its target; a table whose cells
    # are the source's own (grid) has no status and a picture not captured no supplement (§3.3).
    grids = {b["ref"] for b in blocks if "grid" in b}
    uncaptured = {b["ref"] for b in blocks if b.get("image", "") is None}
    needed = {r for r in refs if _collection(r) in ("tables", "pictures")} - grids - uncaptured
    if untargeted := needed - targets:
        raise _invalid("REFERENCE_UNRESOLVED", min(untargeted))
    statuses = {t for e in enrichments if e["method_ref"]["id"] == "table-status"
                for t in e["target_refs"]}  # fmt: skip
    if targeted := (grids & statuses) | (uncaptured & targets):
        raise _invalid("REFERENCE_UNRESOLVED", min(targeted))
    earlier: set[str] = set()
    for block in blocks:
        if "parent" in block and block["parent"] not in earlier:
            raise _invalid("REFERENCE_UNRESOLVED", block["ref"])
        earlier.add(block["ref"])


def _check_merged(sections: list[dict[str, Any]]) -> None:
    """Each section a summary section lists in `merged` is another section of the summary,
    listed without sentences or `merged`, and merged into no other (spec §3.3)."""
    listed = {s["section_id"]: s for s in sections}
    seen: set[str] = set()
    for s in sections:
        for ref in (m["section_id"] for m in s.get("merged", [])):
            if ref == s["section_id"] or ref in seen or ref not in listed:
                raise _invalid("REFERENCE_UNRESOLVED", ref)
            if listed[ref]["sentences"] or "merged" in listed[ref]:
                raise _invalid("REFERENCE_UNRESOLVED", ref)
            seen.add(ref)


async def validate(
    content: dict[str, Any], result: dict[str, Any], document: dict[str, Any], store: ObjectStore
) -> None:
    """Spec §6, in its order, for a paper PDF. Reads the content, the docling document and the
    stored objects, never the mapper's intermediate values. Raises ProcessingFailure
    CANONICAL_INVALID, or ARTIFACT_MISMATCH for the ARTIFACT check."""
    await in_thread(check_content, content)
    blocks = content["blocks"]
    refs = [block["ref"] for block in blocks]
    inside = _inside(blocks)

    delivered = {block["ref"]: block for block in blocks}
    delivered |= {entry["ref"]: entry for entry in inside}
    count = Counter(refs + [entry["ref"] for entry in inside])
    if twice := [ref for ref, n in count.items() if n > 1]:
        raise _invalid("COVERAGE", min(twice))
    nodes = {n["self_ref"]: n for c in NATIVE for n in document.get(c, [])}
    omitted = {o["ref"]: o["reason"] for o in content["omitted"]}
    for ref, node in nodes.items():
        if (ref in delivered) == (ref in omitted):
            raise _invalid("COVERAGE", ref)
        if ref in omitted and OMITTED.get(_layer(node)) != omitted[ref]:
            raise _invalid("COVERAGE", ref)
        if ref in delivered and _collection(ref) == "texts":
            if delivered[ref]["text"] != _native_text(node)[0]:
                raise _invalid("COVERAGE", ref)
    if extra := (set(delivered) | set(omitted)) - set(nodes):
        raise _invalid("COVERAGE", min(r or "an omitted source range" for r in extra))

    native = result["native"]
    declared = {i["ref"]: i["sha256"] for i in native["page_images"] + native["picture_images"]}
    prefix = f"documents/{content['revision']['document_uid']}/items/"
    for entry in content["artifacts"]:
        key = prefix + entry["ref"]
        try:
            data = await store.get(key)
        except ObjectNotFound:
            raise _mismatch(entry["ref"]) from None
        if (sha256(data), len(data)) != (entry["sha256"], entry["size"]) or declared.get(
            key
        ) != entry["sha256"]:
            raise _mismatch(entry["ref"])
