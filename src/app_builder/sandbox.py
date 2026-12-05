"""Run a generated app for real, headless, the way a first user would try it.

The app is loaded with Streamlit's AppTest in a separate Python process (so a crash or an
endless loop cannot take the builder down), with a time limit, an empty working folder and
no API keys in its environment. The runner fills in the text and number inputs with sample
values and clicks every button once, collecting any exception with the line it came from.

This is a smoke test, not a security sandbox: code is only run after the static checks
in code.py have rejected file, network, process and eval access.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from app_builder.models import AppError, TestRun

RUN_TIMEOUT = 30  # seconds for one script run inside AppTest
TOTAL_TIMEOUT = 180  # seconds for the whole smoke test
MAX_CLICKS = 12
_SECRETS = ("KEY", "TOKEN", "SECRET", "PASSWORD")

RUNNER = r'''
import json, re, sys, time
from streamlit.testing.v1 import AppTest

path, timeout, max_clicks = sys.argv[1], float(sys.argv[2]), int(sys.argv[3])
out = {"errors": [], "title": "", "buttons": [], "clicked": 0, "inputs": 0, "outputs": 0}
seen = set()

def collect(at, when):
    for e in at.exception:
        trace = "\n".join(e.stack_trace or [])
        lines = re.findall(r'app\.py", line (\d+)', trace)
        key = (e.type, str(e.value) if hasattr(e, "value") else "", lines[-1] if lines else "")
        if key in seen:
            continue
        seen.add(key)
        kind = getattr(e.proto, "type", "") or "Exception"
        out["errors"].append({"when": when, "kind": kind,
                              "message": str(e.message)[:300],
                              "line": int(lines[-1]) if lines else None})

def fill(at):
    for w in at.text_input:
        if not w.value:
            w.input("Sample")
    for w in at.text_area:
        if not w.value:
            w.input("Sample text")
    for w in at.number_input:
        lo = w.proto.min if w.proto.has_min else None
        hi = w.proto.max if w.proto.has_max else None
        target = 10 if lo is None or lo <= 10 else lo
        if hi is not None and target > hi:
            target = hi
        w.set_value(type(w.value)(target) if w.value is not None else target)

started = time.time()
at = AppTest.from_file(path, default_timeout=timeout)
try:
    at.run()
except Exception as exc:
    out["errors"].append({"when": "first load", "kind": type(exc).__name__,
                          "message": str(exc)[:300], "line": None})
    print("@@RESULT@@" + json.dumps(out))
    sys.exit(0)
collect(at, "first load")
titles = [t.value for t in at.title] + [h.value for h in at.header]
out["title"] = titles[0] if titles else ""
out["buttons"] = [b.label for b in at.button]
out["inputs"] = sum(len(getattr(at, n)) for n in (
    "text_input", "number_input", "selectbox", "date_input", "slider", "text_area",
    "checkbox", "radio", "multiselect", "time_input", "toggle", "select_slider"))
if not at.exception:
    try:
        fill(at)
        at.run()
        collect(at, "after filling in the inputs")
    except Exception as exc:
        out["errors"].append({"when": "filling in the inputs", "kind": type(exc).__name__,
                              "message": str(exc)[:300], "line": None})
    for i in range(min(len(out["buttons"]), max_clicks)):
        if i >= len(at.button):
            break
        label = at.button[i].label
        try:
            at.button[i].click().run()
        except Exception as exc:
            out["errors"].append({"when": f'clicking "{label}"', "kind": type(exc).__name__,
                                  "message": str(exc)[:300], "line": None})
            continue
        out["clicked"] += 1
        collect(at, f'after clicking "{label}"')
        try:  # the run after a click sees the state the click left behind
            at.run()
        except Exception as exc:
            out["errors"].append({"when": f'on the run after clicking "{label}"',
                                  "kind": type(exc).__name__, "message": str(exc)[:300],
                                  "line": None})
            continue
        collect(at, f'on the run after clicking "{label}"')
out["outputs"] = sum(len(getattr(at, n, [])) for n in (
    "dataframe", "table", "metric", "markdown", "success", "info", "warning", "json",
    "subheader", "caption", "code", "text")) + len(at.get("arrow_vega_lite_chart"))
out["seconds"] = round(time.time() - started, 1)
print("@@RESULT@@" + json.dumps(out))
'''


def smoke_test(code: str, *, total_timeout: float = TOTAL_TIMEOUT) -> TestRun:
    started = time.perf_counter()
    env = {k: v for k, v in os.environ.items() if not any(s in k.upper() for s in _SECRETS)}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    with tempfile.TemporaryDirectory(prefix="app-builder-") as folder:
        app = Path(folder, "app.py")
        app.write_text(code, encoding="utf-8")
        runner = Path(folder, "_runner.py")
        runner.write_text(RUNNER, encoding="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, str(runner), str(app), str(RUN_TIMEOUT), str(MAX_CLICKS)],
                cwd=folder, env=env, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=total_timeout)
        except subprocess.TimeoutExpired:
            return TestRun(ran=False, seconds=round(time.perf_counter() - started, 1),
                           errors=[AppError(when="running", kind="Timeout",
                                            message=f"the app did not finish within "
                                                    f"{total_timeout:.0f} seconds")],
                           note="timed out (an endless loop or a very slow step)")
    marker = proc.stdout.rfind("@@RESULT@@")
    if marker == -1:
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-3:]
        return TestRun(ran=False, seconds=round(time.perf_counter() - started, 1),
                       errors=[AppError(when="starting", kind="RunnerError",
                                        message=" ".join(tail)[:300] or "no output")],
                       note="the test runner could not load the app")
    data = json.loads(proc.stdout[marker + len("@@RESULT@@"):].strip().splitlines()[0])
    return TestRun(ran=True, errors=[AppError(**e) for e in data["errors"]],
                   title=data["title"], buttons=data["buttons"], clicked=data["clicked"],
                   inputs=data["inputs"], outputs=data["outputs"],
                   seconds=round(time.perf_counter() - started, 1))
