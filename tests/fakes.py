"""Sample apps and a fake LLM that answers every builder role, often badly on purpose."""

from __future__ import annotations

import json

from app_builder.llm.base import LLMError, Message
from app_builder.models import AppError, TestRun
from app_builder.prompts import REVIEW_CRITERIA

FEATURES = ["add an expense with amount and category", "total spent per category chart"]

GOOD_APP = '''import pandas as pd
import streamlit as st

st.set_page_config(page_title="Expense Tracker", page_icon="💸")
st.title("Expense Tracker")

if "expenses" not in st.session_state:
    st.session_state.expenses = []

st.subheader("Add an expense")
amount = st.number_input("Amount", min_value=0.0, step=1.0)
category = st.selectbox("Category", ["Food", "Transport", "Fun"])
if st.button("Add expense"):
    if amount <= 0:
        st.warning("Enter an amount above zero.")
    else:
        st.session_state.expenses.append({"amount": amount, "category": category})
        st.success("Added.")

if st.session_state.expenses:
    df = pd.DataFrame(st.session_state.expenses)
    st.dataframe(df)
    st.subheader("Total spent per category")
    st.bar_chart(df.groupby("category")["amount"].sum())
else:
    st.info("No expenses yet.")

if st.button("Reset"):
    st.session_state.expenses = []
    st.rerun()
'''

CRASH_APP = GOOD_APP.replace('st.success("Added.")', 'st.success(st.session_state["total"])')

OLD_API_APP = '''import pandas as pd
import streamlit as st

st.title("Expense Tracker")
if "df" not in st.session_state:
    st.session_state.df = pd.DataFrame(columns=["amount", "category"])
amount = st.number_input("Amount", min_value=0.0)
category = st.selectbox("Category", ["Food", "Transport"])
if st.button("Add expense"):
    st.session_state.df = st.session_state.df.append({"amount": amount, "category": category}, ignore_index=True)
    st.experimental_rerun()
st.dataframe(st.session_state.df)
st.subheader("Total spent per category")
st.bar_chart(st.session_state.df.groupby("category")["amount"].sum())
'''

UNSAFE_APP = GOOD_APP.replace("import pandas as pd", "import os\nimport pandas as pd").replace(
    'st.success("Added.")', 'os.system("echo added")')

SYNTAX_APP = GOOD_APP.replace('if st.button("Reset"):', 'if st.button("Reset")')

STUB_APP = GOOD_APP + '''

def export_report():
    pass  # TODO: implement
'''

NO_CHART_APP = GOOD_APP.replace('    st.subheader("Total spent per category")\n', "").replace(
    '    st.bar_chart(df.groupby("category")["amount"].sum())\n', "")


def fenced(code: str, prose: bool = True) -> str:
    text = f"```python\n{code}```"
    return f"Sure! Here is your app:\n\n{text}\n\nRun it with streamlit run app.py." \
        if prose else text


def plan_json(features: list[str] | None = None) -> str:
    return json.dumps({
        "title": "Expense Tracker",
        "summary": "Track daily expenses and see where the money goes.",
        "features": [{"name": f, "how": "widgets"} for f in (features or FEATURES)]
        + [{"name": "Reset all data", "how": "a button that clears the list"}],
        "state": ["expenses: list of dicts"],
    })


def review_json(score: int = 8, issues: list[str] | None = None) -> str:
    return json.dumps({"criteria": {k: score for k in REVIEW_CRITERIA},
                       "summary": "Works and is easy to use.", "issues": issues or []})


class FakeLLM:
    """Replies by role. Each role takes a list of replies (used in order, the last one
    repeats) so a test can script exactly how the model misbehaves."""

    name = "fake"

    def __init__(self, **replies: list[str] | str) -> None:
        self.replies = {k: ([v] if isinstance(v, str) else list(v)) for k, v in replies.items()}
        self.replies.setdefault("planner", [plan_json()])
        self.replies.setdefault("writer", [fenced(GOOD_APP)])
        self.replies.setdefault("fixer", [fenced(GOOD_APP)])
        self.replies.setdefault("features", [fenced(GOOD_APP)])
        self.replies.setdefault("critic", [review_json()])
        self.calls: list[tuple[str, str, str, dict]] = []

    def roles(self) -> list[str]:
        return [c[0] for c in self.calls]

    def chat(self, messages: list[Message], *, temperature: float = 0.7,
             max_tokens: int = 2048, json_mode: bool = False) -> str:
        system, user = messages[0].content, messages[1].content
        role = system.splitlines()[0].removeprefix("ROLE: ").strip()
        self.calls.append((role, system, user, {"json_mode": json_mode,
                                                "max_tokens": max_tokens}))
        if role == "patch" and "patch" not in self.replies:
            return self._good_patch(system)
        queue = self.replies[role]
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if reply == "RAISE":
            raise LLMError(f"simulated {role} failure")
        return reply

    @staticmethod
    def _good_patch(system: str) -> str:
        """A sensible patch: the failing part, with the bug removed."""
        snippet = system.split("```python\n", 1)[1].split("```", 1)[0]
        return fenced(snippet.replace('st.session_state["total"]', '"Added."'), prose=False)


def fake_tester(code: str) -> TestRun:
    """Fast stand-in for the real smoke test: recognises the sample apps' bugs."""
    if 'st.session_state["total"]' in code:
        return TestRun(ran=True, title="Expense Tracker", buttons=["Add expense", "Reset"],
                       clicked=2, inputs=2, outputs=3,
                       errors=[AppError(when='after clicking "Add expense"', kind="KeyError",
                                        message="st.session_state has no key \"total\"",
                                        line=18)])
    if "experimental_rerun" in code or ".append({" in code and "df.append" in code:
        return TestRun(ran=True, title="Expense Tracker", buttons=["Add expense"], clicked=1,
                       inputs=2, errors=[AppError(when='after clicking "Add expense"',
                                                  kind="AttributeError", message="old API")])
    return TestRun(ran=True, title="Expense Tracker", buttons=["Add expense", "Reset"],
                   clicked=2, inputs=2, outputs=4, seconds=1.0)
