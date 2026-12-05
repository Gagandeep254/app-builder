"""Working with the generated code without running it: extract it from the model's reply,
repair the outdated APIs small models love, and inspect it with the AST (imports, risky
calls, placeholders, UI elements, which features it mentions).
"""

from __future__ import annotations

import ast
import builtins
import re
from dataclasses import dataclass, field

# Libraries a generated app may use: they are installed with Streamlit, or part of Python.
THIRD_PARTY = {"streamlit": "streamlit", "pandas": "pandas", "numpy": "numpy",
               "altair": "altair"}
STDLIB = frozenset("""
math random datetime time json re statistics collections itertools functools dataclasses
typing string decimal fractions uuid calendar textwrap enum copy operator io csv hashlib
""".split())
ALLOWED = STDLIB | set(THIRD_PARTY)
# Calls a small generated app never needs, and that could touch the machine it runs on.
RISKY_CALLS = {"eval", "exec", "compile", "__import__", "open", "input", "breakpoint",
               "globals", "setattr", "delattr"}
INPUT_WIDGETS = {"text_input", "number_input", "selectbox", "date_input", "slider",
                 "text_area", "checkbox", "radio", "multiselect", "time_input",
                 "color_picker", "toggle", "select_slider", "file_uploader", "data_editor",
                 "chat_input", "pills", "segmented_control", "feedback"}
OUTPUT_ELEMENTS = {"write", "dataframe", "table", "metric", "bar_chart", "line_chart",
                   "area_chart", "scatter_chart", "altair_chart", "markdown", "success",
                   "info", "warning", "error", "text", "json", "progress", "subheader",
                   "header", "caption", "code", "map", "plotly_chart", "pyplot",
                   "vega_lite_chart", "balloons", "toast"}
BUTTONS = {"button", "form_submit_button", "download_button"}

_FENCE_RE = re.compile(r"```[a-zA-Z0-9_+-]*[ \t]*\n(.*?)(?:```|\Z)", re.DOTALL)


def extract_code(reply: str) -> str:
    """The Python code in a model reply: the largest fenced block (an unclosed fence at the
    end, cut off by the output limit, counts too), otherwise the reply minus prose lines."""
    reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL | re.IGNORECASE)
    blocks = [m.group(1) for m in _FENCE_RE.finditer(reply)]
    if blocks:
        code = max(blocks, key=len)
    else:
        lines = reply.strip().splitlines()
        start = next((i for i, ln in enumerate(lines)
                      if re.match(r"\s*(import |from |#|@|def |class |st\.)", ln)), 0)
        code = "\n".join(lines[start:])
    return code.strip("\n") + "\n"


# (pattern, replacement, note). Order matters: specific before general.
_FIXES: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(r"\bst\.experimental_rerun\("), "st.rerun(",
     "st.experimental_rerun -> st.rerun"),
    (re.compile(r"\bst\.beta_(columns|expander|container)\("), r"st.\1(",
     "st.beta_* -> current name"),
    (re.compile(r"\bst\.experimental_memo\b"), "st.cache_data", "experimental_memo -> cache_data"),
    (re.compile(r"\bst\.experimental_singleton\b"), "st.cache_resource",
     "experimental_singleton -> cache_resource"),
    (re.compile(r"\bst\.cache\b(?!_)"), "st.cache_data", "st.cache -> st.cache_data"),
    (re.compile(r"\buse_column_width\s*="), "use_container_width=",
     "use_column_width -> use_container_width"),
    (re.compile(r"\bst\.experimental_get_query_params\(\)"), "st.query_params",
     "experimental_get_query_params -> st.query_params"),
]
# df = df.append(row, ignore_index=True)  ->  pd.concat (DataFrame.append was removed)
_APPEND_RE = re.compile(
    r"^(?P<indent>[ \t]*)(?P<target>[\w.]+(?:\[[^\]\n]+\])?)\s*=\s*(?P=target)\.append\("
    r"(?P<row>.+?)\s*,\s*ignore_index\s*=\s*True\s*\)\s*$", re.MULTILINE)


def auto_fix(code: str) -> tuple[str, list[str]]:
    """Repair outdated APIs that crash on current Streamlit and pandas. Returns the new
    code and a note per kind of fix made."""
    notes: list[str] = []
    for pattern, replacement, note in _FIXES:
        code, count = pattern.subn(replacement, code)
        if count:
            notes.append(note)
    if re.search(r"^import pandas as pd\b", code, re.MULTILINE):
        def concat(m: re.Match[str]) -> str:
            row = m.group("row").strip()
            frame = row if row.startswith("pd.DataFrame") else f"pd.DataFrame([{row}])"
            return (f"{m.group('indent')}{m.group('target')} = pd.concat("
                    f"[{m.group('target')}, {frame}], ignore_index=True)")

        code, count = _APPEND_RE.subn(concat, code)
        if count:
            notes.append("DataFrame.append -> pd.concat")
    code, removed = remove_unused_imports(code)
    if removed:
        notes.append(f"removed {removed} unused import(s)")
    if not code.endswith("\n"):
        code += "\n"
    return code, notes


def remove_unused_imports(code: str) -> tuple[str, int]:
    """Small models import every library they were told is allowed; drop the unused ones
    (streamlit always stays). Only top-level `import x` / `import x as y` lines."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return code, 0
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    lines = code.splitlines(keepends=True)
    drop: list[int] = []
    for node in tree.body:
        if not isinstance(node, ast.Import) or node.lineno != node.end_lineno:
            continue
        keep = [a for a in node.names if a.name == "streamlit"
                or (a.asname or a.name.split(".")[0]) in used]
        if len(keep) == len(node.names):
            continue
        if keep:
            names = ", ".join(a.name + (f" as {a.asname}" if a.asname else "") for a in keep)
            lines[node.lineno - 1] = f"import {names}\n"
        else:
            drop.append(node.lineno - 1)
    removed = len(drop)
    for index in reversed(drop):
        del lines[index]
    return "".join(lines), removed


def enclosing_block(code: str, line: int) -> tuple[int, int] | None:
    """1-based (first, last) line of the top-level function or statement that contains
    `line`, decorators included. None if the code does not parse."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None
    for node in tree.body:
        first = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
        if first <= line <= (node.end_lineno or node.lineno):
            return first, node.end_lineno or node.lineno
    return None


def replace_lines(code: str, first: int, last: int, new: str) -> str:
    lines = code.splitlines(keepends=True)
    return "".join(lines[:first - 1]) + new.rstrip("\n") + "\n" + "".join(lines[last:])


def widgets_inside_buttons(code: str) -> list[str]:
    """Input widgets created only after a button click vanish on the next click, so the
    user can never submit them: `if st.button("Add"): name = st.text_input(...)`.
    Functions called from such a block count too."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    functions = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}

    def is_button(test: ast.expr) -> bool:
        return isinstance(test, ast.Call) and _st_name(test.func) == "button"

    def widgets_in(nodes: list[ast.stmt], seen: set[str]) -> list[str]:
        found = []
        for node in nodes:
            for call in (n for n in ast.walk(node) if isinstance(n, ast.Call)):
                name = _st_name(call.func)
                if name in INPUT_WIDGETS:
                    found.append(f"st.{name} on line {call.lineno}")
                elif isinstance(call.func, ast.Name) and call.func.id in functions \
                        and call.func.id not in seen:
                    seen.add(call.func.id)
                    found += widgets_in(functions[call.func.id].body, seen)
        return found

    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and is_button(node.test):
            out += widgets_in(node.body, set())
    return sorted(set(out), key=lambda s: int(s.rsplit(" ", 1)[1]))


_BUILTINS = frozenset(dir(builtins)) | {"__name__", "__file__"}


_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def _walk_scope(nodes: list[ast.AST]):
    """Like ast.walk, but does not enter function, lambda or class bodies (their names
    are local to them). The function or class node itself is still yielded."""
    stack = list(nodes)
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, _SCOPES):
            stack.extend(getattr(node, "decorator_list", []))
            continue
        stack.extend(ast.iter_child_nodes(node))


def _bound_names(nodes) -> set[str]:
    bound: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store | ast.Del):
            bound.add(node.id)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            bound.add(node.name)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, ast.alias):
            bound.add((node.asname or node.name).split(".")[0])
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, ast.MatchAs | ast.MatchStar) and node.name:
            bound.add(node.name)
        elif isinstance(node, ast.Global | ast.Nonlocal):
            bound.update(node.names)
    return bound


def undefined_names(code: str) -> list[tuple[str, int]]:
    """(name, first line) for names that are used where they are not defined: the
    typical small-model mistake is using a variable at the top level that only exists
    inside a function. Module names are visible in functions; function locals are not
    visible outside. (Order within a scope is not checked.)"""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    module = _bound_names(_walk_scope(tree.body)) | _BUILTINS
    first: dict[str, int] = {}

    def report(nodes, bound: set[str]) -> None:
        for node in nodes:
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) \
                    and node.id not in bound:
                first[node.id] = min(first.get(node.id, node.lineno), node.lineno)

    top_level = list(_walk_scope(tree.body))
    report(top_level, module)
    # outermost functions, lambdas and classes; anything nested inside is checked with
    # them, so a nested function may use its parent's names
    for scope in (n for n in top_level if isinstance(n, _SCOPES)):
        inner = list(ast.walk(scope))
        report(inner, module | _bound_names(inner))
    return sorted(first.items(), key=lambda item: item[1])


def unused_functions(code: str) -> list[str]:
    """Functions that are defined but never called or passed anywhere (for example as an
    on_click callback): usually a feature that was written but never wired up."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    defined = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)
            and isinstance(n.ctx, ast.Load)}
    return [f"{f.name}() on line {f.lineno}" for f in defined
            if f.name not in used and not f.decorator_list]


def _state_key(node: ast.AST) -> str | None:
    """'history' for st.session_state["history"] or st.session_state.history."""
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) \
            and node.value.attr == "session_state" and isinstance(node.slice, ast.Constant):
        return str(node.slice.value)
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute) \
            and node.value.attr == "session_state":
        return node.attr
    return None


def state_never_saved(code: str) -> list[str]:
    """Keys read from st.session_state that the app never writes: the app thinks it
    remembers something (a history, a list of items) but it is lost on the next click."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    read: dict[str, int] = {}
    written: set[str] = set()
    methods = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    for node in ast.walk(tree):
        if id(node) in methods:  # st.session_state.get(...) is a call, not a key
            continue
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and isinstance(node.func.value, ast.Attribute) \
                and node.func.value.attr == "session_state":
            if node.func.attr == "update":
                return []  # writes keys we cannot see
            if node.args and isinstance(node.args[0], ast.Constant):
                key = str(node.args[0].value)
                if node.func.attr == "get":
                    read.setdefault(key, node.lineno)
                elif node.func.attr in {"setdefault", "__setitem__"}:
                    written.add(key)
        elif isinstance(node, ast.Assign | ast.AugAssign | ast.AnnAssign):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                for part in ast.walk(target):
                    if key := _state_key(part):
                        written.add(key)
        elif (key := _state_key(node)) and isinstance(getattr(node, "ctx", None), ast.Load):
            read.setdefault(key, node.lineno)
    return [f"{key} (read on line {line})" for key, line in
            sorted(read.items(), key=lambda kv: kv[1]) if key not in written]


def syntax_error(code: str) -> str:
    """'' when the code parses, otherwise a short description with the line number."""
    try:
        ast.parse(code)
    except SyntaxError as exc:
        return f"line {exc.lineno}: {exc.msg}"
    return ""


@dataclass
class Inspection:
    """What the AST tells us about an app that parses."""

    imports: set[str] = field(default_factory=set)
    risky: list[str] = field(default_factory=list)
    placeholders: list[str] = field(default_factory=list)
    calls: dict[str, int] = field(default_factory=dict)  # st.<name> -> count
    strings: list[str] = field(default_factory=list)
    names: set[str] = field(default_factory=set)
    uses_state: bool = False

    @property
    def not_allowed(self) -> list[str]:
        return sorted(m for m in self.imports if m not in ALLOWED)

    def count(self, names: set[str]) -> int:
        return sum(n for k, n in self.calls.items() if k in names)

    @property
    def has_title(self) -> bool:
        return self.count({"title", "header"}) > 0 or "page_title" in self.names


def _st_name(func: ast.expr) -> str:
    """'button' for st.button(...), st.sidebar.button(...) and col.button(...)."""
    return func.attr if isinstance(func, ast.Attribute) else ""


def inspect(code: str) -> Inspection:
    info = Inspection()
    tree = ast.parse(code)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            info.imports.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            info.imports.add(node.module.split(".")[0])
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in RISKY_CALLS:
                info.risky.append(f"{node.func.id}() on line {node.lineno}")
            elif name := _st_name(node.func):
                info.calls[name] = info.calls.get(name, 0) + 1
            for kw in node.keywords:
                if kw.arg:
                    info.names.add(kw.arg)
        elif isinstance(node, ast.Attribute):
            if node.attr == "session_state":
                info.uses_state = True
            if node.attr.startswith("__") and node.attr not in {"__name__", "__init__"}:
                info.risky.append(f"access to {node.attr} on line {node.lineno}")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            info.strings.append(node.value)
        elif isinstance(node, ast.Name):
            info.names.add(node.id)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            info.names.add(node.name)
            body = [s for s in node.body if not (isinstance(s, ast.Expr)
                                                 and isinstance(s.value, ast.Constant)
                                                 and isinstance(s.value.value, str))]
            if body and all(isinstance(s, ast.Pass) or (isinstance(s, ast.Expr) and isinstance(
                    s.value, ast.Constant) and s.value.value is Ellipsis) for s in body):
                info.placeholders.append(f"empty function {node.name}() on line {node.lineno}")
    for number, line in enumerate(code.splitlines(), 1):
        if re.search(r"#\s*(?:TODO|FIXME|your code here|implement (?:this|here)|add your)",
                     line, re.IGNORECASE):
            info.placeholders.append(f"line {number}: {line.strip()[:60]}")
    return info


_WORD_RE = re.compile(r"[A-Za-z][a-z]+|[A-Z]+(?![a-z])|\d+")
STOPWORDS = frozenset("""
a an the and or of to in on at by for with from as into is are be can should will user users
app it its this that each all any some show shows display displays let lets allow allows way
able option options using use new my your their them via per one
""".split())


def stem(word: str) -> str:
    """A tiny stemmer, enough to match 'weekly' with 'week' and 'planner' with 'plan'."""
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"  # categories -> category
    for suffix in ("ing", "ly", "ed", "er", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "aeiouls":
        word = word[:-1]  # plann -> plan, runn -> run
    return word


def tokens(text: str) -> set[str]:
    """Lowercase word stems in prose or code (snake_case and camelCase are split)."""
    out = set()
    for word in _WORD_RE.findall(text.replace("_", " ")):
        w = word.lower()
        if len(w) > 2 and w not in STOPWORDS:
            out.add(stem(w))
    return out


# What a Streamlit element shows, in the words people use when they ask for it.
ELEMENT_WORDS = {
    "dataframe": "table list", "table": "table list", "data_editor": "table list edit",
    "bar_chart": "chart graph bar", "line_chart": "chart graph line trend",
    "area_chart": "chart graph", "scatter_chart": "chart graph", "altair_chart": "chart graph",
    "pyplot": "chart graph plot", "plotly_chart": "chart graph", "metric": "metric total",
    "download_button": "download export", "file_uploader": "upload import",
    "date_input": "date day", "slider": "slider range", "progress": "progress",
}


def feature_coverage(feature: str, info: Inspection) -> float:
    """Share of a feature's key words that appear in the app's labels, strings, names or
    the kind of elements it shows (st.dataframe counts as a table)."""
    wanted = tokens(feature)
    if not wanted:
        return 1.0
    shown = " ".join(ELEMENT_WORDS.get(name, "") for name in info.calls)
    have = tokens(" ".join(info.strings)) | tokens(" ".join(info.names)) | tokens(shown)
    return len(wanted & have) / len(wanted)


def requirements_for(info: Inspection) -> str:
    """requirements.txt for the generated app: only what it imports, Streamlit always."""
    packages = {"streamlit>=1.38"}
    for module in info.imports:
        if module in THIRD_PARTY and module != "streamlit":
            packages.add(THIRD_PARTY[module])
    return "\n".join(sorted(packages)) + "\n"
