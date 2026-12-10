"""#391: one set of figure_type definitions, the same in both Picture Interpretation packages and
in the content specification §3.3, added to prompts that otherwise stay as validated (#400
validated the label roles and MEASUREMENTS it changed in both); #545 replaced one sentence of
them with NEVER_EMPTY."""

import hashlib
import json
import re
from pathlib import Path

import pytest

from kp_canonicalization.methods import picture_interpretation as pdf
from kp_canonicalization.methods import standalone_picture_interpretation as standalone

SPEC = Path(__file__).parents[1] / "docs/design/knowledge-platform-canonical-content-spec.md"
PACKAGES = [pdf, standalone]
# sha256 of each PROMPT without the definitions, and of the schema without map, as #400
# validated them (docs/validation/400); #391's were taken at b4f49c16
PROMPT_BEFORE = {
    "picture-interpretation": "471c54b7065c8b3d7d1e34f439d29a3647a280f59eba3c8474c7ce83c09c962c",
    "standalone-picture-interpretation": (
        "f192d7d3983eb4afc92687284216d4139736c7d6d07f4add36d0e5a2ad6d7898"
    ),
}
SCHEMA_BEFORE = "fa939a3123c538f17b6fa57a849ece1385b38800af79a32ff085bdecf45010cc"
# the sentence #545 replaced with NEVER_EMPTY, as it stood in the prompts PROMPT_BEFORE hashes
EMPTY_STRING_BEFORE = "Use an empty string for what cannot be read. "
TYPES_BEFORE = ["chart", "diagram", "photo", "screenshot", "table", "other"]


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def picture_interpretation_section() -> str:
    text = SPEC.read_text()
    return text[text.index("**Picture Interpretation.**") : text.index("**Chart values.**")]


def test_the_specification_has_a_row_for_each_chart_values_field():
    text = SPEC.read_text()
    section = text[text.index("**Chart values.**") : text.index("**Tables.**")]
    listed = re.findall(r"^\| `(\w+)` \| ", section, flags=re.MULTILINE)
    assert listed == list(pdf.ChartValue.model_fields)
    assert set(pdf.ROLES) <= set(listed)


def test_both_packages_carry_the_same_definitions_and_types():
    assert pdf.FIGURE_TYPES == standalone.FIGURE_TYPES
    assert pdf.DEFINITIONS == standalone.DEFINITIONS
    assert pdf.RULES == standalone.RULES
    assert pdf.FIGURE_TYPE_TEXT == standalone.FIGURE_TYPE_TEXT
    assert pdf.ROLES == standalone.ROLES
    assert pdf.MEASUREMENTS == standalone.MEASUREMENTS
    assert pdf.NEVER_EMPTY == standalone.NEVER_EMPTY
    assert list(pdf.DEFINITIONS) == list(pdf.FIGURE_TYPES)
    assert "map" in pdf.FIGURE_TYPES


def test_the_specification_lists_the_same_types_with_the_same_words():
    section = picture_interpretation_section()
    listed = re.findall(r"^\| `(\w+)` \| ", section, flags=re.MULTILINE)
    assert listed == list(pdf.FIGURE_TYPES)
    for name, definition in pdf.DEFINITIONS.items():
        assert f"| `{name}` | {definition} |" in section
    flat = " ".join(section.split())
    for rule in pdf.RULES:
        assert " ".join(rule.split()) in flat


@pytest.mark.parametrize("method", PACKAGES, ids=lambda m: m.ID)
def test_the_prompt_is_the_validated_one_plus_the_definitions_and_the_never_empty_rule(method):
    assert method.PROMPT.count(method.FIGURE_TYPE_TEXT) == 1
    assert method.PROMPT.count(method.MEASUREMENTS) == 1
    assert method.PROMPT.count(method.NEVER_EMPTY) == 1
    validated = method.PROMPT.replace(method.FIGURE_TYPE_TEXT, "").replace(
        method.NEVER_EMPTY, EMPTY_STRING_BEFORE
    )
    assert sha256(validated) == PROMPT_BEFORE[method.ID]


@pytest.mark.parametrize("method", PACKAGES, ids=lambda m: m.ID)
def test_the_schema_differs_only_by_map(method):
    schema = method.Interpretation.model_json_schema(union_format="primitive_type_array")
    assert schema["properties"]["figure_type"]["enum"] == list(method.FIGURE_TYPES)
    schema["properties"]["figure_type"]["enum"] = TYPES_BEFORE
    assert sha256(json.dumps(schema, sort_keys=True)) == SCHEMA_BEFORE


MAP = {"caption": "c", "description": "d", "figure_type": "map", "chart_values": []}
VALUE = {"series": None, "category": "A", "x": None, "value": 1.0, "value_status": "printed"}


@pytest.mark.parametrize("method", PACKAGES, ids=lambda m: m.ID)
def test_a_map_has_no_chart_values(method):
    output = method.parse({}, [], json.dumps({**MAP, "chart_values": [VALUE]}))
    assert output.outcome == "success" and output.content["figure_type"] == "map"
    assert output.content["chart_values"] == []
    assert output.fields["chart_values"].content == []
    assert output.fields["description"].content == "d"


@pytest.mark.parametrize("method", PACKAGES, ids=lambda m: m.ID)
def test_control_another_type_with_chart_values_still_parses(method):
    output = method.parse(
        {}, [], json.dumps({**MAP, "figure_type": "diagram", "chart_values": [VALUE]})
    )
    assert output.outcome == "success"
