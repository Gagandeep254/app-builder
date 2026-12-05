"""Settings read from environment variables (and a local .env file, if present)."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

DEFAULT_ORDER = "groq,gemini,ollama"


@dataclass(frozen=True)
class ProviderSpec:
    """Everything needed to talk to one OpenAI-compatible chat endpoint."""

    name: str
    base_url: str
    api_key: str | None
    model: str | None = None  # explicit model; None means pick the best one automatically
    preferred: tuple[str, ...] = ()  # substrings to prefer when auto-picking, best first
    avoid: tuple[str, ...] = ()  # substrings that rule a model out (audio, embeddings, ...)


def _env(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or None


def provider_specs() -> list[ProviderSpec]:
    """Configured providers in fallback order.

    A provider is included only when it is usable: Groq and Gemini need an API key,
    Ollama needs OLLAMA_MODEL (it runs locally, so there is no key).
    """
    available: dict[str, ProviderSpec] = {}

    if key := _env("GROQ_API_KEY"):
        available["groq"] = ProviderSpec(
            name="groq",
            base_url="https://api.groq.com/openai/v1",
            api_key=key,
            model=_env("GROQ_MODEL"),
            preferred=("gpt-oss-120b", "llama-3.3-70b", "gpt-oss", "qwen", "llama"),
            avoid=("whisper", "guard", "tts", "orpheus", "playai", "compound"),
        )

    if key := _env("GEMINI_API_KEY"):
        available["gemini"] = ProviderSpec(
            name="gemini",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            api_key=key,
            model=_env("GEMINI_MODEL"),
            preferred=("flash", "pro"),
            avoid=("image", "tts", "audio", "live", "embedding", "preview", "exp",
                   "thinking", "gemma", "lite"),
        )

    if model := _env("OLLAMA_MODEL"):
        available["ollama"] = ProviderSpec(
            name="ollama",
            base_url=_env("OLLAMA_BASE_URL") or "http://localhost:11434/v1",
            api_key=None,
            model=model,
        )

    order = [p.strip().lower() for p in (_env("LLM_PROVIDERS") or DEFAULT_ORDER).split(",")]
    return [available[name] for name in order if name in available]


def request_timeout() -> float:
    return float(_env("LLM_TIMEOUT_SECONDS") or 90)
