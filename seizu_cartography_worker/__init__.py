"""Runs cartography modules as Temporal activities, for Seizu.

What may be run, and the payloads, come from ``seizu_cartography_worker_plugin``,
the package Seizu loads; only its standard-library modules are imported here.
Nothing imports cartography, which is installed in an environment of its own and
run as a command.
"""

__version__ = "0.146.0.1"
