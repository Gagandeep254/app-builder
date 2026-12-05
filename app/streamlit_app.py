"""Streamlit UI for the AI App Builder.  Run:  streamlit run app/streamlit_app.py"""

from __future__ import annotations

import logging
import subprocess
import sys
import tempfile
from pathlib import Path

import streamlit as st

from app_builder.agent import AppBuilder
from app_builder.config import provider_specs
from app_builder.llm import LLMError, build_llm
from app_builder.models import BuildRequest, BuildResult

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

st.set_page_config(page_title="AI App Builder", page_icon="🛠️", layout="wide")

STATUS_ICON = {"Passed": "✅", "Failed": "❌", "Warning": "⚠️"}
CRITERIA_LABELS = {"features": "Features", "usability": "Usability",
                   "correctness": "Correctness", "code_quality": "Code quality",
                   "layout": "Layout"}
PREVIEW_PORT = 8600
SAFE_TO_PREVIEW = ("Valid Python", "Only safe, available libraries", "No risky operations")
EXAMPLES = {
    "": ("", ""),
    "Habit tracker": ("A habit tracker where I can add daily habits and tick them off",
                      "add a new habit\nmark a habit as done today\n"
                      "show a streak count for each habit\nreset all habits"),
    "Expense tracker": ("Track my daily expenses and see where the money goes",
                        "add an expense with amount, category and date\n"
                        "table of all expenses\nbar chart of spending per category\n"
                        "total spent metric"),
    "Quiz game": ("A multiple-choice quiz about world capitals with a score",
                  "show one question at a time\ncheck the answer and show if it is correct\n"
                  "keep the score\nrestart the quiz"),
    "Unit converter": ("A unit converter for length, weight and temperature",
                       "choose the category and units\nconvert the value instantly\n"
                       "show a history of conversions"),
}


def md_table(header: list[str], rows: list[list[str]]) -> str:
    def cell(value: object) -> str:
        return str(value).replace("|", "\\|").replace("\n", " ")

    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in rows]
    return "\n".join(lines)


def start_preview(result: BuildResult) -> str:
    """Run the generated app with Streamlit on another port so it can be tried right away."""
    stop_preview()
    folder = Path(tempfile.gettempdir(), "ai-app-builder-preview", result.folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in result.files().items():
        (folder / name).write_text(content, encoding="utf-8")
    st.session_state["preview"] = subprocess.Popen(
        [sys.executable, "-m", "streamlit", "run", "app.py", "--server.headless", "true",
         "--server.port", str(PREVIEW_PORT), "--browser.gatherUsageStats", "false"],
        cwd=folder, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return f"http://localhost:{PREVIEW_PORT}"


def stop_preview() -> None:
    process = st.session_state.pop("preview", None)
    if process is not None and process.poll() is None:
        process.terminate()


def show_report(result: BuildResult) -> None:
    report = result.report
    st.markdown(f"**Score: {report.score}/100**: {report.explanation}")
    rows = [[f"{STATUS_ICON[c.status]} {c.status}", c.name, f"{c.points}/{c.max_points}",
             c.detail] for c in report.checks]
    st.markdown(md_table(["Status", "Check", "Points", "Details"], rows))
    if report.features_covered or report.features_missing:
        st.markdown("**Features**")
        st.markdown("\n".join([f"- ✅ {f}" for f in report.features_covered]
                              + [f"- ❌ {f}" for f in report.features_missing]))
    review = report.review
    if review is not None and review.criteria:
        st.markdown("**Code review**")
        st.markdown(md_table(["Criterion", "Score"],
                             [[CRITERIA_LABELS.get(k, k), f"{v}/10"]
                              for k, v in review.criteria.items()]))
        if review.summary:
            st.caption(review.summary)
        if review.issues:
            st.markdown("\n".join(f"- {i}" for i in review.issues))
    elif review is not None and review.error:
        st.caption(f"Code review unavailable: {review.error}")


def show_test_run(result: BuildResult) -> None:
    run = result.report.test_run
    if not run.ran:
        st.warning(f"The app was not run: {run.note or 'unknown reason'}")
        return
    st.markdown(f"Loaded headless in **{run.seconds:.0f}s**. Text and number inputs were "
                f"filled with sample values, then **{run.clicked} of {len(run.buttons)}** "
                "button(s) were clicked.")
    if run.buttons:
        st.markdown("Buttons: " + ", ".join(f"`{b}`" for b in run.buttons))
    if run.errors:
        rows = [[e.when, e.kind, e.line or "–", e.message] for e in run.errors]
        st.markdown(md_table(["When", "Error", "Line", "Message"], rows))
    else:
        st.success("No errors on load or after any click.")


def show_result(result: BuildResult) -> None:
    report = result.report
    st.subheader(result.spec.title)
    st.caption(result.spec.summary)
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Score", f"{report.score}/100")
    m2.metric("Status", "Ready to use" if report.passed else "Needs work")
    m3.metric("Buttons tested", f"{report.test_run.clicked}/{len(report.test_run.buttons)}")
    m4.metric("Lines of code", result.lines)

    b1, b2, b3 = st.columns(3)
    b1.download_button("Download project (.zip)", result.zip_bytes(),
                       file_name=f"{result.folder}.zip", mime="application/zip",
                       type="primary")
    b2.download_button("Download app.py", result.code, file_name="app.py")
    safe = all(c.passed for c in report.checks if c.name in SAFE_TO_PREVIEW)
    if b3.button("Preview the app", disabled=not safe,
                 help="Runs the app locally on port 8600" if safe
                 else "Only apps that pass the safety checks can be previewed"):
        url = start_preview(result)
        st.success(f"The app is starting at {url} (give it a few seconds).")
        st.link_button("Open the preview", url)

    code_tab, test_tab, report_tab, log_tab, files_tab = st.tabs(
        ["Code", "Test run", "Quality report", "Build log", "README and requirements"])
    with code_tab:
        st.code(result.code, language="python", line_numbers=True)
    with test_tab:
        show_test_run(result)
    with report_tab:
        show_report(result)
    with log_tab:
        for attempt in report.attempts:
            icon = "✅" if attempt.kept else "↩️"
            st.markdown(f"{icon} **{attempt.step}**: {attempt.detail}")
        st.caption(f"Built in {result.minutes} min with {result.provider}.")
    with files_tab:
        st.markdown(result.readme)
        st.code(result.requirements, language=None)


st.title("🛠️ AI App Builder")
st.caption("Describe an app and get a working Streamlit app. Every app is run headless "
           "before you see it: the inputs are filled in, every button is clicked, and any "
           "error is sent back to the model to fix.")

with st.sidebar:
    st.header("LLM providers")
    specs = provider_specs()
    if specs:
        for spec in specs:
            st.write(f"✅ **{spec.name}**  {spec.model or '(auto model)'}")
        st.caption("Tried in this order; the next one is used if one fails.")
    else:
        st.error("No provider configured. Copy `.env.example` to `.env` and set "
                 "`OLLAMA_MODEL` (local) or a Groq / Gemini key.")
    if "preview" in st.session_state and st.button("Stop the preview"):
        stop_preview()

example = st.selectbox("Start from an example (optional)", list(EXAMPLES),
                       format_func=lambda k: k or "Write my own")
idea_default, features_default = EXAMPLES[example]
with st.form("build"):
    idea = st.text_area("What should the app do?", value=idea_default, height=80,
                        placeholder="A habit tracker where I can add daily habits and tick "
                                    "them off")
    features = st.text_area("Features it must have (one per line)", value=features_default,
                            height=120, placeholder="add a new habit\nmark a habit as done")
    c1, c2, c3 = st.columns([2, 1, 1])
    app_name = c1.text_input("App name (optional)")
    fix_rounds = c2.slider("Repair rounds", 0, 6, 3,
                           help="How often the builder may send errors back to be fixed")
    review = c3.checkbox("AI code review", value=True)
    submitted = st.form_submit_button("Build the app", type="primary", disabled=not specs)

if submitted:
    if len(idea.strip()) < 5:
        st.warning("Please describe the app in a sentence.")
        st.stop()
    req = BuildRequest(idea=idea, features=features.splitlines()[:8], app_name=app_name,
                       fix_rounds=fix_rounds, review=review)
    with st.status("Building...", expanded=True) as status:
        try:
            result = AppBuilder(build_llm(), progress=st.write).build(req)
        except LLMError as exc:
            status.update(label="Build failed", state="error")
            st.error(str(exc))
            st.stop()
        status.update(label=f"Done: {result.spec.title}, score {result.report.score}/100",
                      state="complete", expanded=False)
    st.session_state["result"] = result

if "result" in st.session_state:
    show_result(st.session_state["result"])
