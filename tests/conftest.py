import pathlib

import pytest

STUB = pathlib.Path(__file__).resolve().parents[1] / "conformance" / "cartography_stub.sh"


@pytest.fixture
def stub_worker_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """The environment the conformance checker expects of a worker."""
    monkeypatch.setenv("CARTOGRAPHY_NEO4J_URI", "bolt://neo4j.invalid:7687")
    monkeypatch.setenv("CARTOGRAPHY_BIN", str(STUB))
    monkeypatch.delenv("CARTOGRAPHY_ENABLED_MODULES", raising=False)
