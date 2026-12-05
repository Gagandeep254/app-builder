import io
import zipfile

from app_builder.agent import AppBuilder
from app_builder.models import BuildRequest
from tests.fakes import (
    CRASH_APP,
    FEATURES,
    GOOD_APP,
    NO_CHART_APP,
    OLD_API_APP,
    STUB_APP,
    SYNTAX_APP,
    UNSAFE_APP,
    FakeLLM,
    fake_tester,
    fenced,
    plan_json,
    review_json,
)


def build(llm, **request):
    request.setdefault("idea", "An expense tracker for my daily spending")
    request.setdefault("features", FEATURES)
    return AppBuilder(llm, tester=fake_tester).build(BuildRequest(**request))


def test_happy_path_builds_a_ready_app():
    llm = FakeLLM()
    result = build(llm)
    assert result.report.passed and result.report.score > 89
    assert result.code == GOOD_APP
    assert llm.roles() == ["planner", "writer", "critic"]
    assert result.spec.title == "Expense Tracker"
    assert result.requirements == "pandas\nstreamlit>=1.38\n"
    assert "streamlit run app.py" in result.readme


def test_crash_found_by_clicking_is_patched_where_it_happens():
    llm = FakeLLM(writer=fenced(CRASH_APP))
    result = build(llm)
    assert result.report.passed and result.code == GOOD_APP
    assert "fixer" not in llm.roles()
    patch_prompt = next(c for c in llm.calls if c[0] == "patch")[1]
    assert "KeyError" in patch_prompt and "line 18" in patch_prompt
    assert 'if st.button("Add expense"):' in patch_prompt  # only the failing block
    assert "st.set_page_config" not in patch_prompt
    assert any(a.step == "repair 1" and a.kept for a in result.report.attempts)


def test_model_that_copies_the_code_back_gets_a_fresh_rewrite():
    unusable = fenced("if st.button(:\n", prose=False)  # the patch cannot be applied
    llm = FakeLLM(writer=[fenced(CRASH_APP), fenced(GOOD_APP)], patch=unusable)
    result = build(llm)
    assert result.report.passed and result.code == GOOD_APP
    rewrite = [c for c in llm.calls if c[0] == "writer"][1][2]
    assert "A previous version of this app failed" in rewrite and "KeyError" in rewrite
    assert [a.step for a in result.report.attempts if not a.kept] == ["repair 1"]


def test_outdated_apis_are_fixed_without_asking_the_model():
    llm = FakeLLM(writer=fenced(OLD_API_APP))
    result = build(llm, features=[])
    assert "experimental_rerun" not in result.code and "pd.concat" in result.code
    assert "fixer" not in llm.roles()
    assert "auto-fixed" in result.report.attempts[1].detail


def test_unsafe_app_is_never_run_and_gets_repaired():
    ran = []

    def tester(code):
        ran.append(code)
        return fake_tester(code)

    llm = FakeLLM(writer=fenced(UNSAFE_APP))
    result = AppBuilder(llm, tester=tester).build(
        BuildRequest(idea="An expense tracker", features=FEATURES))
    assert UNSAFE_APP not in ran
    assert result.report.passed and "import os" not in result.code


def test_syntax_error_and_stub_are_repaired():
    for broken in (SYNTAX_APP, STUB_APP):
        result = build(FakeLLM(writer=fenced(broken)))
        assert result.report.passed, result.report.failed_checks


def test_a_worse_fix_is_not_kept():
    worse = fenced('if st.button("Add expense"):\n    st.write(eval("1 + 1"))\n', prose=False)
    llm = FakeLLM(writer=fenced(CRASH_APP), patch=worse)
    result = build(llm, fix_rounds=2)
    assert result.code == CRASH_APP
    assert not result.report.passed
    kept = [a.kept for a in result.report.attempts if a.step.startswith("repair")]
    assert kept == [False, False]
    assert "scored lower" in result.report.attempts[-2].detail
    assert "same code" in result.report.attempts[-1].detail  # the rewrite was the same


def test_missing_feature_is_added_by_a_focused_prompt():
    llm = FakeLLM(writer=fenced(NO_CHART_APP))
    result = build(llm)
    assert "features" in llm.roles()
    prompt = next(c for c in llm.calls if c[0] == "features")[1]
    assert "total spent per category chart" in prompt
    assert result.report.features_missing == []


def test_fix_rounds_zero_means_no_repair():
    llm = FakeLLM(writer=fenced(CRASH_APP))
    result = build(llm, fix_rounds=0)
    assert not {"fixer", "patch"} & set(llm.roles()) and not result.report.passed


def test_plan_falls_back_and_always_includes_requested_features():
    llm = FakeLLM(planner=["not json", "still not json"])
    result = build(llm, app_name="Spendy")
    assert result.spec.title == "Spendy"
    assert [f.name for f in result.spec.features] == FEATURES
    llm = FakeLLM(planner=plan_json(["something else entirely"]))
    spec = AppBuilder(llm, tester=fake_tester).plan(
        BuildRequest(idea="An expense tracker", features=FEATURES))
    assert [f.name for f in spec.features][:2] == FEATURES


def test_review_issues_get_one_round_and_review_uses_json_mode():
    llm = FakeLLM(critic=[review_json(6, ["Add a delete button"]), review_json(8)],
                  fixer=[fenced(GOOD_APP.replace("Expense Tracker", "Expense Tracker Pro"))])
    result = build(llm)
    assert llm.roles().count("critic") == 2
    assert all(c[3]["json_mode"] for c in llm.calls if c[0] in {"critic", "planner"})
    assert result.report.review.score == 8.0
    assert any(a.step == "review fixes" and a.kept for a in result.report.attempts)


def test_broken_review_json_is_scraped_or_reported():
    llm = FakeLLM(critic='features: 8, usability: 7, correctness: 9, code_quality: 8, layout')
    assert build(llm).report.review.score == 8.0
    llm = FakeLLM(critic="RAISE")
    report = build(llm).report
    assert report.review.score is None and "failed" in report.review.error
    assert report.score == 89  # never above the cap without a review


def test_zip_contains_the_project():
    result = build(FakeLLM())
    names = zipfile.ZipFile(io.BytesIO(result.zip_bytes())).namelist()
    assert names == ["expense-tracker/app.py", "expense-tracker/requirements.txt",
                     "expense-tracker/README.md"]


def test_very_long_app_skips_the_review_rewrite():
    long_app = GOOD_APP + "".join(f"st.caption('note {i}')\n" for i in range(260))
    llm = FakeLLM(writer=fenced(long_app), critic=review_json(5, ["Tidy the layout"]))
    result = build(llm)
    assert "fixer" not in llm.roles()
    assert "too long to rewrite" in result.report.attempts[-1].detail
    assert all(c[3]["max_tokens"] <= 2200 for c in llm.calls if c[0] == "writer")
