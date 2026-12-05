"""These run real apps headless in a subprocess, so they take a few seconds each."""

from pathlib import Path

from app_builder.code import auto_fix
from app_builder.sandbox import smoke_test
from tests.fakes import CRASH_APP, GOOD_APP, OLD_API_APP


def test_good_app_starts_and_every_button_is_clicked():
    run = smoke_test(GOOD_APP)
    assert run.ran and run.errors == [], run
    assert run.title == "Expense Tracker"
    assert run.buttons == ["Add expense", "Reset"] and run.clicked == 2
    assert run.inputs == 2 and run.outputs > 0


def test_crash_after_a_click_is_reported_with_its_line():
    run = smoke_test(CRASH_APP)
    assert run.ran and len(run.errors) == 1
    error = run.errors[0]
    assert error.when == 'after clicking "Add expense"'
    assert error.kind == "KeyError" and error.line == 18


def test_outdated_api_crashes_until_auto_fixed():
    assert any(e.kind == "AttributeError" for e in smoke_test(OLD_API_APP).errors)
    fixed, _ = auto_fix(OLD_API_APP)
    assert smoke_test(fixed).errors == []


def test_endless_loop_is_stopped():
    run = smoke_test("import streamlit as st\nst.title('Loop')\nwhile True:\n    pass\n",
                     total_timeout=15)
    assert not run.ran and run.errors[0].kind in {"Timeout", "RuntimeError"}


def test_api_keys_are_not_visible_to_the_app(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "secret-value")
    code = "import os\nimport streamlit as st\nst.title(str('GROQ_API_KEY' in os.environ))\n"
    run = smoke_test(code)
    assert run.ran and run.title == "False"


def test_crash_on_the_run_after_a_click_is_caught():
    # real model output: "Reset History" creates the list, and the next run uses a name
    # that only exists inside a function
    code = (Path(__file__).parent / "data" / "converter_app.txt").read_text(encoding="utf-8")
    run = smoke_test(code)
    assert [(e.when, e.kind, e.line) for e in run.errors] == [
        ('on the run after clicking "Reset History"', "NameError", 50)]
