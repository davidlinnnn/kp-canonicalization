"""Processing Profile families (#344), and the worker start-up every family shares.

The family of `paper-pdf@2` is `paper-pdf` (profile.family); its code is the module
`kp_canonicalization.families.paper_pdf`, the name with `_`. A family module declares:

- `DEFAULTS`: the settings its code reads, each a number, with the value a worker uses when
  its deployment overrides none (kp_canonicalization.settings). It holds the request deadlines
  the worker command reads for each vlm, summary or d3 queue a profile of the family declares,
  and `summary_requests_per_worker` for a summary queue.
- `async def worker_options(queue, ports, runtime) -> dict[str, Any]`: the Worker arguments of
  one of the profile's queues, besides the task queue, shutdown, versioning and interceptors
  (correlation.Correlation, #584) that make_worker sets: activities and their slots, and on
  orchestration the workflow, registered under the family's name, which is the workflow type a
  request of the family starts. The module imports its stages there, not at the top, so that
  loading a profile or starting a worker of another family loads none of them.
"""

import uuid
from datetime import timedelta
from typing import Any

from temporalio.client import Client
from temporalio.common import VersioningBehavior, WorkerDeploymentVersion
from temporalio.worker import Worker, WorkerDeploymentConfig

from kp_canonicalization.correlation import Correlation
from kp_canonicalization.ports.object_store import ObjectStore
from kp_canonicalization.profile import family_code
from kp_canonicalization.stages import Ports, Runtime
from kp_canonicalization.workflow import Queue, deployment_name, task_queue


class WriteOnceUnsupported(RuntimeError):
    pass


async def check_write_once(store: ObjectStore) -> None:
    """Refuse to start on a store that silently overwrites: registration relies on one write
    per key (#129). Probes a fresh key twice; the first put must win, the second must not."""
    key = f"worker-probes/{uuid.uuid4().hex}"
    first = await store.put_if_absent(key, b"probe")
    second = await store.put_if_absent(key, b"probe")
    if (first, second) != (True, False):
        raise WriteOnceUnsupported(
            f"object store does not honour conditional writes (probe {key}: {first}, {second})"
        )


async def make_worker(
    client: Client,
    ports: Ports,
    runtime: Runtime,
    queue: Queue,
    shutdown_grace_s: float = 0,
    versioned: bool = False,
) -> Worker:
    """The worker of one task queue of runtime.profile's version, with the Activities (and on
    orchestration the workflow) of the profile's family. On shutdown, running Activities get
    shutdown_grace_s to finish before they are cancelled and retried elsewhere. A versioned
    worker joins the Worker Deployment of its Processing Profile version (deployment_name) as
    build runtime.build_id, and its workflows stay Pinned to that build."""
    await check_write_once(ports.store)
    common: dict[str, Any] = {
        "task_queue": task_queue(runtime.profile.id, queue),
        "graceful_shutdown_timeout": timedelta(seconds=shutdown_grace_s),
        "interceptors": [Correlation()],
    }
    if versioned:
        common["deployment_config"] = WorkerDeploymentConfig(
            WorkerDeploymentVersion(deployment_name(runtime.profile.id), runtime.build_id),
            use_worker_versioning=True,
            default_versioning_behavior=VersioningBehavior.PINNED,
        )
    code = family_code(runtime.profile.family)
    return Worker(client, **common, **await code.worker_options(queue, ports, runtime))
