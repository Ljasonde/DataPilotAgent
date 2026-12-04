"""Abstract LLM client contract and token/budget accounting types."""

from __future__ import annotations

from abc import ABC, abstractmethod

from pydantic import Field

from datapilot.schemas import Contract


class BudgetExceededError(RuntimeError):
    """Raised when an LLM client hits its configured API call or USD budget cap."""


class LLMResponse(Contract):
    content: str
    model: str
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0.0)
    cached: bool = False
    latency_ms: float = Field(default=0.0, ge=0.0)


class BaseLLMClient(ABC):
    is_mock: bool = False

    @abstractmethod
    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> LLMResponse:
        raise NotImplementedError
