from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Optional


class ProviderError(Exception):
    """Raised when a model provider call fails. No automatic retries are performed."""

    def __init__(
        self,
        message: str,
        *,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        reported_cost_usd: Optional[float] = None,
        latency_ms: int = 0,
    ) -> None:
        super().__init__(message)
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.total_tokens = total_tokens
        self.reported_cost_usd = reported_cost_usd
        self.latency_ms = latency_ms


@dataclass
class ProviderResult:
    content: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    reported_cost_usd: Optional[float]
    model: str
    provider_name: str
    latency_ms: int
    finish_reason: Optional[str] = None


class ModelProvider(ABC):
    """Exchangeable text-only model provider interface."""

    @abstractmethod
    async def generate(
        self,
        messages: list[dict[str, str]],
        model: str,
        max_output_tokens: int,
        timeout_seconds: float,
        context: dict[str, Any],
    ) -> ProviderResult:
        """Generate a single text completion without tool calls or retries."""
