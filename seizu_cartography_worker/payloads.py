"""Activity payloads of the ``seizu-cartography/1`` protocol.

Decoding ignores fields that are not declared here, as the protocol requires.
``conformance/cartography-worker-protocol-v1.json`` is the schema.
"""

from dataclasses import dataclass, field
from typing import Any

PROTOCOL = "seizu-cartography/1"


@dataclass
class DescribeWorkerInput:
    # The protocol versions the caller understands.
    protocols: list[str] = field(default_factory=list)


@dataclass
class CartographyModuleActivityInput:
    module: str
    params: dict[str, Any] = field(default_factory=dict)
    # The subprocess is stopped after this long.
    timeout_seconds: int = 3600


@dataclass
class CartographyModuleResult:
    module: str
    status: str
    exit_code: int = 0
    duration_seconds: float = 0.0
    # The end of the merged stdout and stderr.
    output_tail: str = ""
