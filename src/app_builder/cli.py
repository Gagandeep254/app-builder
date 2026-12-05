"""Command line: app-builder "A habit tracker" -f "add a habit" -f "weekly chart" -o my-app
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from app_builder.agent import AppBuilder
from app_builder.llm import LLMError, build_llm
from app_builder.models import BuildRequest, BuildResult


def print_report(result: BuildResult) -> None:
    report = result.report
    print(f"\n{result.spec.title}: {result.lines} lines, score {report.score}/100, "
          f"{'ready to use' if report.passed else 'NOT ready'} "
          f"({result.minutes} min, {result.provider})", file=sys.stderr)
    print(f"  {report.explanation}", file=sys.stderr)
    for check in report.checks:
        print(f"  [{check.status:7}] {check.name}: {check.detail}", file=sys.stderr)
    for attempt in report.attempts:
        mark = "+" if attempt.kept else "x"
        print(f"  {mark} {attempt.step}: {attempt.detail}", file=sys.stderr)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="app-builder", description=__doc__)
    parser.add_argument("idea", help="what the app should do")
    parser.add_argument("-f", "--feature", action="append", default=[],
                        help="a feature the app must have (repeat for more)")
    parser.add_argument("--name", default="", help="app title")
    parser.add_argument("-o", "--out", type=Path, help="folder to write the project to")
    parser.add_argument("--fix-rounds", type=int, default=3, choices=range(0, 7))
    parser.add_argument("--no-review", action="store_true")
    parser.add_argument("--json", action="store_true", help="print the full result as JSON")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING)

    req = BuildRequest(idea=args.idea, features=args.feature, app_name=args.name,
                       fix_rounds=args.fix_rounds, review=not args.no_review)
    try:
        builder = AppBuilder(build_llm(), progress=lambda m: print(f"· {m}", file=sys.stderr))
        result = builder.build(req)
    except LLMError as exc:
        sys.exit(f"error: {exc}")
    if args.json:
        print(result.model_dump_json(indent=2))
    elif args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        for name, content in result.files().items():
            (args.out / name).write_text(content, encoding="utf-8")
        print(f"Wrote {', '.join(result.files())} to {args.out}")
        print(f"Run it: cd {args.out} && streamlit run app.py")
    else:
        print(result.code)
    print_report(result)


if __name__ == "__main__":
    main()
