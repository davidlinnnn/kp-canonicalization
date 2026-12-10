"""The worker's settings (#516, ADR-0010 as amended): a family's defaults from the image, with the
deployment's overrides from KP_CANONICALIZATION_SETTINGS."""

import pytest

from kp_canonicalization.settings import SettingsError, load_settings


def test_without_overrides_a_family_gets_its_defaults():
    paper, markdown = load_settings("paper-pdf"), load_settings("markdown")

    assert paper["preflight"] == {
        "max_pages": 64,
        "max_bytes": 104857600,
        "max_page_pixels": 20000000,
    }
    assert paper["heartbeat_timeout_s"]["d3"] == 60
    assert markdown["preflight"] == {
        "max_bytes": 5242880,
        "max_images": 100,
        "max_image_pixels": 20000000,
    }
    assert "d3" not in markdown["heartbeat_timeout_s"]


def test_an_override_replaces_one_value_and_leaves_its_neighbours():
    settings = load_settings(
        "paper-pdf", '{"preflight": {"max_pages": 100}, "summary_s_per_request": 2.5}'
    )

    assert settings["preflight"] == {
        "max_pages": 100,
        "max_bytes": 104857600,
        "max_page_pixels": 20000000,
    }
    assert settings["summary_s_per_request"] == 2.5
    assert load_settings("paper-pdf")["preflight"]["max_pages"] == 64  # the defaults are untouched


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ('{"preflight": {"max_page": 100}}', "unknown key preflight.max_page"),
        ('{"memory_guard_gib": 4}', "unknown key memory_guard_gib"),
        ('{"preflight": {"max_pages": "100"}}', "preflight.max_pages is not a number"),
        ('{"heartbeat_interval_s": true}', "heartbeat_interval_s is not a number"),
        ('{"preflight": 64}', "preflight is not an object"),
        ("[1]", "is not an object"),
        ("{", "is not JSON"),
    ],
)
def test_a_value_the_code_cannot_read_is_refused(raw, message):
    with pytest.raises(SettingsError, match=f"KP_CANONICALIZATION_SETTINGS: .*{message}"):
        load_settings("paper-pdf", raw)
