import httpx
import pytest

from app_builder.config import ProviderSpec, provider_specs
from app_builder.llm import LLMError, user
from app_builder.llm.fallback import FallbackLLM
from app_builder.llm.jsonutil import extract_code, extract_json
from app_builder.llm.openai_compat import OpenAICompatLLM, pick_model
from app_builder.llm.scripted import FailingLLM, ScriptedLLM


def test_pick_model_prefers_listed_families_and_newest_version():
    ids = ["whisper-large-v3", "llama-3.1-8b-instant", "llama-3.3-70b-versatile", "gemma2-9b"]
    assert pick_model(ids, ("llama-3.3-70b", "llama"), ("whisper",)) == "llama-3.3-70b-versatile"
    assert pick_model(["gemini-2.0-flash", "gemini-2.5-flash", "gemini-2.5-flash-tts"],
                      ("flash",), ("tts",)) == "gemini-2.5-flash"


def test_pick_model_with_nothing_usable_raises():
    with pytest.raises(LLMError):
        pick_model(["whisper-1"], (), ("whisper",))


def test_fallback_uses_next_provider_and_remembers_it():
    llm = FallbackLLM([FailingLLM("groq"), ScriptedLLM(["hello"], name="gemini")])
    assert llm.chat([user("hi")]) == "hello"
    assert llm.last_provider == "gemini"


def test_fallback_reports_every_failure():
    llm = FallbackLLM([FailingLLM("groq"), FailingLLM("gemini")])
    with pytest.raises(LLMError, match="groq.*\n.*gemini"):
        llm.chat([user("hi")])


def test_openai_compat_client_discovers_model_and_strips_thinking():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "models/gemini-2.5-flash"}]})
        body = request.read().decode()
        assert '"model":"gemini-2.5-flash"' in body.replace(" ", "")
        return httpx.Response(200, json={"choices": [{"message": {
            "content": "<think>hmm</think>Final answer"}}]})

    spec = ProviderSpec(name="gemini", base_url="https://x.test/v1", api_key="k",
                        preferred=("flash",))
    client = httpx.Client(base_url="https://x.test/v1/", transport=httpx.MockTransport(handler))
    assert OpenAICompatLLM(spec, client=client).chat([user("hi")]) == "Final answer"


def test_openai_compat_client_wraps_http_errors():
    client = httpx.Client(base_url="https://x.test/v1/", transport=httpx.MockTransport(
        lambda r: httpx.Response(429, text="rate limited")))
    spec = ProviderSpec(name="groq", base_url="https://x.test/v1", api_key="k", model="m")
    with pytest.raises(LLMError, match="429.*after 2 attempts"):
        OpenAICompatLLM(spec, client=client, retry_wait=0).chat([user("hi")])


def test_openai_compat_client_retries_a_timeout_once():
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        if len(attempts) == 1:
            raise httpx.ReadTimeout("slow model", request=request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    client = httpx.Client(base_url="https://x.test/v1/", transport=httpx.MockTransport(handler))
    spec = ProviderSpec(name="ollama", base_url="https://x.test/v1", api_key=None, model="m")
    assert OpenAICompatLLM(spec, client=client, retry_wait=0).chat([user("hi")]) == "ok"
    assert len(attempts) == 2


def test_openai_compat_client_does_not_retry_client_errors():
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(400, text="bad request")

    client = httpx.Client(base_url="https://x.test/v1/", transport=httpx.MockTransport(handler))
    spec = ProviderSpec(name="ollama", base_url="https://x.test/v1", api_key=None, model="m")
    with pytest.raises(LLMError, match="400"):
        OpenAICompatLLM(spec, client=client, retry_wait=0).chat([user("hi")])
    assert len(attempts) == 1


def test_provider_specs_follow_env_order(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("GEMINI_API_KEY", "m")
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    monkeypatch.setenv("LLM_PROVIDERS", "gemini,groq")
    assert [s.name for s in provider_specs()] == ["gemini", "groq"]


def test_extract_json_handles_fences_and_prose():
    assert extract_json('Sure!\n```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('The answer is {"a": [1, 2]} ok') == {"a": [1, 2]}
    with pytest.raises(LLMError):
        extract_json("no json here")


def test_extract_code_takes_largest_block():
    text = "```bash\npip x\n```\n```python\nimport os\nprint(os.name)\n```"
    assert extract_code(text) == "import os\nprint(os.name)\n"
