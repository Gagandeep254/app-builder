from pathlib import Path

from app_builder import code as cx
from tests.fakes import GOOD_APP, OLD_API_APP, STUB_APP, UNSAFE_APP, fenced


def test_code_is_extracted_from_chatty_replies_and_cut_off_fences():
    assert cx.extract_code(fenced(GOOD_APP)) == GOOD_APP
    cut = "Here you go:\n```python\nimport streamlit as st\nst.title('Hi')\n"
    assert cx.extract_code(cut) == "import streamlit as st\nst.title('Hi')\n"
    bare = "This app shows a title.\nimport streamlit as st\nst.title('Hi')"
    assert cx.extract_code(bare).startswith("import streamlit")
    assert cx.extract_code("<think>plan</think>```python\nx = 1\n```") == "x = 1\n"


def test_outdated_apis_are_repaired():
    fixed, notes = cx.auto_fix(OLD_API_APP)
    assert "experimental_rerun" not in fixed and "st.rerun()" in fixed
    assert "pd.concat([st.session_state.df, pd.DataFrame([{" in fixed
    assert ".append({" not in fixed
    assert cx.syntax_error(fixed) == ""
    assert notes == ["st.experimental_rerun -> st.rerun", "DataFrame.append -> pd.concat"]
    fixed, notes = cx.auto_fix("@st.cache\ndef f(): ...\ncols = st.beta_columns(2)\n")
    assert "@st.cache_data" in fixed and "st.columns(2)" in fixed and len(notes) == 2
    assert cx.auto_fix(GOOD_APP) == (GOOD_APP, [])


def test_inspection_finds_imports_risky_calls_and_stubs():
    info = cx.inspect(GOOD_APP)
    assert info.imports == {"pandas", "streamlit"} and not info.not_allowed
    assert info.uses_state and info.has_title and not info.risky and not info.placeholders
    assert info.count(cx.BUTTONS) == 2 and info.count(cx.INPUT_WIDGETS) == 2
    assert cx.inspect(UNSAFE_APP).not_allowed == ["os"]
    risky = cx.inspect("import streamlit as st\nx = eval(st.text_input('x'))\n"
                       "open('f.txt', 'w')\n().__class__.__subclasses__()\n").risky
    assert len(risky) == 4 and risky[0].startswith("eval()")
    stubs = cx.inspect(STUB_APP).placeholders
    assert any("empty function export_report" in s for s in stubs)
    assert any("TODO" in s for s in stubs)


def test_syntax_errors_are_described_with_the_line():
    assert cx.syntax_error("if True\n    x = 1\n").startswith("line 1")


def test_feature_coverage_reads_labels_and_names():
    info = cx.inspect(GOOD_APP)
    assert cx.feature_coverage("Add an expense with amount and category", info) == 1.0
    assert cx.feature_coverage("Total spent per category chart", info) >= 0.5
    assert cx.feature_coverage("Export to PDF", info) == 0.0


def test_requirements_list_only_what_is_imported():
    assert cx.requirements_for(cx.inspect(GOOD_APP)) == "pandas\nstreamlit>=1.38\n"
    assert cx.requirements_for(cx.inspect("import streamlit as st\nimport math\n")) == \
        "streamlit>=1.38\n"


SAMPLE = (Path(__file__).parent / "data" / "habit_app.txt").read_text(encoding="utf-8")


def test_unused_imports_are_removed():
    # a real reply from qwen2.5:1.5b that imported every allowed module
    fixed, removed = cx.remove_unused_imports(SAMPLE)
    assert removed == 18
    assert fixed.startswith("import streamlit as st\nimport pandas as pd\n\n")
    assert cx.syntax_error(fixed) == ""
    fixed, removed = cx.remove_unused_imports("import math, json\nprint(math.pi)\n")
    assert fixed == "import math\nprint(math.pi)\n" and removed == 0


def test_failing_block_is_found_and_replaced():
    assert cx.enclosing_block(SAMPLE, 38) == (37, 40)  # def mark_done(): ...
    assert cx.enclosing_block(SAMPLE, 63) == (62, 63)  # if st.button("Mark as Done"): ...
    assert cx.enclosing_block("if True\n", 1) is None
    code = "a = 1\ndef f():\n    return 1\nb = 2\n"
    assert cx.replace_lines(code, 2, 3, "def f():\n    return 2") == \
        "a = 1\ndef f():\n    return 2\nb = 2\n"


def test_inputs_created_inside_a_button_block_are_found():
    found = cx.widgets_inside_buttons(SAMPLE)
    assert found == ["st.text_input on line 32"]  # via add_habit(), called on click
    assert cx.widgets_inside_buttons(GOOD_APP) == []


CONVERTER = (Path(__file__).parent / "data" / "converter_app.txt").read_text(encoding="utf-8")


def test_names_only_defined_inside_a_function_are_caught():
    # a real reply: converted_value only exists inside convert(), which is never called
    assert cx.undefined_names(CONVERTER) == [("converted_value", 50)]
    assert cx.unused_functions(CONVERTER) == ["convert() on line 16"]
    assert cx.undefined_names(GOOD_APP) == cx.undefined_names(SAMPLE) == []


def test_scopes_args_comprehensions_and_handlers_are_understood():
    code = "\n".join([
        "def f(a, *args, b=1, **kw):",
        "    x = [i for i in range(3)]",
        "    def g():",
        "        return x + [a]",
        "    try:",
        "        pass",
        "    except ValueError as e:",
        "        print(e, args, kw)",
        "    return g, lambda y: y + b",
        "for k, v in {}.items():",
        "    print(k, v)",
        "total = sum(n for n in [1])",
        "print(missing, f, k, total)",
    ])
    assert cx.undefined_names(code) == [("missing", 13)]
    assert cx.unused_functions("def cb():\n    pass\nimport streamlit as st\n"
                               "st.button('x', on_click=cb)\n") == []


def test_feature_words_match_their_variants_and_elements():
    assert {cx.stem(w) for w in ("weekly", "week")} == {"week"}
    assert {cx.stem(w) for w in ("planner", "plans", "plan")} == {"plan"}
    assert {cx.stem(w) for w in ("categories", "category")} == {"category"}
    info = cx.inspect("import streamlit as st\nst.title('Study Planner')\n"
                      "st.number_input('Hours per week')\nst.dataframe([])\n")
    assert cx.feature_coverage("show a table of the weekly plan", info) == 1.0


def test_state_that_is_read_but_never_saved_is_found():
    # real reply: the history is read from session_state, added to a local copy, and lost
    code = (Path(__file__).parent / "data" / "converter_v2_app.txt").read_text(encoding="utf-8")
    assert cx.state_never_saved(code) == ["conversion_history (read on line 9)"]
    assert cx.state_never_saved(GOOD_APP) == cx.state_never_saved(SAMPLE) == []
    assert cx.state_never_saved("import streamlit as st\nst.session_state.update(a=1)\n"
                                "st.write(st.session_state.a)\n") == []
