"""Pull JSON and code out of LLM replies, which often wrap them in prose or fences."""

from __future__ import annotations

import json
import re
from typing import Any

from app_builder.llm.base import LLMError

_FENCE_RE = re.compile(r"```[a-zA-Z0-9_+-]*\s*\n(.*?)```", re.DOTALL)


def extract_json(text: str) -> Any:
    """Parse the first JSON object or array found in ``text``."""
    candidates = [m.group(1) for m in _FENCE_RE.finditer(text)] + [text]
    for candidate in candidates:
        candidate = candidate.strip()
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            pass
        for opener, closer in (("{", "}"), ("[", "]")):
            start, end = candidate.find(opener), candidate.rfind(closer)
            if start != -1 and end > start:
                try:
                    return json.loads(candidate[start : end + 1])
                except json.JSONDecodeError:
                    continue
    raise LLMError("model reply did not contain valid JSON")


def extract_code(text: str) -> str:
    """Return the largest fenced code block, or the whole text if there is none."""
    blocks = [m.group(1) for m in _FENCE_RE.finditer(text)]
    return (max(blocks, key=len) if blocks else text).strip() + "\n"
