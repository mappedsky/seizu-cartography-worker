import json
import pathlib

import generate_module_docs
from temporalio.testing import ActivityEnvironment

from seizu_cartography_worker.activities import describe_cartography_worker
from seizu_cartography_worker.describe import describe_worker
from seizu_cartography_worker.payloads import DescribeWorkerInput
from seizu_cartography_worker.registry import MODULE_REGISTRY


def _modules(description):
    return {module["name"]: module for module in description["modules"]}


def test_every_module_and_param_is_described():
    modules = _modules(describe_worker([]))
    assert set(modules) == set(MODULE_REGISTRY)
    for name, spec in MODULE_REGISTRY.items():
        assert [param["name"] for param in modules[name]["params"]] == [flag.name for flag in spec.flags]


def test_params_carry_their_constraints():
    modules = _modules(describe_worker([]))
    sources = next(p for p in modules["cve_metadata"]["params"] if p["name"] == "cve_metadata_src")
    assert sources["type"] == "string_list" and sources["choices"] == ["nvd", "epss"]
    profiles = next(p for p in modules["aws"]["params"] if p["name"] == "aws_sync_all_profiles")
    assert profiles["default"] is True
    lookback = next(p for p in modules["wiz"]["params"] if p["name"] == "wiz_lookback_days")
    assert lookback["minimum"] == 1 and "maximum" not in lookback


def test_fixed_arguments_are_not_described():
    text = json.dumps(describe_worker([])["modules"])
    for spec in MODULE_REGISTRY.values():
        for token in spec.fixed_argv:
            assert token not in text, token


def test_the_description_does_not_depend_on_which_credentials_are_set(monkeypatch):
    before = describe_worker([])
    for spec in MODULE_REGISTRY.values():
        for name in (*spec.required_env, *spec.optional_env):
            monkeypatch.setenv(name, "secret")
    assert describe_worker([]) == before


async def test_the_allowlist_limits_the_description(monkeypatch):
    monkeypatch.setenv("CARTOGRAPHY_ENABLED_MODULES", "cve, github, not-a-module")
    description = await ActivityEnvironment().run(describe_cartography_worker, DescribeWorkerInput())
    assert set(_modules(description)) == {"create-indexes", "analysis", "cve", "github"}


def test_the_module_docs_are_current():
    path = pathlib.Path(generate_module_docs.PATH)
    assert path.read_text(encoding="utf-8") == generate_module_docs.render(), "run `make docs`"
