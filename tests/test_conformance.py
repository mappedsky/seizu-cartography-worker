"""The vendored checker, against this worker's activities in this process."""

import cartography_worker_conformance as conformance
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from seizu_cartography_worker.activities import describe_cartography_worker, run_cartography_module


async def test_the_worker_conforms(stub_worker_env):
    async with await WorkflowEnvironment.start_local() as env:
        async with Worker(
            env.client, task_queue="cartography", activities=[describe_cartography_worker, run_cartography_module]
        ):
            assert await conformance.check(env.client, "cartography") == []
