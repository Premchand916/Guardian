
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class ActionDescriptor:
    tool_name: str
    args: tuple = field(default_factory=tuple)
    kwargs: dict = field(default_factory=dict)
    timestamp: datetime = field(default_factory=datetime.utcnow)
    source: str = "native"  # "native" | "mcp_server"

    def to_dict(self) -> dict:
        return {
            "tool_name": self.tool_name,
            "kwargs": self.kwargs,
            "source": self.source,
            "timestamp": self.timestamp.isoformat(),
        }
    