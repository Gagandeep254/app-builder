import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app_builder import agent as agent_module
from app_builder.api import app, get_llm
from tests.fakes import FEATURES, FakeLLM, fake_tester


@pytest.fixture(autouse=True)
def fast_tests(monkeypatch):
    """Use the fast stand-in for the headless run; the real one has its own tests."""
    monkeypatch.setattr(agent_module, "smoke_test", fake_tester)
    yield
    app.dependency_overrides.clear()


def client_with(llm) -> TestClient:
    app.dependency_overrides[get_llm] = lambda: llm
    return TestClient(app)


def test_health():
    assert client_with(FakeLLM()).get("/health").json()["status"] == "ok"


def test_build_returns_code_and_report():
    response = client_with(FakeLLM()).post("/build", json={
        "idea": "An expense tracker", "features": FEATURES})
    assert response.status_code == 200
    data = response.json()
    assert data["report"]["passed"] and "import streamlit" in data["code"]
    assert data["lines"] > 20 and data["folder"] == "expense-tracker"
    assert {"status", "points"} <= set(data["report"]["checks"][0])


def test_build_zip_returns_the_project():
    response = client_with(FakeLLM()).post("/build/zip", json={"idea": "An expense tracker"})
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["x-build-ready"] == "true"
    names = zipfile.ZipFile(io.BytesIO(response.content)).namelist()
    assert "expense-tracker/app.py" in names


def test_invalid_request_is_rejected():
    assert client_with(FakeLLM()).post("/build", json={"idea": "x"}).status_code == 422
    assert client_with(FakeLLM()).post("/build", json={
        "idea": "An app", "fix_rounds": 99}).status_code == 422


def test_provider_failure_is_a_502():
    response = client_with(FakeLLM(writer="RAISE")).post("/build", json={"idea": "An app idea"})
    assert response.status_code == 502


def test_ui_renders_results_without_errors(monkeypatch):
    from streamlit.testing.v1 import AppTest

    from app_builder.agent import AppBuilder
    from app_builder.models import BuildRequest

    monkeypatch.setenv("OLLAMA_MODEL", "fake")
    app_file = Path(__file__).resolve().parents[1] / "app" / "streamlit_app.py"
    at = AppTest.from_file(str(app_file), default_timeout=60)
    at.run()
    assert not at.exception
    at.selectbox[0].select("Habit tracker").run()
    assert "habit tracker" in at.text_area[0].value
    at.session_state["result"] = AppBuilder(FakeLLM(), tester=fake_tester).build(
        BuildRequest(idea="An expense tracker", features=FEATURES))
    at.run()
    assert not at.exception
    rendered = " ".join(m.value for m in at.markdown)
    assert "Score:" in rendered and "Ready to use" in rendered
    assert any("import streamlit" in c.value for c in at.code)
    assert [m.label for m in at.metric] == ["Score", "Status", "Buttons tested",
                                            "Lines of code"]
