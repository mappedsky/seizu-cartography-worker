"""Runs cartography modules as Temporal activities (``seizu-cartography/1``).

``registry`` and ``payloads`` use the standard library only; ``activities`` and
``worker`` also use ``temporalio``. Nothing here imports cartography, which is
installed in an environment of its own and run as a command.
"""

__version__ = "1.0.0"
