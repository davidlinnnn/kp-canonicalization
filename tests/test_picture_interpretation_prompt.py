"""#545: caption and description always carry content. Both Picture Interpretation packages send
the same rule in place of the unscoped empty-string sentence, and a blank caption or description
still fails its field with EMPTY_OUTPUT."""

import io
import json

import pytest
from PIL import Image

from kp_canonicalization.methods import MethodOutput
from kp_canonicalization.methods import picture_interpretation as pdf
from kp_canonicalization.methods import standalone_picture_interpretation as standalone

PACKAGES = [pdf, standalone]
NEVER_EMPTY = (
    "caption and description are never empty: when the picture is hard to read, write what can "
    "be seen and leave out what cannot be read. An empty string is allowed only inside "
    "chart_values, for a label or a value there that cannot be read. "
)
OLD = "Use an empty string for what cannot be read."
ANSWER = {"caption": "c", "description": "d", "figure_type": "diagram", "chart_values": []}


def png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buffer, "PNG")
    return buffer.getvalue()


def system_prompt(method) -> str:
    inputs = [png(), png()] if method is pdf else [png()]
    body = method.request({}, inputs)
    assert isinstance(body, dict)
    system = body["messages"][0]
    assert system["role"] == "system"
    return system["content"]


@pytest.mark.parametrize("method", PACKAGES, ids=lambda m: m.ID)
def test_the_sent_prompt_asks_for_caption_and_description_and_keeps_empty_strings_to_chart_values(
    method,
):
    prompt = system_prompt(method)
    assert prompt.count(NEVER_EMPTY) == 1
    assert OLD not in prompt


@pytest.mark.parametrize("name", ["caption", "description"])
@pytest.mark.parametrize("method", PACKAGES, ids=lambda m: m.ID)
def test_a_blank_caption_or_description_fails_that_field_with_empty_output(method, name):
    output = method.parse({}, [], json.dumps({**ANSWER, name: "  "}))
    other = "description" if name == "caption" else "caption"
    assert output.fields[name] == MethodOutput(outcome="failed", reason="EMPTY_OUTPUT")
    assert output.fields[other] == MethodOutput(outcome="success", content=ANSWER[other])
