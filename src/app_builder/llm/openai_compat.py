"""One client for Groq, Gemini and Ollama: all three speak the OpenAI chat-completions API."""

from __future__ import annotations

import logging
import re
import time

import httpx

from app_builder.config import ProviderSpec
from app_builder.llm.base import LLMError, Message

log = logging.getLogger(__name__)

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


class _Retryable(Exception):
    """Timeouts, rate limits and server errors: worth one more try."""


def _version_key(model_id: str) -> tuple[tuple[int, ...], int]:
    """Sort key: higher version numbers first, then shorter (less specialised) names."""
    numbers = tuple(int(n) for n in re.findall(r"\d+", model_id))
    return numbers, -len(model_id)


def pick_model(model_ids: list[str], preferred: tuple[str, ...], avoid: tuple[str, ...]) -> str:
    """Choose the best chat model from a provider's model list."""
    usable = [m for m in model_ids if not any(bad in m.lower() for bad in avoid)]
    if not usable:
        raise LLMError("provider lists no usable chat models")
    for wanted in preferred:
        matches = [m for m in usable if wanted in m.lower()]
        if matches:
            return max(matches, key=_version_key)
    return max(usable, key=_version_key)


class OpenAICompatLLM:
    def __init__(self, spec: ProviderSpec, *, timeout: float = 90.0,
                 client: httpx.Client | None = None, retries: int = 1,
                 retry_wait: float = 2.0) -> None:
        self.spec = spec
        self.name = spec.name
        self.retries = retries
        self.retry_wait = retry_wait
        self._model = spec.model
        headers = {"Authorization": f"Bearer {spec.api_key}"} if spec.api_key else {}
        self._client = client or httpx.Client(
            base_url=spec.base_url.rstrip("/") + "/", headers=headers, timeout=timeout
        )

    @property
    def model(self) -> str:
        if self._model is None:
            self._model = self._discover_model()
        return self._model

    def _discover_model(self) -> str:
        try:
            response = self._client.get("models")
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise LLMError(f"{self.name}: could not list models ({exc})") from exc
        listed = response.json().get("data", [])
        ids = [str(m.get("id", "")).removeprefix("models/") for m in listed]
        return pick_model([i for i in ids if i], self.spec.preferred, self.spec.avoid)

    def chat(self, messages: list[Message], *, temperature: float = 0.7,
             max_tokens: int = 2048, json_mode: bool = False) -> str:
        payload = {
            "model": self.model,
            "messages": [m.to_dict() for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:  # supported by Ollama, Groq and Gemini's OpenAI endpoint
            payload["response_format"] = {"type": "json_object"}
        for attempt in range(self.retries + 1):
            try:
                return self._post(payload)
            except _Retryable as exc:
                if attempt == self.retries:
                    raise LLMError(f"{self.name}: {exc} (after {attempt + 1} attempts)") from exc
                log.warning("%s: %s, retrying (%d/%d)", self.name, exc, attempt + 1,
                            self.retries)
                time.sleep(self.retry_wait * (attempt + 1))
        raise AssertionError("unreachable")

    def _post(self, payload: dict) -> str:
        try:
            response = self._client.post("chat/completions", json=payload)
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"] or ""
        except httpx.TimeoutException as exc:
            raise _Retryable("timed out") from exc
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status == 429 or status >= 500:
                raise _Retryable(f"HTTP {status}") from exc
            detail = exc.response.text[:300]
            raise LLMError(f"{self.name}: HTTP {status}: {detail}") from exc
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise LLMError(f"{self.name}: bad response ({exc})") from exc

        text = _THINK_RE.sub("", content).strip()
        if not text:
            raise LLMError(f"{self.name}: empty reply")
        return text
