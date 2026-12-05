"""REST API: POST /build turns an app idea into a tested Streamlit app; POST /build/zip
returns the same project as a zip file."""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Response

from app_builder import __version__
from app_builder.agent import AppBuilder
from app_builder.llm import LLM, LLMError, build_llm
from app_builder.models import BuildRequest, BuildResult

app = FastAPI(
    title="AI App Builder",
    version=__version__,
    description="Turns an app idea into a working Streamlit app. Every app is run headless "
                "and every button is clicked before it is returned; errors are sent back to "
                "the model and fixed.",
)


@lru_cache
def get_llm() -> LLM:
    return build_llm()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


def _build(req: BuildRequest, llm: LLM) -> BuildResult:
    try:
        return AppBuilder(llm).build(req)
    except LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/build", response_model=BuildResult)
def build(req: BuildRequest, llm: Annotated[LLM, Depends(get_llm)]) -> BuildResult:
    return _build(req, llm)


@app.post("/build/zip", response_class=Response,
          responses={200: {"content": {"application/zip": {}}}})
def build_zip(req: BuildRequest, llm: Annotated[LLM, Depends(get_llm)]) -> Response:
    result = _build(req, llm)
    return Response(content=result.zip_bytes(), media_type="application/zip",
                    headers={"Content-Disposition":
                             f'attachment; filename="{result.folder}.zip"',
                             "X-Build-Score": str(result.report.score),
                             "X-Build-Ready": str(result.report.passed).lower()})


def main() -> None:
    import uvicorn

    uvicorn.run("app_builder.api:app", host="0.0.0.0", port=8000)
