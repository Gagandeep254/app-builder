"""One prompt per role. The first line names the role (the test fake answers by it)."""

from __future__ import annotations

RULES = """Rules for the code:
- One file, app.py, for Streamlit 1.38 or newer. Start with `import streamlit as st`.
- Import only the libraries you actually use. Allowed: streamlit, pandas, numpy, altair
  and small standard library modules such as math, random, datetime, json, re.
- Put input widgets (st.text_input, st.number_input, st.selectbox...) at the top level or
  in an st.form, never inside `if st.button(...)`: a widget created after a click vanishes
  on the next click.
- Never read or write files, never use the network, os, sys, subprocess, eval, exec, open
  or input(). Keep data in st.session_state (initialise every key before using it).
- Use current APIs: st.rerun (not experimental_rerun), st.columns, st.cache_data, and
  pd.concat (DataFrame.append no longer exists).
- Every button must work. Check inputs before using them and show st.warning for missing
  values instead of crashing.
- Start with st.set_page_config(page_title=..., page_icon=...) and st.title(...).
- Write complete, working code: no TODO, no placeholders, no `pass` stubs."""

PLANNER = """ROLE: planner
You design small, useful Streamlit apps. Plan the app described below.
Reply with JSON only, in exactly this shape:
{{"title": "short app name",
  "summary": "one sentence: what the app does and for whom",
  "features": [{{"name": "feature in a few words", "how": "the widgets and logic for it"}}],
  "state": ["what the app keeps in st.session_state"]}}
Include every feature the user listed, plus at most 2 small ones that make the app
complete (for example a reset button or a summary). 3 to 7 features in total."""

WRITER = """ROLE: writer
You are a senior Python developer. Write the complete Streamlit app below.
""" + RULES + """
Reply with the full code in one ```python block and nothing else."""

FIXER = """ROLE: fixer
The Streamlit app below has problems found by running it and checking it:
{problems}
Fix every problem and keep all existing features. Change as little as needed.
""" + RULES + """
Reply with the full corrected code in one ```python block and nothing else."""

PATCH = """ROLE: patch
Running a Streamlit app raised this error:
{error}
It happens in this part of the app (lines {first}-{last}):
```python
{snippet}
```
Rewrite ONLY this part so the error cannot happen (for example: check that a list or
table is not empty, that a key exists, or that an input has a value, and show st.warning
instead). Keep its name, its purpose and its indentation. Do not add imports.
Reply with only the corrected part in one ```python block."""

REWRITE_NOTE = """
A previous version of this app failed with these problems; make sure the new one avoids
them:
{problems}"""

FEATURES = """ROLE: features
The Streamlit app below is missing these features:
{missing}
Add them, keep everything that already works, and give each new feature a clear label in
the UI.
""" + RULES + """
Reply with the full updated code in one ```python block and nothing else."""

REVIEW_CRITERIA = ("features", "usability", "correctness", "code_quality", "layout")
CRITIC = """ROLE: critic
You review a Streamlit app against what the user asked for. Score each criterion 1-10:
features (everything asked for is there and works), usability (clear labels, sensible
defaults, helpful messages), correctness (logic and calculations are right), code_quality
(readable, no duplication, good names), layout (tidy use of columns, sections, sidebar).
Reply with JSON only:
{{"criteria": {{"features": 0, "usability": 0, "correctness": 0, "code_quality": 0,
  "layout": 0}},
  "summary": "one or two sentences",
  "issues": ["specific problem and how to fix it", "..."]}}
List at most 4 issues, only real ones. An empty list is fine."""


def fill(template: str, **values: object) -> str:
    return template.format(**values)
