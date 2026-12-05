"""Checks for a generated app, and the score built from them.

Required checks (10 points) decide whether the app is ready to use: it parses, it only uses
safe libraries, it starts, every button works when actually clicked, it has no stubs, and
it does what was asked. Recommended checks (5 points) are about a good first impression.
The score blends these measured points with the AI code review and is explained in words.
"""

from __future__ import annotations

import re

from app_builder import code as cx
from app_builder.models import (
    AppSpec,
    Attempt,
    BuildReport,
    BuildRequest,
    Check,
    CodeReview,
    TestRun,
)

REQUIRED_POINTS = 10
RECOMMENDED_POINTS = 5
CHECKS_WEIGHT = 0.7  # share of the score from measured checks; the rest is the review
CAP_WITH_PROBLEMS = 89  # never above this while something is still wrong
FEATURE_COVERED = 0.5  # share of a feature's key words that must appear in the app
LINES = (25, 450)
_OUTDATED_RE = re.compile(r"\bst\.(?:experimental_\w+|beta_\w+)\b")


def _check(name: str, passed: bool, detail: str, mandatory: bool = True) -> Check:
    worth = REQUIRED_POINTS if mandatory else RECOMMENDED_POINTS
    return Check(name=name, passed=passed, mandatory=mandatory, detail=detail,
                 points=worth if passed else 0, max_points=worth)


def split_features(info: cx.Inspection | None, features: list[str]) -> tuple[list[str],
                                                                               list[str]]:
    if info is None:
        return [], list(features)
    covered = [f for f in features if cx.feature_coverage(f, info) >= FEATURE_COVERED]
    return covered, [f for f in features if f not in covered]


def _describe(errors: list) -> str:
    parts = []
    for e in errors[:3]:
        where = f" (line {e.line})" if e.line else ""
        parts.append(f"{e.when}: {e.kind}: {e.message[:120]}{where}")
    return "; ".join(parts)


def run_checks(code: str, run: TestRun, spec: AppSpec, req: BuildRequest) -> list[Check]:
    checks: list[Check] = []
    error = cx.syntax_error(code)
    info = None if error else cx.inspect(code)
    checks.append(_check("Valid Python", not error, error or "the code parses"))

    if info is None:
        broken = "skipped: the code does not parse"
        for name in ("Only safe, available libraries", "No risky operations",
                     "Starts without errors", "Every button works", "No placeholders or stubs",
                     "No undefined names"):
            checks.append(_check(name, False, broken))
    else:
        bad = info.not_allowed
        checks.append(_check("Only safe, available libraries", not bad,
                             f"not allowed: {', '.join(bad)}" if bad
                             else ", ".join(sorted(info.imports)) or "no imports"))
        checks.append(_check("No risky operations", not info.risky,
                             "; ".join(info.risky[:4]) or "no file, network, process or eval "
                                                          "access"))
        load = [e for e in run.errors if e.when in {"first load", "starting", "running"}]
        started = run.ran and not load
        checks.append(_check("Starts without errors", started,
                             _describe(load) or run.note or
                             ("loaded headless in " f"{run.seconds:.0f}s" if run.ran
                              else "not run")))
        later = [e for e in run.errors if e not in load]
        if not started:
            detail = "not tested: the app did not start"
        elif later:
            detail = _describe(later)
        elif run.buttons:
            detail = f"clicked {run.clicked} of {len(run.buttons)} button(s), no errors"
        else:
            detail = "no buttons; inputs were filled in without errors"
        checks.append(_check("Every button works", started and not later, detail))
        checks.append(_check("No placeholders or stubs", not info.placeholders,
                             "; ".join(info.placeholders[:3]) or "complete code"))
        undefined = cx.undefined_names(code)
        checks.append(_check("No undefined names", not undefined,
                             "; ".join(f"{name} is used on line {line} but never defined"
                                       for name, line in undefined[:3])
                             or "every name is defined"))

    if req.features:
        covered, missing = split_features(info, req.features)
        checks.append(_check("Has every requested feature", not missing,
                             f"{len(covered)}/{len(req.features)} found"
                             + (f"; missing: {'; '.join(missing)}" if missing else "")))
    extras = [f.name for f in spec.features
              if not any(cx.tokens(f.name) <= cx.tokens(r) for r in req.features)]
    if extras:
        covered, missing = split_features(info, extras)
        checks.append(_check("Has the planned extras", not missing,
                             f"{len(covered)}/{len(extras)} found"
                             + (f"; missing: {'; '.join(missing)}" if missing else ""),
                             mandatory=False))

    if info is not None:
        title = run.title or ("set in the code" if info.has_title else "")
        checks.append(_check("Has a title", bool(title), title or "no st.title or header",
                             mandatory=False))
        interactive = run.inputs + len(run.buttons) or info.count(cx.INPUT_WIDGETS | cx.BUTTONS)
        checks.append(_check("Interactive", bool(interactive),
                             f"{run.inputs} input(s), {len(run.buttons)} button(s)"
                             if run.ran else f"{interactive} widget(s) in the code",
                             mandatory=False))
        shows = run.outputs or info.count(cx.OUTPUT_ELEMENTS)
        checks.append(_check("Shows results", bool(shows),
                             f"{shows} output element(s)" if shows
                             else "nothing is displayed besides the inputs", mandatory=False))
        if run.buttons or info.count(cx.BUTTONS):
            unsaved = cx.state_never_saved(code)
            remembers = info.uses_state and not unsaved
            if unsaved:
                detail = (f"read from st.session_state but never saved there, so it is lost "
                          f"on the next click: {', '.join(unsaved[:3])}")
            elif info.uses_state:
                detail = "uses st.session_state"
            else:
                detail = "without st.session_state, results vanish on the next click"
            checks.append(_check("Remembers data between clicks", remembers, detail,
                                 mandatory=False))
        unused = cx.unused_functions(code)
        checks.append(_check("Every function is used", not unused,
                             f"defined but never called: {', '.join(unused[:3])}" if unused
                             else "no dead code", mandatory=False))
        hidden = cx.widgets_inside_buttons(code)
        checks.append(_check("Inputs stay on screen", not hidden,
                             f"created inside a button block, so they vanish on the next "
                             f"click: {', '.join(hidden[:3])}" if hidden
                             else "every input is visible before its button is clicked",
                             mandatory=False))
        outdated = sorted(set(_OUTDATED_RE.findall(code)))
        checks.append(_check("Current Streamlit APIs", not outdated,
                             ", ".join(outdated) or "no deprecated calls", mandatory=False))
        n = len(code.splitlines())
        checks.append(_check("Reasonable size", LINES[0] <= n <= LINES[1],
                             f"{n} lines (expected {LINES[0]}-{LINES[1]})", mandatory=False))
    return checks


def check_points(code: str, run: TestRun, spec: AppSpec, req: BuildRequest) -> tuple[int, int]:
    """(required checks passed, total points): used to compare two versions of the app."""
    checks = run_checks(code, run, spec, req)
    return sum(c.passed for c in checks if c.mandatory), sum(c.points for c in checks)


def build_report(code: str, run: TestRun, spec: AppSpec, req: BuildRequest, *,
                 review: CodeReview | None = None,
                 attempts: list[Attempt] | None = None) -> BuildReport:
    """Everything is computed from the final code and its final test run."""
    checks = run_checks(code, run, spec, req)
    earned = sum(c.points for c in checks)
    possible = sum(c.max_points for c in checks)
    checks_score = 100 * earned / possible if possible else 0.0

    reviewed = review if review and review.score is not None else None
    if reviewed is not None:
        raw = CHECKS_WEIGHT * checks_score + (1 - CHECKS_WEIGHT) * reviewed.score * 10
        parts = (f"{CHECKS_WEIGHT:.0%} measured checks ({earned}/{possible} points = "
                 f"{checks_score:.0f}) + {1 - CHECKS_WEIGHT:.0%} code review "
                 f"({reviewed.score}/10)")
    else:
        raw = checks_score
        parts = (f"measured checks only ({earned}/{possible} points); the code review was "
                 f"{'not run' if not req.review else 'unavailable'}")

    problems = [c.name for c in checks if not c.passed]
    if reviewed is None:
        problems.append("the code was not reviewed")
    score = round(raw)
    capped = bool(problems) and score > CAP_WITH_PROBLEMS
    if capped:
        score = CAP_WITH_PROBLEMS
    passed = all(c.passed for c in checks if c.mandatory)
    explanation = (f"{parts} = {raw:.0f}/100"
                   + (f", capped at {CAP_WITH_PROBLEMS} because: {'; '.join(problems)}"
                      if capped else "")
                   + (". Ready to use: it starts, every button works and every required "
                      "check passed." if passed
                      else ". Not ready: at least one required check failed."))
    error = cx.syntax_error(code)
    info = None if error else cx.inspect(code)
    covered, missing = split_features(info, req.features or [f.name for f in spec.features])
    return BuildReport(score=score, passed=passed, explanation=explanation, checks=checks,
                       test_run=run, features_covered=covered, features_missing=missing,
                       review=review, attempts=attempts or [])


def problems_for_fixer(code: str, run: TestRun, spec: AppSpec, req: BuildRequest) -> list[str]:
    """Failed required checks in words the fixer can act on, most important first."""
    out = []
    for c in run_checks(code, run, spec, req):
        if c.mandatory and not c.passed and not c.detail.startswith("skipped"):
            out.append(f"{c.name}: {c.detail}")
    return out
