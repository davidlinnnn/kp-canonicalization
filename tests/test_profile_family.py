"""A second Processing Profile family (#344): lookup by family, required runtime by family,
declared queues."""

import shutil
import sys
from pathlib import Path

import pytest
import yaml

from kp_canonicalization import profile
from kp_canonicalization.profile import (
    PROFILES_DIR,
    ProfileError,
    latest_profile,
    load_profile,
    profile_queues,
)
from kp_canonicalization.settings import SettingsError, load_settings
from tests import demo_family

FIVE = ("orchestration", "inference", "vlm", "summary", "d3")


@pytest.fixture
def profiles(tmp_path, monkeypatch):
    """A profiles directory with paper-pdf@1 and paper-pdf@2 beside the demo family's files."""
    shutil.copy(PROFILES_DIR / "paper-pdf@1.yaml", tmp_path / "paper-pdf@1.yaml")
    (tmp_path / "paper-pdf@2.yaml").write_text("")
    demo_family.install(monkeypatch, tmp_path)
    return tmp_path


def test_each_family_finds_its_own_highest_version(profiles):
    (profiles / "paper@9.yaml").write_text("")  # a family whose name is a prefix of another's

    assert latest_profile() == profiles / "paper-pdf@2.yaml"
    assert latest_profile("paper-pdf") == profiles / "paper-pdf@2.yaml"
    assert latest_profile("demo") == profiles / "demo@1.yaml"
    assert latest_profile("paper") == profiles / "paper@9.yaml"


def test_a_family_without_a_file_names_itself(profiles):
    with pytest.raises(ProfileError, match="no markdown@<N>.yaml"):
        latest_profile("markdown")


def test_a_family_profile_loads_with_its_declared_queues_and_the_family_has_its_own_settings(
    profiles,
):
    demo = load_profile(latest_profile("demo"))

    assert (demo.id, demo.family) == ("demo@1", "demo")
    assert demo.queues == ("orchestration", "inference", "vlm", "summary")
    # No page-group or page-limit settings: paper-pdf's are not demo's.
    assert load_settings("demo") == demo_family.DEFAULTS
    with pytest.raises(SettingsError, match="unknown key parse_group_pages"):
        load_settings("demo", '{"parse_group_pages": 5}')


def test_a_profile_declares_the_queues_it_serves(profiles):
    path = profiles / "demo@1.yaml"
    path.write_text(path.read_text().replace(", summary]", "]"))
    assert load_profile(path).queues == ("orchestration", "inference", "vlm")  # control


def test_a_family_other_than_paper_pdf_must_name_what_feeds_its_mapper(profiles):
    path = profiles / "demo@1.yaml"
    feeds = "feeds_mapper:\n  picture-ocr: [src/kp_canonicalization/stages/demo_finalize.py]\n"
    assert feeds in demo_family.PROFILE
    path.write_text(demo_family.PROFILE.replace(feeds, ""))
    with pytest.raises(ProfileError, match="missing feeds_mapper"):
        load_profile(path)
    path.write_text(demo_family.PROFILE.replace("picture-ocr: [", "unlisted: ["))
    with pytest.raises(ProfileError, match="feeds_mapper must map listed method ids"):
        load_profile(path)


def test_a_profile_without_a_queue_list_has_the_five(profiles):
    pdf = load_profile(profiles / "paper-pdf@1.yaml")

    assert (pdf.family, pdf.queues) == ("paper-pdf", FIVE)


def test_a_profile_of_a_family_without_code_does_not_load(profiles):
    path = profiles / "nocode@1.yaml"
    path.write_text(demo_family.PROFILE.replace("demo@1", "nocode@1"))

    with pytest.raises(ProfileError, match="no code for family nocode"):
        load_profile(path)


@pytest.mark.parametrize(
    "queues, error",
    [
        ("[inference, vlm]", "must include orchestration"),
        ("[orchestration, gpu]", "unknown queue 'gpu'"),
        ("[orchestration, vlm, vlm]", "lists vlm twice"),
        ("orchestration", "must be a list"),
    ],
)
def test_a_malformed_queue_list_does_not_load(profiles, queues, error):
    path = profiles / "demo@1.yaml"
    path.write_text(demo_family.PROFILE.replace(f"[{', '.join(demo_family.QUEUES)}]", queues))

    with pytest.raises(ProfileError, match=error):
        load_profile(path)
    with pytest.raises(ProfileError, match=error):
        profile_queues("demo@1")


def test_the_queues_of_a_version_are_read_from_its_file_alone(profiles, monkeypatch):
    # The promoter reads them for every listed version, also one this tree can no longer load.
    monkeypatch.delitem(sys.modules, "kp_canonicalization.families.demo")

    assert profile_queues("demo@1") == ("orchestration", "inference", "vlm", "summary")
    assert profile_queues("paper-pdf@1") == FIVE
    assert profile_queues("paper-pdf@7") == FIVE  # no file in this image: the five


def test_the_bundled_paper_pdf_declares_no_queues_and_so_has_the_five():
    assert load_profile(profile.latest_profile()).queues == FIVE


def test_the_bundled_markdown_file_loads_and_declares_four_queues():
    """#355: a worker of markdown-1 loads it without --profile, and the promoter waits for four
    queues, not the five it assumes for a version this image has no file of."""
    four = ("orchestration", "inference", "vlm", "summary")

    assert load_profile(latest_profile("markdown")).id == "markdown@1"
    assert profile_queues("markdown@1") == four


def test_the_markdown_dev_file_differs_from_the_bundled_one_only_in_its_model():
    """#355: bundled as paper-pdf@1 is, with the company VLM for the VLM and summary methods; the
    DEV file keeps the DEV model."""
    released = yaml.safe_load((PROFILES_DIR / "markdown@1.yaml").read_text())
    dev = yaml.safe_load((Path(__file__).parent / "profiles/markdown-dev.yaml").read_text())
    pdf = yaml.safe_load((PROFILES_DIR / "paper-pdf@1.yaml").read_text())
    company_vlm = pdf["methods"]["picture-interpretation@1"]["components"]
    dev_model = dev["methods"]["document-summary@3"]["components"]

    for method in ("standalone-picture-interpretation@1", "document-summary@3"):
        assert released["methods"][method]["components"] == company_vlm
        assert dev["methods"][method]["components"] == dev_model != company_vlm
        released["methods"][method]["components"] = dev_model
    assert released == dev  # nothing else differs
