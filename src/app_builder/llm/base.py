"""The small interface every tool depends on, so providers can be swapped freely."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

Role = Literal["system", "user", "assistant"]


class LLMError(RuntimeError):
    """Raised when no provider could produce an answer."""


@dataclass(frozen=True)
class Message:
    role: Role
    content: str

    def to_dict(self) -> dict[str, str]:
        return {"role": self.role, "content": self.content}


class LLM(Protocol):
    name: str

    def chat(
        self,
        messages: list[Message],
        *,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        json_mode: bool = False,
    ) -> str:
        """Return the assistant's reply text. json_mode asks the provider to return a
        single valid JSON object (OpenAI-style response_format), where supported."""
        ...


def system(content: str) -> Message:
    return Message("system", content)


def user(content: str) -> Message:
    return Message("user", content)
