"""What this worker offers, as the protocol's ``WorkerDescription``.

Shown to everyone who can edit a workflow in Seizu, so it carries the settable
params only: never fixed arguments, container paths, or anything read from the
environment except the module allowlist.
"""

from typing import Any

from seizu_cartography_worker import __version__
from seizu_cartography_worker.payloads import PROTOCOL
from seizu_cartography_worker.registry import (
    CARTOGRAPHY_VERSION,
    MODULE_REGISTRY,
    VALUE_PATTERN,
    CartographyModuleSpec,
    FlagSpec,
    module_enabled,
)


def _param(flag: FlagSpec) -> dict[str, Any]:
    param: dict[str, Any] = {"name": flag.name, "type": flag.type, "description": flag.description}
    if flag.default is not None:
        param["default"] = flag.default
    if flag.choices:
        param["choices"] = list(flag.choices)
    if flag.pattern is not None:
        param["pattern"] = flag.pattern
    if flag.min_value is not None:
        param["minimum"] = flag.min_value
    if flag.max_value is not None:
        param["maximum"] = flag.max_value
    return param


def _module(spec: CartographyModuleSpec) -> dict[str, Any]:
    return {"name": spec.name, "description": spec.description, "params": [_param(flag) for flag in spec.flags]}


def describe_worker(enabled_modules: list[str]) -> dict[str, Any]:
    """Describe the modules ``enabled_modules`` allows; an empty list allows all."""
    return {
        "protocol": PROTOCOL,
        "worker_version": __version__,
        "cartography_version": CARTOGRAPHY_VERSION,
        "value_pattern": VALUE_PATTERN,
        "modules": [_module(spec) for name, spec in MODULE_REGISTRY.items() if module_enabled(name, enabled_modules)],
    }
