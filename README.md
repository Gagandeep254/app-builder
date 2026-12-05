# AI App Builder

[![CI](https://github.com/Gagandeep254/ai-app-builder/actions/workflows/ci.yml/badge.svg)](https://github.com/Gagandeep254/ai-app-builder/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![FastAPI](https://img.shields.io/badge/API-FastAPI-009688)
![Streamlit](https://img.shields.io/badge/UI-Streamlit-FF4B4B)
![License](https://img.shields.io/badge/license-MIT-green)

An AI agent that turns an app idea into a working Streamlit app, and then actually runs
it: it fills in the inputs, clicks every button, and sends any error back to the model
until the app works.

This is the fourth project in my AI tools series. AI-generated code usually *looks*
right. The problems show up when you click something: a `KeyError` on the first click, an
API that was removed two Streamlit versions ago, a variable that only exists inside a
function. So instead of trusting the code, this builder tests it the way a first user
would, and only calls an app ready when it starts and every button works.

It runs completely on your own machine with [Ollama](https://ollama.com), so no API key is
needed. A free Groq or Gemini key works too.

## What it does

- **Plans, then writes.** The idea becomes a plan (title, features, what the app keeps in
  memory), then one complete `app.py`.
- **Runs every app for real.** The app is loaded headless with Streamlit's `AppTest` in a
  separate process with a time limit. Text and number inputs get sample values, every
  button is clicked, and the run *after* each click is checked too, because that's where
  state bugs show up.
- **Repairs what breaks, in small steps.** An error with a line number sends only the
  failing function or block back to the model, and the fixed part is put back in place.
  Small models struggle to reproduce a whole file without copying it unchanged, but they
  fix ten lines well. If that doesn't help, the app is rewritten with the errors listed
  as things to avoid. A repair is kept only if the app doesn't get worse.
- **Fixes common mistakes without asking the model.** `st.experimental_rerun`,
  `st.beta_columns`, `st.cache`, `DataFrame.append` and similar removed APIs are updated
  in code, and unused imports are dropped.
- **Safe by default.** Before anything runs, the code is checked with Python's `ast`:
  only Streamlit, pandas, numpy, altair and small standard-library modules are allowed,
  and `open`, `eval`, `exec`, `os`, `subprocess` and network access are rejected. The
  test process gets an empty folder and no API keys.
- **Catches what tests can't see.** Names used outside the function that defines them,
  functions that are never called, and inputs created inside an `if st.button(...)`
  block (they vanish on the next click).
- **AI code review.** Features, usability, correctness, code quality and layout are
  scored from 1 to 10, and the reviewer's issues get one careful fix round.
- **An honest score.** 70% measured checks and 30% review, every check shown as Passed,
  Failed or Warning, and never above 89 while anything is still wrong.
- **Ready to run.** Download a zip with `app.py`, `requirements.txt` (only what the app
  imports) and a README, or click **Preview** in the web app to try it right away.

## How it works

```mermaid
flowchart TD
    I[Idea and features] --> P[1. Plan<br/>title, features, state]
    P --> W[2. Write app.py]
    W --> F[3. Auto-fix<br/>outdated APIs, unused imports]
    F --> S{4. Static checks<br/>syntax, safety, undefined names}
    S -- safe --> T[5. Run headless<br/>fill inputs, click every button]
    S -- unsafe --> R
    T --> C{Errors or<br/>missing features?}
    C -- yes --> R[6. Repair<br/>patch the failing block,<br/>or rewrite avoiding the errors]
    R --> F
    C -- no --> V[7. Code review<br/>5 criteria, one fix round]
    V --> O[8. Report and zip]
```

Problems I ran into with a small local model, and how they're handled:

| What the model did | What the builder does |
|---|---|
| Used `st.experimental_rerun()`, which no longer exists | Replaced in code before the first run |
| Imported every library from the allowed list (20 imports for a habit tracker) | Unused imports are removed |
| Answered "fix this error" by returning the exact same file, three times in a row | Sends only the failing function, then falls back to a fresh rewrite |
| Wrote `convert()` but never called it, and used its local variable at the top level | Undefined-name and unused-function checks, plus a test run after every click |
| Put `st.text_input` inside `if st.button(...)` | Flagged as "Inputs stay on screen", and the prompt explains why |
| `argmax` of an empty table when "Mark as done" was clicked first | Found by clicking, fixed by patching that function |

## Getting started

```bash
git clone https://github.com/Gagandeep254/ai-app-builder.git
cd ai-app-builder
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"

copy .env.example .env          # macOS/Linux: cp .env.example .env
```

To run it locally with Ollama:

```bash
ollama pull qwen2.5:1.5b
```

```env
OLLAMA_MODEL=qwen2.5:1.5b
LLM_PROVIDERS=ollama
LLM_TIMEOUT_SECONDS=300
```

| How to use it | Command |
|---|---|
| Web app | `streamlit run app/streamlit_app.py` and open http://localhost:8501 |
| REST API | `app-builder-api`, docs at http://localhost:8000/docs |
| Command line | `app-builder "A habit tracker" -f "add a habit" -f "streak per habit" -o habit-app` |
| Docker | `docker compose up --build` (UI on 8501, API on 8000) |

The web app has example ideas to start from, and shows the code, the test run (which
buttons were clicked and any errors with their line), the quality report, the build log
of every repair, and the generated README. **Preview** starts the generated app on port
8600 so you can try it immediately.

## API

```bash
curl -X POST http://localhost:8000/build \
  -H "Content-Type: application/json" \
  -d '{"idea": "A habit tracker where I can tick off daily habits",
       "features": ["add a habit", "mark a habit as done today", "streak per habit"]}'
```

`POST /build/zip` takes the same body and returns the project as a zip file, with the
score in the `X-Build-Score` header.

| Field | Default | Notes |
|---|---|---|
| `idea` | required | what the app should do |
| `features` | `[]` | features the app must have (up to 8) |
| `app_name` | `""` | title; picked by the planner when empty |
| `fix_rounds` | `3` | 0–6 repair rounds |
| `review` | `true` | run the AI code review |

The response has the `spec`, the `code`, `requirements`, `readme`, and a `report` with the
score, its explanation, every check, the test run, which features were found and every
build step.

## Project structure

```
ai-app-builder/
├── src/app_builder/
│   ├── agent.py          # plan, write, test, repair, review
│   ├── sandbox.py        # runs the app headless in a separate process
│   ├── code.py           # extraction, auto-fixes, AST inspection
│   ├── checks.py         # checks, score and report
│   ├── prompts.py        # one prompt per role
│   ├── models.py         # request, plan, test run and result models
│   ├── api.py            # FastAPI app
│   ├── cli.py            # command line
│   ├── config.py         # provider settings
│   └── llm/              # provider clients, fallback chain, JSON parsing
├── app/streamlit_app.py  # web UI with preview
├── tests/                # pytest suite, no API key needed
├── Dockerfile, docker-compose.yml
└── .github/workflows/ci.yml
```

## Tests

```bash
pytest -q
ruff check src tests app
```

There are 56 tests. Most use a fake model that misbehaves on purpose: chatty replies
around the code, a crash on the first click, removed APIs, `import os`, syntax errors,
`pass  # TODO` stubs, a missing feature, a fix that makes things worse, and a review that
isn't valid JSON. Some run real apps headless, including two apps that `qwen2.5:1.5b`
actually wrote during development, to make sure the bugs it made are caught. CI runs
them on Python 3.11 to 3.13.

## Limitations

- The smoke test clicks every button once with sample inputs. It finds crashes, not wrong
  answers: a converter that converts incorrectly will still pass, which is why the code
  review is part of the score.
- The safety checks are a filter for generated code, not a security sandbox. Read the
  code before you deploy it anywhere.
- With a small local model on a CPU, a build takes about 4 to 6 minutes and the apps are
  simple. A free Groq key makes it much faster and the apps noticeably better.

## What's next

- Multi-page apps and a choice of templates (dashboard, form, game)
- Editing an existing app: "add a dark mode", "add a CSV export"
- Part of the upcoming **AI Integration Platform**, together with the Blog Writing Agent,
  LinkedIn Post Generator and AI Email Generator

## Author

**Gagandeep Kaur**, AI/ML Engineer · [GitHub](https://github.com/Gagandeep254) ·
[LinkedIn](https://www.linkedin.com/in/gagandeep-kaur-a2784a354)

## License

[MIT](LICENSE)
