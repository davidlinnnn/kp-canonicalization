"""Fixtures for every test. Each release unit's tree (#540) carries only the plugin modules
of its own tests, so pytest_plugins names those present."""

import logging
from pathlib import Path

import pytest

REPO = Path(__file__).parents[1]
# `postgres` for every test that needs the platform's database; `handoff` and `source`, on the
# fake and on the api (kp-admission); `ports`, `client` and `runtime` (kp-canonicalization)
pytest_plugins = ["tests.admission.database", "tests.handoff_sides", "tests.worker_fixtures"]
pytest_plugins = [p for p in pytest_plugins if (REPO / (p.replace(".", "/") + ".py")).is_file()]


@pytest.fixture
def root_logging(monkeypatch):
    """For a test of a command that configures the root logger: pytest gets its own back."""
    level = logging.root.level
    with monkeypatch.context() as patch:
        patch.setattr(logging.root, "handlers", [])  # basicConfig(force=True) closes its victims
        yield
    logging.root.setLevel(level)
