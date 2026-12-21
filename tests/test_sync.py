"""Seizu's workflows, from the plugin, against this worker's activity."""

import pathlib

import check_sync
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from seizu_cartography_worker.activities import run_cartography_module

_STUB = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "cartography_stub.sh"


async def test_the_plugins_workflow_runs_on_this_worker(monkeypatch):
    monkeypatch.setenv("CARTOGRAPHY_NEO4J_URI", "bolt://neo4j.invalid:7687")
    monkeypatch.setenv("CARTOGRAPHY_BIN", str(_STUB))
    monkeypatch.delenv("CARTOGRAPHY_ENABLED_MODULES", raising=False)
    async with await WorkflowEnvironment.start_local() as env:
        async with Worker(env.client, task_queue="cartography", activities=[run_cartography_module]):
            assert await check_sync.check(env.client, "cartography") == []
