"""Structured guardrail errors returned across REST, MCP, and Genie."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class GuardrailError(Exception):
    """Structured safety error with machine-readable code and next step."""

    code: str
    message: str
    suggested_next_step: str
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return self.message

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "suggested_next_step": self.suggested_next_step,
        }
        if self.details:
            payload["details"] = self.details
        return payload
