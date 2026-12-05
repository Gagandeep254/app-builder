"""Request, plan, test-run and result models shared by the builder, API, CLI and UI."""

from __future__ import annotations

import io
import zipfile
from typing import Literal

from pydantic import BaseModel, Field, computed_field, field_validator

Status = Literal["Passed", "Failed", "Warning"]


class BuildRequest(BaseModel):
    idea: str = Field(min_length=5, max_length=600,
                      description="What the app should do, in a sentence or two")
    features: list[str] = Field(default_factory=list, max_length=8,
                                description="Features the app must have")
    app_name: str = Field(default="", max_length=60, description="Optional app title")
    fix_rounds: int = Field(default=3, ge=0, le=6,
                            description="How many times the builder may repair a failing app")
    review: bool = Field(default=True, description="Run the AI code review")

    @field_validator("idea", "app_name")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @field_validator("features")
    @classmethod
    def _clean(cls, value: list[str]) -> list[str]:
        out = [f.strip().lstrip("-•* ").strip() for f in value]
        return [f for f in dict.fromkeys(out) if f]


class Feature(BaseModel):
    name: str
    how: str = ""


class AppSpec(BaseModel):
    title: str
    summary: str = ""
    features: list[Feature] = Field(default_factory=list)
    state: list[str] = Field(default_factory=list,
                             description="What the app remembers between clicks")


class AppError(BaseModel):
    when: str  # "first load" or 'after clicking "Add"'
    kind: str  # exception type, e.g. KeyError
    message: str
    line: int | None = None


class TestRun(BaseModel):
    """Result of actually running the app headless and clicking every button."""

    __test__ = False  # not a pytest class

    ran: bool = False
    errors: list[AppError] = Field(default_factory=list)
    title: str = ""
    buttons: list[str] = Field(default_factory=list)
    clicked: int = 0
    inputs: int = 0
    outputs: int = 0  # tables, charts, metrics, text written by the app
    seconds: float = 0.0
    note: str = ""


class Check(BaseModel):
    name: str
    passed: bool
    mandatory: bool = True
    detail: str = ""
    points: int = 0
    max_points: int = 0

    @computed_field
    @property
    def status(self) -> Status:
        if self.passed:
            return "Passed"
        return "Failed" if self.mandatory else "Warning"


class Attempt(BaseModel):
    """One step of the build: what was tried and whether it was kept."""

    step: str
    detail: str
    kept: bool = True


class CodeReview(BaseModel):
    score: float | None = None
    criteria: dict[str, int] = Field(default_factory=dict)
    summary: str = ""
    issues: list[str] = Field(default_factory=list)
    error: str = ""


class BuildReport(BaseModel):
    score: int
    passed: bool
    explanation: str
    checks: list[Check]
    test_run: TestRun
    features_covered: list[str] = Field(default_factory=list)
    features_missing: list[str] = Field(default_factory=list)
    review: CodeReview | None = None
    attempts: list[Attempt] = Field(default_factory=list)

    @computed_field
    @property
    def failed_checks(self) -> list[str]:
        return [c.name for c in self.checks if c.status == "Failed"]

    @computed_field
    @property
    def warnings(self) -> list[str]:
        return [c.name for c in self.checks if c.status == "Warning"]


class BuildResult(BaseModel):
    spec: AppSpec
    code: str
    requirements: str
    readme: str
    report: BuildReport
    provider: str = ""
    minutes: float = 0.0

    @computed_field
    @property
    def lines(self) -> int:
        return len(self.code.splitlines())

    @computed_field
    @property
    def folder(self) -> str:
        """A safe folder name for the generated project."""
        name = "".join(c if c.isalnum() else "-" for c in self.spec.title.lower())
        return "-".join(p for p in name.split("-") if p)[:40] or "my-app"

    def files(self) -> dict[str, str]:
        return {"app.py": self.code, "requirements.txt": self.requirements,
                "README.md": self.readme}

    def zip_bytes(self) -> bytes:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, content in self.files().items():
                archive.writestr(f"{self.folder}/{name}", content)
        return buffer.getvalue()
