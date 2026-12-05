"""A fake LLM with canned replies, for tests and offline demos."""

from __future__ import annotations

from collections.abc import Callable

from app_builder.llm.base import LLMError, Message


class ScriptedLLM:
    """Returns replies from a list (in order) or from a function of the messages."""

    def __init__(self, replies: list[str] | Callable[[list[Message]], str],
                 name: str = "scripted") -> None:
        self.name = name
        self._replies = replies
        self.calls: list[list[Message]] = []

    def chat(self, messages: list[Message], *, temperature: float = 0.7,
             max_tokens: int = 2048, json_mode: bool = False) -> str:
        self.calls.append(messages)
        if callable(self._replies):
            return self._replies(messages)
        if not self._replies:
            raise LLMError(f"{self.name}: no scripted replies left")
        return self._replies.pop(0)


class FailingLLM:
    def __init__(self, name: str = "failing") -> None:
        self.name = name

    def chat(self, messages: list[Message], **_: object) -> str:
        raise LLMError(f"{self.name}: simulated outage")
