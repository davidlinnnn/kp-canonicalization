"""The workers' fixtures, registered by tests/conftest.py: `ports`, the in-process fakes;
`client`, a Temporal dev server; `runtime`, the dev profile's."""

import shutil
from pathlib import Path

import pytest
from temporalio.testing import WorkflowEnvironment

from kp_canonicalization.ports.clock import FakeClock
from kp_canonicalization.ports.object_store import DictObjectStore
from kp_canonicalization.ports.status_reporter import RecordingStatusReporter
from kp_canonicalization.profile import load_profile
from kp_canonicalization.stages import Ports, Runtime
from kp_canonicalization.workflow import SEARCH_ATTRIBUTES
from tests.d3 import fake_d3
from tests.dev_settings import dev_settings
from tests.summary import fake_llm
from tests.vlm import canned_vlm

DEV_PROFILE = Path(__file__).parent / "profiles" / "paper-pdf-dev.yaml"


@pytest.fixture
def ports() -> Ports:
    return Ports(
        store=DictObjectStore(),
        reporter=RecordingStatusReporter(),
        clock=FakeClock(),
        vlm=canned_vlm(),
        summary=fake_llm(),
        d3=fake_d3(),
    )


@pytest.fixture
async def client():
    """A Temporal dev server; tests using it are marked network."""
    async with await WorkflowEnvironment.start_local(
        dev_server_existing_path=shutil.which("temporal"),
        search_attributes=list(SEARCH_ATTRIBUTES.values()),
    ) as env:
        yield env.client


@pytest.fixture
def runtime() -> Runtime:
    profile = load_profile(DEV_PROFILE)
    return Runtime(
        profile=profile,
        build_id="test-r1",
        custody_bucket="kp-dev",
        settings=dev_settings(profile.family),
    )
