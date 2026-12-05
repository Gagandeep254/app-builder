"""LLM layer: build a fallback chain from whatever providers are configured."""

from __future__ import annotations

from app_builder.config import provider_specs, request_timeout
from app_builder.llm.base import LLM, LLMError, Message, system, user
from app_builder.llm.fallback import FallbackLLM
from app_builder.llm.openai_compat import OpenAICompatLLM

__all__ = ["LLM", "LLMError", "Message", "FallbackLLM", "build_llm", "system", "user"]


def build_llm() -> FallbackLLM:
    specs = provider_specs()
    if not specs:
        raise LLMError(
            "No LLM provider configured. Copy .env.example to .env and set GROQ_API_KEY "
            "or GEMINI_API_KEY (both have free tiers), or OLLAMA_MODEL for a local model."
        )
    timeout = request_timeout()
    return FallbackLLM([OpenAICompatLLM(spec, timeout=timeout) for spec in specs])
