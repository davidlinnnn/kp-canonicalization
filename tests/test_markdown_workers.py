"""The markdown family's four workers (#350; Markdown profile design §6.1): what they import, and
each started by the worker command on the draft profile."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

from kp_canonicalization.ports.object_store import S3ObjectStore

REPO = Path(__file__).parents[1]
MARKDOWN_PROFILE = REPO / "tests/profiles/markdown-dev.yaml"
PDF_PROFILE = REPO / "tests/profiles/paper-pdf-dev.yaml"
QUEUES = ("orchestration", "inference", "vlm", "summary")
FORBIDDEN = {"docling", "torch", "pypdfium2"}  # docling-core is allowed: the summary's input

# The worker arguments of one queue, then (inference) one real OCR call, as its Activity makes.
OPTIONS = """
import asyncio, io, json, sys
from pathlib import Path
from PIL import Image, ImageDraw
from kp_canonicalization import cli, families  # what the worker command imports
from kp_canonicalization.ports.object_store import DictObjectStore
from kp_canonicalization.ports.status_reporter import RecordingStatusReporter
from kp_canonicalization.profile import family_code, load_profile
from kp_canonicalization.settings import load_settings
from kp_canonicalization.stages import Ports, Runtime
profile = load_profile(Path(sys.argv[1]))
settings = load_settings(profile.family)
runtime = Runtime(profile=profile, build_id="dev", custody_bucket="kp-dev", settings=settings)
ports = Ports(DictObjectStore(), RecordingStatusReporter())
asyncio.run(family_code(profile.family).worker_options(sys.argv[2], ports, runtime))
if sys.argv[2] == "inference":
    from kp_canonicalization.methods import picture_ocr
    image = Image.new("RGB", (240, 60), "white")
    ImageDraw.Draw(image).text((10, 20), "OCR 123", fill="black")
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    picture_ocr.ocr(buffer.getvalue())
print(json.dumps(sorted(sys.modules)))
"""


def modules_after(profile: Path, queue: str) -> set[str]:
    run = subprocess.run(
        [sys.executable, "-c", OPTIONS, str(profile), queue],
        cwd=REPO, capture_output=True, text=True, env={**os.environ, "HF_HUB_OFFLINE": "1"},
    )  # fmt: skip
    assert run.returncode == 0, run.stderr
    return set(json.loads(run.stdout))


@pytest.mark.parametrize("queue", QUEUES)
def test_a_markdown_worker_imports_no_docling_torch_or_pdfium(queue):
    modules = modules_after(MARKDOWN_PROFILE, queue)

    assert FORBIDDEN & {m.split(".")[0] for m in modules} == set()
    assert "kp_canonicalization.markdown_worker" in modules  # control: its family's code loaded
    if queue == "inference":
        assert "rapidocr" in modules  # control: the OCR engine loaded


def test_the_paper_pdf_orchestration_worker_loads_pdfium():
    """Negative control: the same measurement sees pypdfium2 where it is loaded."""
    modules = modules_after(PDF_PROFILE, "orchestration")

    assert "pypdfium2" in {m.split(".")[0] for m in modules}


# The worker command; on exit (SIGTERM), the modules it loaded go to the file in argv[1].
COMMAND = """
import json, os, sys
from kp_canonicalization import cli
exit = os._exit
def dump(code):
    Path(sys.argv[1]).write_text(json.dumps(sorted(sys.modules)))
    exit(code)
from pathlib import Path
os._exit = dump
sys.exit(cli.main(sys.argv[2:]))
"""


@pytest.mark.s3
@pytest.mark.network
@pytest.mark.parametrize("queue", QUEUES)
def test_the_worker_command_starts_each_markdown_queue(client, tmp_path, queue):
    """Covers cli.run_worker's vlm and summary clients (enrich_vlm.model on a markdown profile)."""
    if not os.environ.get("KP_S3_ENDPOINT"):
        pytest.skip("KP_S3_ENDPOINT not set; start tests/s3/compose.yaml")
    store = S3ObjectStore.from_env()  # the worker writes to the bucket; a fresh stand-in has none
    try:
        store.client.head_bucket(Bucket=store.bucket)
    except ClientError:
        store.client.create_bucket(Bucket=store.bucket)
    dump, log = tmp_path / "modules.json", tmp_path / "worker.log"
    env = {
        **os.environ,
        "TEMPORAL_ADDRESS": client.service_client.config.target_host,
        "KP_ADMISSION_URL": "http://admission.invalid",
        "KP_VLM_BASE_URL": "http://vlm.invalid",
        "KP_SUMMARY_BASE_URL": "http://summary.invalid",
        "HF_HUB_OFFLINE": "1",
    }
    command = [sys.executable, "-c", COMMAND, str(dump), "worker", "--queue", queue,
               "--profile", str(MARKDOWN_PROFILE)]  # fmt: skip
    with log.open("w") as out:
        worker = subprocess.Popen(command, cwd=REPO, env=env, stderr=out, stdout=out)
    try:
        started = f"worker markdown@1 build dev on markdown-1.{queue}"
        for _ in range(600):
            if started in log.read_text() or worker.poll() is not None:
                break
            time.sleep(0.1)
        assert started in log.read_text(), log.read_text()
    finally:
        worker.send_signal(signal.SIGTERM)
        assert worker.wait(timeout=60) == 0, log.read_text()

    modules = set(json.loads(dump.read_text()))
    assert FORBIDDEN & {m.split(".")[0] for m in modules} == set()
    assert "kp_canonicalization.markdown_worker" in modules
