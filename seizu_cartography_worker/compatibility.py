"""Which versions of the plugin in Seizu this worker runs syncs for."""

import importlib.metadata

PLUGIN_VERSION = importlib.metadata.version("seizu-cartography-worker-plugin")

# Reviewed payload versions besides the installed one. The OCI selection added
# in 0.146.0.2 is resolved by this worker before it calls the CLI registry.
COMPATIBLE_PLUGIN_VERSIONS: tuple[str, ...] = ("0.145.0", "0.146.0", "0.146.0.2")


def accepted_versions() -> tuple[str, ...]:
    return (PLUGIN_VERSION, *COMPATIBLE_PLUGIN_VERSIONS)
