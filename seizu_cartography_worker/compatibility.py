"""Which versions of the plugin in Seizu this worker runs syncs for."""

import importlib.metadata

PLUGIN_VERSION = importlib.metadata.version("seizu-cartography-worker-plugin")

# Reviewed payload versions besides the installed one. This worker resolves
# the OCI query inputs added in 0.146.0.2 before it calls the CLI registry.
COMPATIBLE_PLUGIN_VERSIONS: tuple[str, ...] = ("0.145.0", "0.146.0", "0.146.0.2")
# Before query-based inventory, OCI runs used the worker's single registry URL.
LEGACY_OCI_REGISTRY_PLUGIN_VERSIONS = frozenset({"0.145.0", "0.146.0", "0.146.0.1"})


def accepted_versions() -> tuple[str, ...]:
    return (PLUGIN_VERSION, *COMPATIBLE_PLUGIN_VERSIONS)
