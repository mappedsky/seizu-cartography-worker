"""Runs cartography modules as Temporal activities, for Seizu.

What may be run, and the payloads, come from ``seizu_cartography_worker_plugin``,
the package Seizu loads; only its standard-library modules are imported here.
Nothing imports cartography, which is installed in an environment of its own and
run as a command.
"""

from pathlib import Path

_version_file = Path(__file__).with_name("_version")
__version__ = _version_file.read_text(encoding="ascii").strip() if _version_file.is_file() else "dev"
