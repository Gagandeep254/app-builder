"""The app builder.

Pipeline:
  1. plan    - title, summary, features and the state the app keeps
  2. write   - the complete app.py
  3. prepare - pull the code out of the reply, repair outdated APIs
  4. test    - static checks, then run it headless: fill the inputs, click every button
  5. repair  - send the real errors (or missing features) back; keep a fix only if the
               app gets better on the checks, never worse
  6. review  - an AI reviewer scores five criteria; its issues get one careful fix round
  7. report  - checks and score from the final code and its final test run
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable

from app_builder import checks, prompts
from app_builder import code as cx
from app_builder.llm import LLM, LLMError, system, user
from app_builder.llm.jsonutil import extract_json
from app_builder.models import (
    AppError,
    AppSpec,
    Attempt,
    BuildRequest,
    BuildResult,
    CodeReview,
    Feature,
    TestRun,
)
from app_builder.sandbox import smoke_test

log = logging.getLogger(__name__)

CODE_TOKENS = 2200  # ~150 lines; small models otherwise loop on and on
FEATURE_CHECK = "Has every requested feature"
REVIEW_GOOD_ENOUGH = 8
MAX_REVISE_LINES = 250
_CRITERION_RE = re.compile(
    r"[\"']?(" + "|".join(prompts.REVIEW_CRITERIA) + r")[\"']?\s*[:=]\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE)


def _noop(_: str) -> None:
    return None


class AppBuilder:
    def __init__(self, llm: LLM, progress: Callable[[str], None] | None = None,
                 tester: Callable[[str], TestRun] | None = None) -> None:
        self.llm = llm
        self.progress = progress or _noop
        self.tester = tester

    def _ask(self, step: str, system_prompt: str, user_prompt: str, *,
             temperature: float = 0.4, max_tokens: int = CODE_TOKENS,
             json_mode: bool = False) -> str:
        started = time.perf_counter()
        kwargs = {"json_mode": True} if json_mode else {}
        reply = self.llm.chat([system(system_prompt), user(user_prompt)],
                              temperature=temperature, max_tokens=max_tokens, **kwargs)
        log.info("%s: %.1fs, %d chars", step, time.perf_counter() - started, len(reply))
        return reply

    @staticmethod
    def brief(req: BuildRequest, spec: AppSpec | None = None) -> str:
        lines = [f"App idea: {req.idea}"]
        if req.app_name:
            lines.append(f"App name: {req.app_name}")
        if req.features:
            lines.append("Features the user asked for:\n"
                         + "\n".join(f"- {f}" for f in req.features))
        if spec is not None:
            lines.append(f"Plan:\nTitle: {spec.title}\nSummary: {spec.summary}\nFeatures:\n"
                         + "\n".join(f"- {f.name}: {f.how}".rstrip(": ")
                                     for f in spec.features))
            if spec.state:
                lines.append("Keep in st.session_state: " + "; ".join(spec.state))
        return "\n".join(lines)

    # -- 1. plan -------------------------------------------------------------------

    def plan(self, req: BuildRequest) -> AppSpec:
        self.progress("Planning the app")
        data: dict = {}
        for attempt in range(2):
            try:
                parsed = extract_json(self._ask("plan", prompts.PLANNER, self.brief(req),
                                                temperature=0.5, max_tokens=700,
                                                json_mode=True))
            except LLMError as exc:
                log.warning("plan attempt %d failed: %s", attempt + 1, exc)
                continue
            if isinstance(parsed, dict) and parsed.get("features"):
                data = parsed
                break
        return self._spec(data, req)

    @staticmethod
    def _spec(data: dict, req: BuildRequest) -> AppSpec:
        features: list[Feature] = []
        for item in data.get("features") or []:
            if isinstance(item, dict) and str(item.get("name") or "").strip():
                features.append(Feature(name=str(item["name"]).strip()[:80],
                                        how=str(item.get("how") or "").strip()[:200]))
            elif isinstance(item, str) and item.strip():
                features.append(Feature(name=item.strip()[:80]))
        # every feature the user asked for is in the plan, word for word
        for wanted in reversed(req.features):
            if not any(cx.tokens(wanted) <= cx.tokens(f.name + " " + f.how) for f in features):
                features.insert(0, Feature(name=wanted))
        if not features:
            features = [Feature(name=req.idea[:80])]
        title = req.app_name or str(data.get("title") or "").strip()[:60] or _title(req.idea)
        state = [str(s).strip()[:100] for s in data.get("state") or [] if str(s).strip()]
        return AppSpec(title=title, summary=str(data.get("summary") or req.idea).strip()[:300],
                       features=features[:8], state=state[:5])

    # -- 2-4. write, prepare, test -------------------------------------------------

    def write(self, spec: AppSpec, req: BuildRequest) -> str:
        self.progress("Writing the app")
        return self._ask("write", prompts.WRITER, self.brief(req, spec), temperature=0.3)

    @staticmethod
    def prepare(reply: str) -> tuple[str, list[str]]:
        return cx.auto_fix(cx.extract_code(reply))

    def test(self, code: str) -> TestRun:
        """Run the app only if the static checks say it is safe to."""
        if error := cx.syntax_error(code):
            return TestRun(note=f"not run: syntax error on {error}")
        info = cx.inspect(code)
        if info.not_allowed or info.risky:
            return TestRun(note="not run: it uses libraries or operations that are not "
                                "allowed")
        self.progress("Running the app and clicking every button")
        return (self.tester or smoke_test)(code)

    # -- 5. repair -----------------------------------------------------------------

    def repair(self, code: str, run: TestRun, spec: AppSpec, req: BuildRequest,
               attempts: list[Attempt]) -> tuple[str, TestRun]:
        """Each round picks the smallest change likely to work:
        patch   - an error with a line number: only the function or block around it is
                  sent back and replaced (small models cannot reproduce a whole file
                  reliably, they tend to copy it unchanged)
        fix     - other problems (syntax, unsafe imports, stubs): the whole file
        rewrite - when the last round changed nothing: a fresh app that avoids the problems
        features- everything works but a requested feature is missing
        A result is kept only if the checks do not get worse."""
        stuck = False
        for round_no in range(1, req.fix_rounds + 1):
            problems = [p for p in checks.problems_for_fixer(code, run, spec, req)
                        if not p.startswith(FEATURE_CHECK)]
            missing = [] if problems or not req.features else \
                checks.build_report(code, run, spec, req).features_missing
            if not problems and not missing:
                break
            block = None
            located = [e for e in run.errors if e.line] + [
                AppError(when="reading the code", kind="NameError",
                         message=f"name '{name}' is used but never defined", line=line)
                for name, line in cx.undefined_names(code)]
            if problems and located and not stuck:
                block = cx.enclosing_block(code, located[0].line)
            try:
                if block is not None:
                    label = "patch the failing part"
                    self.progress(f"Repair round {round_no}: {label}")
                    candidate, notes = self._patch(code, block, located[0], spec, req)
                elif problems and stuck:
                    label = "rewrite avoiding the errors"
                    self.progress(f"Repair round {round_no}: {label}")
                    note = prompts.fill(prompts.REWRITE_NOTE,
                                        problems="\n".join(f"- {p}" for p in problems))
                    candidate, notes = self.prepare(self._ask(
                        "rewrite", prompts.WRITER, self.brief(req, spec) + note,
                        temperature=0.6))
                else:
                    if problems:
                        label, template = "fix errors", prompts.FIXER
                        prompt = prompts.fill(template,
                                              problems="\n".join(f"- {p}" for p in problems))
                    else:
                        label, template = "add missing features", prompts.FEATURES
                        prompt = prompts.fill(template,
                                              missing="\n".join(f"- {m}" for m in missing))
                    self.progress(f"Repair round {round_no}: {label}")
                    candidate, notes = self.prepare(self._ask(
                        label, prompt, self.brief(req, spec) + "\n\nCode:\n```python\n" + code
                        + "```", temperature=0.2 + 0.15 * (round_no - 1)))
            except LLMError as exc:
                attempts.append(Attempt(step=f"repair {round_no}", detail=f"failed: {exc}",
                                        kept=False))
                break
            what = "; ".join(problems or [f"missing: {', '.join(missing)}"])[:200]
            if candidate.strip() == code.strip():
                attempts.append(Attempt(step=f"repair {round_no}", kept=False,
                                        detail=f"{label}: the model returned the same code"))
                stuck = True
                continue
            candidate_run = self.test(candidate)
            old = checks.check_points(code, run, spec, req)
            new = checks.check_points(candidate, candidate_run, spec, req)
            summary = f"{label}: {what}" + (f" (auto-fixed: {', '.join(notes)})" if notes
                                             else "")
            attempts.append(Attempt(step=f"repair {round_no}", kept=new >= old,
                                    detail=summary if new >= old else
                                    summary + " -> scored lower on the checks, not kept"))
            if new >= old:
                code, run = candidate, candidate_run
            stuck = new <= old  # no progress: try a different kind of repair next
        return code, run

    def _patch(self, code: str, block: tuple[int, int], error: AppError, spec: AppSpec,
               req: BuildRequest) -> tuple[str, list[str]]:
        first, last = block
        snippet = "\n".join(code.splitlines()[first - 1:last])
        reply = self._ask("patch", prompts.fill(
            prompts.PATCH, error=f"{error.when}: {error.kind}: {error.message} "
                                 f"(line {error.line})",
            first=first, last=last, snippet=snippet),
            self.brief(req, spec) + "\n\nThe whole app, for context:\n```python\n" + code
            + "```", temperature=0.2, max_tokens=1200)
        part = cx.extract_code(reply)
        if cx.syntax_error(part) or len(part.strip()) < 10:
            return code, []
        return self.prepare(cx.replace_lines(code, first, last, part))

    # -- 6. review -----------------------------------------------------------------

    def review(self, code: str, spec: AppSpec, req: BuildRequest) -> CodeReview:
        self.progress("Reviewing the code")
        error = ""
        for attempt in range(2):
            try:
                reply = self._ask("review", prompts.CRITIC,
                                  self.brief(req, spec) + "\n\nCode:\n```python\n" + code
                                  + "```", temperature=0.1 + 0.2 * attempt, max_tokens=600,
                                  json_mode=True)
            except LLMError as exc:
                error = str(exc)
                continue
            try:
                data = extract_json(reply)
            except LLMError as exc:
                data, error = self._scrape(reply), str(exc)
            criteria = self._criteria(data) if isinstance(data, dict) else {}
            if criteria:
                issues = [str(i).strip() for i in data.get("issues") or [] if str(i).strip()]
                return CodeReview(score=round(sum(criteria.values()) / len(criteria), 1),
                                  criteria=criteria,
                                  summary=str(data.get("summary") or "").strip()[:400],
                                  issues=issues[:4])
            error = error or "the reply had no scores"
        log.warning("review failed: %s", error)
        return CodeReview(error=f"review failed twice: {error}")

    @staticmethod
    def _criteria(data: dict) -> dict[str, int]:
        raw = data.get("criteria") if isinstance(data.get("criteria"), dict) else data
        out: dict[str, int] = {}
        for key in prompts.REVIEW_CRITERIA:
            try:
                out[key] = min(10, max(1, round(float(raw[key]))))
            except (KeyError, TypeError, ValueError):
                continue
        return out if len(out) >= len(prompts.REVIEW_CRITERIA) - 1 else {}

    @staticmethod
    def _scrape(reply: str) -> dict | None:
        found = {k.lower(): float(v) for k, v in _CRITERION_RE.findall(reply)}
        return {"criteria": found, "issues": []} if found else None

    def apply_review(self, code: str, run: TestRun, spec: AppSpec, req: BuildRequest,
                     review: CodeReview, attempts: list[Attempt]) -> tuple[str, TestRun, bool]:
        """One round on the reviewer's issues, kept only if the checks do not get worse."""
        if not review.issues or (review.score or 0) >= REVIEW_GOOD_ENOUGH:
            return code, run, False
        if len(code.splitlines()) > MAX_REVISE_LINES:
            attempts.append(Attempt(step="review fixes", kept=False,
                                    detail=f"skipped: the app is over {MAX_REVISE_LINES} "
                                           "lines, too long to rewrite reliably"))
            return code, run, False
        self.progress("Improving the app from the review")
        try:
            reply = self._ask("improve", prompts.fill(
                prompts.FIXER, problems="\n".join(f"- {i}" for i in review.issues)),
                self.brief(req, spec) + "\n\nCode:\n```python\n" + code + "```",
                temperature=0.2)
        except LLMError as exc:
            attempts.append(Attempt(step="review fixes", detail=f"failed: {exc}", kept=False))
            return code, run, False
        candidate, _ = self.prepare(reply)
        candidate_run = self.test(candidate)
        old = checks.check_points(code, run, spec, req)
        new = checks.check_points(candidate, candidate_run, spec, req)
        kept = new >= old and candidate.strip() != code.strip()
        attempts.append(Attempt(step="review fixes", kept=kept,
                                detail="; ".join(review.issues)[:250]
                                + ("" if kept else " -> not kept (checks got worse or no "
                                                   "change)")))
        return (candidate, candidate_run, True) if kept else (code, run, False)

    # -- run -----------------------------------------------------------------------

    def build(self, req: BuildRequest) -> BuildResult:
        started = time.perf_counter()
        attempts: list[Attempt] = []
        spec = self.plan(req)
        attempts.append(Attempt(step="plan", detail=f"{spec.title}: "
                                + ", ".join(f.name for f in spec.features)))
        code, notes = self.prepare(self.write(spec, req))
        attempts.append(Attempt(step="write", detail=f"{len(code.splitlines())} lines"
                                + (f"; auto-fixed: {', '.join(notes)}" if notes else "")))
        run = self.test(code)
        attempts.append(Attempt(step="test", detail=_run_summary(run)))
        code, run = self.repair(code, run, spec, req, attempts)

        review: CodeReview | None = None
        if req.review:
            review = self.review(code, spec, req)
            code, run, changed = self.apply_review(code, run, spec, req, review, attempts)
            if changed:
                review = self.review(code, spec, req)

        report = checks.build_report(code, run, spec, req, review=review, attempts=attempts)
        info = None if cx.syntax_error(code) else cx.inspect(code)
        requirements = cx.requirements_for(info) if info else "streamlit>=1.38\n"
        return BuildResult(spec=spec, code=code, requirements=requirements,
                           readme=readme(spec, requirements), report=report,
                           provider=getattr(self.llm, "last_provider", None) or self.llm.name,
                           minutes=round((time.perf_counter() - started) / 60, 1))


def _title(idea: str) -> str:
    words = [w for w in re.findall(r"[A-Za-z0-9']+", idea)
             if w.lower() not in {"a", "an", "the", "app", "that", "to", "for", "which",
                                  "simple", "build", "make", "create", "i", "want"}][:4]
    return " ".join(w.capitalize() for w in words) or "My App"


def _run_summary(run: TestRun) -> str:
    if not run.ran:
        return run.note or "not run"
    if run.errors:
        first = run.errors[0]
        return f"{len(run.errors)} error(s); first {first.when}: {first.kind}"
    return f"started, {run.clicked}/{len(run.buttons)} button(s) clicked, no errors"


def readme(spec: AppSpec, requirements: str) -> str:
    features = "\n".join(f"- **{f.name}**" + (f": {f.how}" if f.how else "")
                         for f in spec.features)
    return (f"# {spec.title}\n\n{spec.summary}\n\n## Features\n\n{features}\n\n"
            "## Run it\n\n```bash\npip install -r requirements.txt\nstreamlit run app.py\n```\n\n"
            f"Requirements: {', '.join(requirements.split())}.\n\n"
            "_Generated with [AI App Builder](https://github.com/Gagandeep254/ai-app-builder)"
            " and tested headless: every button was clicked before it was handed over._\n")
