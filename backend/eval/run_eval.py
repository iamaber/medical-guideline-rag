"""CLI runner for the citation-faithfulness evaluation harness.

Usage (from backend/):
    uv run python -m eval.run_eval
    uv run python -m eval.run_eval --judge manual --verbose
    uv run python -m eval.run_eval --judge lexical --json
"""

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from pydantic import ValidationError

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from eval.corpus import load_corpus  # noqa: E402
from eval.evaluator import evaluate_dataset, format_report  # noqa: E402
from eval.judges import (  # noqa: E402
    CitationJudge,
    LexicalOverlapJudge,
    LLMJudge,
    ManualLabelJudge,
)
from eval.schemas import EvalCase  # noqa: E402

DEFAULT_CASES_PATH = Path(__file__).resolve().parent / "cases.json"
DEFAULT_METADATA_PATH = BACKEND_DIR / "data" / "documents_metadata.json"


def load_cases(cases_path: Path) -> List[EvalCase]:
    """Load and validate evaluation cases from a JSON file."""
    with open(cases_path, "r", encoding="utf-8") as fh:
        payload = json.load(fh)
    raw_cases = payload["cases"] if isinstance(payload, dict) and "cases" in payload else payload
    if not isinstance(raw_cases, list):
        raise ValueError("Evaluation cases file must contain a list or {'cases': [...]}")
    return [EvalCase.model_validate(item) for item in raw_cases]


def build_judge(name: str, min_overlap: float) -> CitationJudge:
    """Construct the requested citation judge."""
    if name == "lexical":
        return LexicalOverlapJudge(min_overlap=min_overlap)
    if name == "manual":
        return ManualLabelJudge()
    if name == "llm":
        judge = LLMJudge()
        judge.preflight()
        return judge
    raise ValueError(f"Unsupported judge: {name}")


def _unit_interval(value: str) -> float:
    parsed = float(value)
    if not 0.0 <= parsed <= 1.0:
        raise argparse.ArgumentTypeError("value must be between 0.0 and 1.0")
    return parsed


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Evaluate PMID citation faithfulness and uncited claim rate."
    )
    parser.add_argument(
        "--cases",
        type=Path,
        default=DEFAULT_CASES_PATH,
        help="Path to the JSON evaluation cases file.",
    )
    parser.add_argument(
        "--metadata",
        type=Path,
        default=DEFAULT_METADATA_PATH,
        help="Path to documents_metadata.json containing indexed PubMed abstracts.",
    )
    parser.add_argument(
        "--judge",
        choices=("lexical", "manual", "llm"),
        default="lexical",
        help="Citation support judge to run (default: lexical).",
    )
    parser.add_argument(
        "--min-overlap",
        type=_unit_interval,
        default=0.35,
        help="Minimum content-token overlap ratio for the lexical judge (default: 0.35).",
    )
    parser.add_argument(
        "--category",
        choices=("grounded", "failure_mode"),
        default=None,
        help="Optional subset filter by case category.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit the full EvaluationSummary as JSON.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Include per-case breakdowns and flagged citations/uncited claims.",
    )
    parser.add_argument(
        "--min-support-rate",
        type=_unit_interval,
        default=None,
        help="Optional minimum citation support rate threshold (0.0-1.0); exits 1 if breached.",
    )
    parser.add_argument(
        "--max-uncited-rate",
        type=_unit_interval,
        default=None,
        help="Optional maximum uncited claim rate threshold (0.0-1.0); exits 1 if breached.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    try:
        cases = load_cases(args.cases)
        if args.category is not None:
            cases = [case for case in cases if case.category == args.category]
        if not cases:
            raise ValueError("No evaluation cases matched the given inputs/filters.")
        corpus = load_corpus(args.metadata)
        judge = build_judge(args.judge, args.min_overlap)
        summary = evaluate_dataset(cases, corpus, judge)
    except (
        FileNotFoundError,
        OSError,
        json.JSONDecodeError,
        ValidationError,
        ValueError,
        RuntimeError,
    ) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(summary.model_dump_json(indent=2))
    else:
        print(format_report(summary, verbose=args.verbose))

    if summary.judge_errors > 0:
        print(
            f"Error: {summary.judge_errors} citation(s) failed due to judge errors.",
            file=sys.stderr,
        )
        return 2

    failed = False
    if args.min_support_rate is not None and (
        summary.citation_support_rate is None
        or summary.citation_support_rate < args.min_support_rate
    ):
        failed = True
    if args.max_uncited_rate is not None and summary.uncited_claim_rate > args.max_uncited_rate:
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
