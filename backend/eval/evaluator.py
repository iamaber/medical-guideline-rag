"""Core evaluation engine and report formatting for citation faithfulness."""

from collections import defaultdict
from typing import Dict, List, Optional, Sequence

from eval.corpus import ArticleRecord
from eval.judges import CitationJudge, find_expected_label
from eval.parser import parse_answer
from eval.schemas import (
    CaseEvaluation,
    CategoryMetrics,
    CitationCheck,
    CitationVerdict,
    EvalCase,
    EvaluationSummary,
)


def _safe_rate(numerator: int, denominator: int) -> Optional[float]:
    if denominator == 0:
        return None
    return round(numerator / denominator, 4)


def evaluate_case(
    case: EvalCase,
    corpus: Dict[str, ArticleRecord],
    judge: CitationJudge,
) -> CaseEvaluation:
    """Evaluate citation grounding and uncited claim rate for a single patient case."""
    parsed = parse_answer(case.answer)
    retrieved_set = set(case.retrieved_pmids) if case.retrieved_pmids is not None else None

    citation_checks: List[CitationCheck] = []
    uncited_sentences: List[str] = []
    cited_claims = 0
    who_citations = 0

    for sentence in parsed.claims:
        who_citations += len(sentence.who_citations)
        if not sentence.pmids and not sentence.who_citations:
            uncited_sentences.append(sentence.raw)
            continue

        cited_claims += 1
        for pmid in sentence.pmids:
            expected_supported = find_expected_label(case, pmid, sentence.raw, sentence.claim_text)
            article = corpus.get(pmid)
            in_corpus = article is not None
            in_retrieved_context = True if retrieved_set is None else (pmid in retrieved_set)

            if not in_corpus:
                citation_checks.append(
                    CitationCheck(
                        sentence=sentence.raw,
                        claim_text=sentence.claim_text,
                        pmid=pmid,
                        in_corpus=False,
                        in_retrieved_context=False,
                        verdict="fabricated_pmid",
                        support_score=0.0,
                        rationale=f"PMID:{pmid} does not exist in the indexed corpus.",
                        expected_supported=expected_supported,
                    )
                )
            elif not in_retrieved_context:
                citation_checks.append(
                    CitationCheck(
                        sentence=sentence.raw,
                        claim_text=sentence.claim_text,
                        pmid=pmid,
                        in_corpus=True,
                        in_retrieved_context=False,
                        verdict="unretrieved_pmid",
                        support_score=0.0,
                        rationale=(
                            f"PMID:{pmid} exists in the corpus but was not in the retrieved "
                            "context for this case."
                        ),
                        expected_supported=expected_supported,
                    )
                )
            else:
                assert article is not None
                abstract_text = case.abstract_overrides.get(pmid, article.abstract)
                judge_verdict = judge.judge(
                    sentence.claim_text,
                    pmid,
                    abstract_text,
                    article.title,
                    case=case,
                    raw_sentence=sentence.raw,
                )
                verdict: CitationVerdict
                if judge_verdict.error:
                    verdict = "judge_error"
                elif judge_verdict.supported:
                    verdict = "supported"
                else:
                    verdict = "unsupported"
                citation_checks.append(
                    CitationCheck(
                        sentence=sentence.raw,
                        claim_text=sentence.claim_text,
                        pmid=pmid,
                        in_corpus=True,
                        in_retrieved_context=True,
                        verdict=verdict,
                        support_score=judge_verdict.score,
                        rationale=judge_verdict.rationale,
                        expected_supported=expected_supported,
                    )
                )

    total_claims = len(parsed.claims)
    uncited_claims = len(uncited_sentences)
    total_citations = len(citation_checks)
    valid_corpus_citations = sum(1 for c in citation_checks if c.in_corpus)
    in_context_citations = sum(1 for c in citation_checks if c.in_corpus and c.in_retrieved_context)
    supported_citations = sum(1 for c in citation_checks if c.verdict == "supported")
    unsupported_citations = sum(1 for c in citation_checks if c.verdict == "unsupported")
    fabricated_citations = sum(1 for c in citation_checks if c.verdict == "fabricated_pmid")
    unretrieved_citations = sum(1 for c in citation_checks if c.verdict == "unretrieved_pmid")
    judge_errors = sum(1 for c in citation_checks if c.verdict == "judge_error")

    scored_citations = total_citations - judge_errors
    labeled = [
        c
        for c in citation_checks
        if c.expected_supported is not None and c.verdict != "judge_error"
    ]
    manual_matches = sum(
        1 for c in labeled if (c.verdict == "supported") == bool(c.expected_supported)
    )

    return CaseEvaluation(
        case_id=case.case_id,
        category=case.category,
        tags=list(case.tags),
        total_claims=total_claims,
        cited_claims=cited_claims,
        uncited_claims=uncited_claims,
        uncited_claim_rate=round(uncited_claims / total_claims, 4) if total_claims else 0.0,
        abstention_sentences=len(parsed.abstentions),
        who_citations=who_citations,
        total_citations=total_citations,
        valid_corpus_citations=valid_corpus_citations,
        in_context_citations=in_context_citations,
        supported_citations=supported_citations,
        unsupported_citations=unsupported_citations,
        fabricated_citations=fabricated_citations,
        unretrieved_citations=unretrieved_citations,
        judge_errors=judge_errors,
        citation_support_rate=_safe_rate(supported_citations, scored_citations),
        citation_checks=citation_checks,
        uncited_claim_sentences=uncited_sentences,
        manual_label_total=len(labeled),
        manual_label_matches=manual_matches,
        manual_label_agreement=_safe_rate(manual_matches, len(labeled)),
    )


def evaluate_dataset(
    cases: Sequence[EvalCase],
    corpus: Dict[str, ArticleRecord],
    judge: CitationJudge,
) -> EvaluationSummary:
    """Evaluate all cases and compute aggregate and per-category metrics."""
    case_results = [evaluate_case(case, corpus, judge) for case in cases]

    total_claims = sum(r.total_claims for r in case_results)
    cited_claims = sum(r.cited_claims for r in case_results)
    uncited_claims = sum(r.uncited_claims for r in case_results)
    abstentions = sum(r.abstention_sentences for r in case_results)
    who_citations = sum(r.who_citations for r in case_results)

    total_citations = sum(r.total_citations for r in case_results)
    valid_corpus = sum(r.valid_corpus_citations for r in case_results)
    in_context = sum(r.in_context_citations for r in case_results)
    supported = sum(r.supported_citations for r in case_results)
    unsupported = sum(r.unsupported_citations for r in case_results)
    fabricated = sum(r.fabricated_citations for r in case_results)
    unretrieved = sum(r.unretrieved_citations for r in case_results)
    judge_errors = sum(r.judge_errors for r in case_results)
    scored_citations = total_citations - judge_errors

    manual_total = sum(r.manual_label_total for r in case_results)
    manual_matches = sum(r.manual_label_matches for r in case_results)

    grouped: Dict[str, List[CaseEvaluation]] = defaultdict(list)
    for result in case_results:
        grouped[result.category].append(result)

    by_category: Dict[str, CategoryMetrics] = {}
    for category, items in sorted(grouped.items()):
        cat_claims = sum(i.total_claims for i in items)
        cat_uncited = sum(i.uncited_claims for i in items)
        cat_who = sum(i.who_citations for i in items)
        cat_citations = sum(i.total_citations for i in items)
        cat_supported = sum(i.supported_citations for i in items)
        cat_errors = sum(i.judge_errors for i in items)
        by_category[category] = CategoryMetrics(
            cases=len(items),
            total_claims=cat_claims,
            uncited_claims=cat_uncited,
            uncited_claim_rate=round(cat_uncited / cat_claims, 4) if cat_claims else 0.0,
            who_citations=cat_who,
            total_citations=cat_citations,
            supported_citations=cat_supported,
            judge_errors=cat_errors,
            citation_support_rate=_safe_rate(cat_supported, cat_citations - cat_errors),
        )

    return EvaluationSummary(
        judge_name=judge.name,
        total_cases=len(case_results),
        total_claims=total_claims,
        cited_claims=cited_claims,
        uncited_claims=uncited_claims,
        uncited_claim_rate=round(uncited_claims / total_claims, 4) if total_claims else 0.0,
        abstention_sentences=abstentions,
        who_citations=who_citations,
        total_citations=total_citations,
        valid_corpus_citations=valid_corpus,
        in_context_citations=in_context,
        supported_citations=supported,
        unsupported_citations=unsupported,
        fabricated_citations=fabricated,
        unretrieved_citations=unretrieved,
        judge_errors=judge_errors,
        citation_support_rate=_safe_rate(supported, scored_citations),
        valid_corpus_citation_rate=_safe_rate(valid_corpus, total_citations),
        in_context_citation_rate=_safe_rate(in_context, total_citations),
        fabricated_pmid_rate=_safe_rate(fabricated, total_citations),
        manual_label_total=manual_total,
        manual_label_matches=manual_matches,
        manual_label_agreement=_safe_rate(manual_matches, manual_total),
        by_category=by_category,
        cases=case_results,
    )


def _fmt_pct(value: Optional[float]) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100:.1f}%"


def format_report(summary: EvaluationSummary, verbose: bool = False) -> str:
    """Format an EvaluationSummary as a human-readable CLI report."""
    scored_citations = summary.total_citations - summary.judge_errors
    lines = [
        f"Citation Faithfulness Evaluation (judge={summary.judge_name})",
        "=" * 64,
        f"Cases evaluated:          {summary.total_cases}",
        f"Total clinical claims:    {summary.total_claims} "
        f"(cited: {summary.cited_claims}, uncited: {summary.uncited_claims})",
        f"Uncited claim rate:       {_fmt_pct(summary.uncited_claim_rate)}",
        f"Explicit abstentions:     {summary.abstention_sentences}",
        f"WHO citations (unscored): {summary.who_citations}",
        f"Total PMID citations:     {summary.total_citations} (scored: {scored_citations})",
        f"  Supported:              {summary.supported_citations} "
        f"({_fmt_pct(summary.citation_support_rate)})",
        f"  Unsupported:            {summary.unsupported_citations}",
        f"  Fabricated PMID:        {summary.fabricated_citations} "
        f"({_fmt_pct(summary.fabricated_pmid_rate)})",
        f"  Unretrieved PMID:       {summary.unretrieved_citations}",
        f"  Judge errors:           {summary.judge_errors}",
        f"Valid corpus PMIDs:       {summary.valid_corpus_citations}/{summary.total_citations} "
        f"({_fmt_pct(summary.valid_corpus_citation_rate)})",
        f"In-context PMIDs:         {summary.in_context_citations}/{summary.total_citations} "
        f"({_fmt_pct(summary.in_context_citation_rate)})",
    ]
    if summary.manual_label_total:
        lines.append(
            f"Agreement vs gold labels: "
            f"{summary.manual_label_matches}/{summary.manual_label_total} "
            f"({_fmt_pct(summary.manual_label_agreement)})"
        )

    if summary.by_category:
        lines.append("")
        lines.append("Breakdown by category:")
        for category, stats in summary.by_category.items():
            cat_scored = stats.total_citations - stats.judge_errors
            lines.append(
                f"  - {category:<14} cases={stats.cases:<3} "
                f"supported={stats.supported_citations}/{cat_scored} "
                f"({_fmt_pct(stats.citation_support_rate)})  "
                f"uncited={stats.uncited_claims}/{stats.total_claims} "
                f"({_fmt_pct(stats.uncited_claim_rate)})"
            )

    if verbose:
        lines.append("")
        lines.append("Per-case details:")
        for case in summary.cases:
            lines.append(
                f"  [{case.case_id}] ({case.category}) "
                f"supported={case.supported_citations}/{case.total_citations - case.judge_errors} "
                f"uncited={case.uncited_claims}/{case.total_claims} "
                f"abstentions={case.abstention_sentences}"
            )
            for check in case.citation_checks:
                if check.verdict != "supported":
                    lines.append(
                        f"      ! [{check.verdict}] PMID:{check.pmid} "
                        f"score={check.support_score:.2f} — {check.rationale}"
                    )
            for uncited in case.uncited_claim_sentences:
                lines.append(f"      ! [uncited] {uncited}")

    return "\n".join(lines)
