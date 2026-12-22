"""Which versions of the plugin in Seizu this worker runs syncs for."""

import importlib.metadata

PLUGIN_VERSION = importlib.metadata.version("seizu-cartography-worker-plugin")

# Older plugin versions, besides the installed one, whose saved syncs do the same
# thing here. Review it on every upgrade of the plugin; README.md has the rule.
# A plugin newer than this worker is never compatible.
COMPATIBLE_PLUGIN_VERSIONS: tuple[str, ...] = ("0.145.0", "0.146.0")


def accepted_versions() -> tuple[str, ...]:
    return (PLUGIN_VERSION, *COMPATIBLE_PLUGIN_VERSIONS)
