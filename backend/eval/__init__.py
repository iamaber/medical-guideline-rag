"""Offline citation-faithfulness evaluation harness for Medical Guideline RAG."""

from eval.corpus import ArticleRecord, load_corpus
from eval.evaluator import evaluate_case, evaluate_dataset, format_report
from eval.judges import CitationJudge, LexicalOverlapJudge, LLMJudge, ManualLabelJudge
from eval.parser import ParsedAnswer, ParsedSentence, extract_pmids, parse_answer
from eval.schemas import (
    CaseEvaluation,
    CitationCheck,
    EvalCase,
    EvaluationSummary,
    ExpectedCitationLabel,
    JudgeVerdict,
    PatientProfile,
)

__all__ = [
    "ArticleRecord",
    "CaseEvaluation",
    "CitationCheck",
    "CitationJudge",
    "EvalCase",
    "EvaluationSummary",
    "ExpectedCitationLabel",
    "JudgeVerdict",
    "LLMJudge",
    "LexicalOverlapJudge",
    "ManualLabelJudge",
    "ParsedAnswer",
    "ParsedSentence",
    "PatientProfile",
    "evaluate_case",
    "evaluate_dataset",
    "extract_pmids",
    "format_report",
    "load_corpus",
    "parse_answer",
]
