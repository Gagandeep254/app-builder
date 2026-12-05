from app_builder import checks
from app_builder.models import AppError, AppSpec, BuildRequest, CodeReview, Feature, TestRun
from tests.fakes import FEATURES, GOOD_APP, STUB_APP, SYNTAX_APP, UNSAFE_APP

SPEC = AppSpec(title="Expense Tracker", features=[Feature(name=f) for f in FEATURES]
               + [Feature(name="Reset all data")])
REQ = BuildRequest(idea="An expense tracker", features=FEATURES)
OK_RUN = TestRun(ran=True, title="Expense Tracker", buttons=["Add expense", "Reset"],
                 clicked=2, inputs=2, outputs=4)


def by_name(code, run=OK_RUN, req=REQ):
    return {c.name: c for c in checks.run_checks(code, run, SPEC, req)}


def test_good_app_passes_every_check():
    result = by_name(GOOD_APP)
    assert all(c.passed for c in result.values()), [c for c in result.values() if not c.passed]
    assert result["Has the planned extras"].mandatory is False


def test_errors_found_by_running_fail_the_right_check():
    crash = OK_RUN.model_copy(update={"errors": [AppError(
        when='after clicking "Add expense"', kind="KeyError", message="'total'", line=17)]})
    result = by_name(GOOD_APP, crash)
    assert result["Starts without errors"].passed
    assert not result["Every button works"].passed
    assert "KeyError" in result["Every button works"].detail
    assert "line 17" in result["Every button works"].detail
    load = TestRun(ran=True, errors=[AppError(when="first load", kind="NameError",
                                              message="x")])
    result = by_name(GOOD_APP, load)
    assert not result["Starts without errors"].passed
    assert result["Every button works"].detail == "not tested: the app did not start"


def test_static_problems():
    assert not by_name(UNSAFE_APP)["Only safe, available libraries"].passed
    assert not by_name(STUB_APP)["No placeholders or stubs"].passed
    broken = by_name(SYNTAX_APP, TestRun())
    assert not broken["Valid Python"].passed and "line" in broken["Valid Python"].detail
    assert broken["Starts without errors"].detail.startswith("skipped")


def test_missing_feature_is_required_but_extras_are_only_a_warning():
    req = BuildRequest(idea="An expense tracker", features=[*FEATURES, "export to PDF file"])
    result = by_name(GOOD_APP, req=req)
    assert not result["Has every requested feature"].passed
    assert "export to PDF file" in result["Has every requested feature"].detail


def test_score_blends_and_is_honest():
    good = checks.build_report(GOOD_APP, OK_RUN, SPEC, REQ,
                               review=CodeReview(score=9, criteria={}))
    assert good.passed and good.score > 89 and "Ready to use" in good.explanation
    unreviewed = checks.build_report(GOOD_APP, OK_RUN, SPEC, REQ)
    assert unreviewed.score == 89 and "not reviewed" in unreviewed.explanation
    bad = checks.build_report(STUB_APP, OK_RUN, SPEC, REQ, review=CodeReview(score=10))
    assert not bad.passed and bad.score <= 89 and "Not ready" in bad.explanation
    assert good.features_covered == FEATURES and good.features_missing == []


def test_fixer_gets_only_actionable_problems():
    problems = checks.problems_for_fixer(SYNTAX_APP, TestRun(), SPEC, REQ)
    assert problems[0].startswith("Valid Python: line")
    assert not any("skipped" in p for p in problems)
