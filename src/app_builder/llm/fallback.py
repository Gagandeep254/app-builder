"""Try providers in order until one answers: free tiers hit rate limits, this hides that."""

from __future__ import annotations

import logging

from app_builder.llm.base import LLM, LLMError, Message

log = logging.getLogger(__name__)


class FallbackLLM:
    name = "fallback"

    def __init__(self, providers: list[LLM]) -> None:
        if not providers:
            raise LLMError("no providers given")
        self.providers = providers
        self.last_provider: str | None = None

    def chat(self, messages: list[Message], *, temperature: float = 0.7,
             max_tokens: int = 2048, json_mode: bool = False) -> str:
        errors: list[str] = []
        for provider in self.providers:
            try:
                reply = provider.chat(messages, temperature=temperature, max_tokens=max_tokens,
                                      json_mode=json_mode)
            except LLMError as exc:
                log.warning("provider failed, trying next: %s", exc)
                errors.append(str(exc))
                continue
            self.last_provider = provider.name
            return reply
        raise LLMError("all providers failed:\n- " + "\n- ".join(errors))
