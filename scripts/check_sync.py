"""Run the plugin's own ``cartography_sync`` workflow against a worker.

``python scripts/check_sync.py --address localhost:7233``, with the worker polling
``--task-queue`` and running ``scripts/cartography_stub.sh`` as cartography.
"""

import argparse
import asyncio
import sys
import uuid

from seizu_cartography_worker_plugin.payloads import (
    STATUS_COMPLETED_WITH_ERRORS,
    CartographyModuleRun,
    CartographyStage,
    CartographySyncInput,
    CartographySyncResult,
)
from seizu_cartography_worker_plugin.workflows import CartographyModuleWorkflow, CartographySyncWorkflow
from temporalio.client import Client
from temporalio.worker import Worker

_RUNS = [
    CartographyModuleRun("create-indexes"),
    CartographyModuleRun("from-a-newer-release"),
    CartographyModuleRun("cve", {"neo4j_uri": "bolt://elsewhere"}),
    CartographyModuleRun("analysis"),
]


async def check(client: Client, task_queue: str) -> list[str]:
    """What the worker got wrong; empty when nothing."""
    seizu_queue = f"seizu-{uuid.uuid4()}"
    sync = CartographySyncInput(
        scheduled_query_id="check",
        stages=[CartographyStage(runs=[run]) for run in _RUNS],
        activity_task_queue=task_queue,
        module_timeout_seconds=30,
        plugin_version="0.0.0",
    )
    async with Worker(client, task_queue=seizu_queue, workflows=[CartographySyncWorkflow, CartographyModuleWorkflow]):
        result: CartographySyncResult = await client.execute_workflow(
            CartographySyncWorkflow.run, sync, id=f"check-{uuid.uuid4()}", task_queue=seizu_queue
        )
    indexes, unknown, unsafe, analysis = (stage.results[0] for stage in result.stages)
    problems = {
        "a sync with refused runs completes with errors": result.status == STATUS_COMPLETED_WITH_ERRORS,
        "runs a module": indexes.status == "completed" and "--selected-modules=create-indexes" in indexes.output_tail,
        "refuses a module it does not have": unknown.status == "failed" and "unknown" in unknown.output_tail,
        "names both versions when it refuses": "version 0.0.0" in unknown.output_tail,
        "refuses a param it does not have": unsafe.status == "failed" and "does not allow" in unsafe.output_tail,
        "carries on after a refused run": analysis.status == "completed",
    }
    for name, passed in problems.items():
        print("ok  " if passed else "FAIL", name)
    return [name for name, passed in problems.items() if not passed]


async def _main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--address", required=True)
    parser.add_argument("--task-queue", default="seizu-cartography")
    args = parser.parse_args()
    async with asyncio.timeout(120):
        return 1 if await check(await Client.connect(args.address), args.task_queue) else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
