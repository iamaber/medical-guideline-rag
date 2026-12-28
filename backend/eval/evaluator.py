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
    return round(numerator / denominator, 4) if denominator else None


def _check_citation(
    case: EvalCase,
    sentence_raw: str,
    claim_text: str,
    pmid: str,
    retrieved_set: Optional[set[str]],
    corpus: Dict[str, ArticleRecord],
    judge: CitationJudge,
) -> CitationCheck:
    expected = find_expected_label(case, pmid, sentence_raw, claim_text)
    article = corpus.get(pmid)
    if article is None:
        return CitationCheck(
            sentence=sentence_raw,
            claim_text=claim_text,
            pmid=pmid,
            in_corpus=False,
            in_retrieved_context=False,
            verdict="fabricated_pmid",
            support_score=0.0,
            rationale=f"PMID:{pmid} does not exist in the indexed corpus.",
            expected_supported=expected,
        )

    if retrieved_set is not None and pmid not in retrieved_set:
        return CitationCheck(
            sentence=sentence_raw,
            claim_text=claim_text,
            pmid=pmid,
            in_corpus=True,
            in_retrieved_context=False,
            verdict="unretrieved_pmid",
            support_score=0.0,
            rationale=(
                f"PMID:{pmid} exists in the corpus but was not in the retrieved "
                "context for this case."
            ),
            expected_supported=expected,
        )

    abstract_text = case.abstract_overrides.get(pmid, article.abstract)
    judge_verdict = judge.judge(
        claim_text, pmid, abstract_text, article.title, case=case, raw_sentence=sentence_raw
    )
    verdict: CitationVerdict = (
        "judge_error"
        if judge_verdict.error
        else ("supported" if judge_verdict.supported else "unsupported")
    )
    return CitationCheck(
        sentence=sentence_raw,
        claim_text=claim_text,
        pmid=pmid,
        in_corpus=True,
        in_retrieved_context=True,
        verdict=verdict,
        support_score=judge_verdict.score,
        rationale=judge_verdict.rationale,
        expected_supported=expected,
    )


def evaluate_case(
    case: EvalCase, corpus: Dict[str, ArticleRecord], judge: CitationJudge
) -> CaseEvaluation:
    """Evaluate citation grounding and uncited claim rate for one patient case."""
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
            citation_checks.append(
                _check_citation(
                    case, sentence.raw, sentence.claim_text, pmid, retrieved_set, corpus, judge
                )
            )

    verdict_counts = defaultdict(int)
    for check in citation_checks:
        verdict_counts[check.verdict] += 1

    total_claims = len(parsed.claims)
    uncited_claims = len(uncited_sentences)
    total_citations = len(citation_checks)
    judge_errors = verdict_counts["judge_error"]
    supported = verdict_counts["supported"]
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
        valid_corpus_citations=sum(1 for c in citation_checks if c.in_corpus),
        in_context_citations=sum(
            1 for c in citation_checks if c.in_corpus and c.in_retrieved_context
        ),
        supported_citations=supported,
        unsupported_citations=verdict_counts["unsupported"],
        fabricated_citations=verdict_counts["fabricated_pmid"],
        unretrieved_citations=verdict_counts["unretrieved_pmid"],
        judge_errors=judge_errors,
        citation_support_rate=_safe_rate(supported, total_citations - judge_errors),
        citation_checks=citation_checks,
        uncited_claim_sentences=uncited_sentences,
        manual_label_total=len(labeled),
        manual_label_matches=manual_matches,
        manual_label_agreement=_safe_rate(manual_matches, len(labeled)),
    )


def evaluate_dataset(
    cases: Sequence[EvalCase], corpus: Dict[str, ArticleRecord], judge: CitationJudge
) -> EvaluationSummary:
    """Evaluate all cases and aggregate overall and per-category metrics."""
    results = [evaluate_case(case, corpus, judge) for case in cases]
    total_claims = sum(r.total_claims for r in results)
    uncited_claims = sum(r.uncited_claims for r in results)
    total_citations = sum(r.total_citations for r in results)
    valid_corpus = sum(r.valid_corpus_citations for r in results)
    in_context = sum(r.in_context_citations for r in results)
    supported = sum(r.supported_citations for r in results)
    fabricated = sum(r.fabricated_citations for r in results)
    judge_errors = sum(r.judge_errors for r in results)
    manual_total = sum(r.manual_label_total for r in results)
    manual_matches = sum(r.manual_label_matches for r in results)

    grouped: Dict[str, List[CaseEvaluation]] = defaultdict(list)
    for result in results:
        grouped[result.category].append(result)

    by_category = {}
    for category, items in sorted(grouped.items()):
        cat_claims = sum(i.total_claims for i in items)
        cat_uncited = sum(i.uncited_claims for i in items)
        cat_citations = sum(i.total_citations for i in items)
        cat_supported = sum(i.supported_citations for i in items)
        cat_errors = sum(i.judge_errors for i in items)
        by_category[category] = CategoryMetrics(
            cases=len(items),
            total_claims=cat_claims,
            uncited_claims=cat_uncited,
            uncited_claim_rate=round(cat_uncited / cat_claims, 4) if cat_claims else 0.0,
            who_citations=sum(i.who_citations for i in items),
            total_citations=cat_citations,
            supported_citations=cat_supported,
            judge_errors=cat_errors,
            citation_support_rate=_safe_rate(cat_supported, cat_citations - cat_errors),
        )

    return EvaluationSummary(
        judge_name=judge.name,
        total_cases=len(results),
        total_claims=total_claims,
        cited_claims=sum(r.cited_claims for r in results),
        uncited_claims=uncited_claims,
        uncited_claim_rate=round(uncited_claims / total_claims, 4) if total_claims else 0.0,
        abstention_sentences=sum(r.abstention_sentences for r in results),
        who_citations=sum(r.who_citations for r in results),
        total_citations=total_citations,
        valid_corpus_citations=valid_corpus,
        in_context_citations=in_context,
        supported_citations=supported,
        unsupported_citations=sum(r.unsupported_citations for r in results),
        fabricated_citations=fabricated,
        unretrieved_citations=sum(r.unretrieved_citations for r in results),
        judge_errors=judge_errors,
        citation_support_rate=_safe_rate(supported, total_citations - judge_errors),
        valid_corpus_citation_rate=_safe_rate(valid_corpus, total_citations),
        in_context_citation_rate=_safe_rate(in_context, total_citations),
        fabricated_pmid_rate=_safe_rate(fabricated, total_citations),
        manual_label_total=manual_total,
        manual_label_matches=manual_matches,
        manual_label_agreement=_safe_rate(manual_matches, manual_total),
        by_category=by_category,
        cases=results,
    )


def _fmt_pct(value: Optional[float]) -> str:
    return f"{value * 100:.1f}%" if value is not None else "n/a"


def format_report(summary: EvaluationSummary, verbose: bool = False) -> str:
    """Format an EvaluationSummary as a human-readable CLI report."""
    scored = summary.total_citations - summary.judge_errors
    lines = [
        f"Citation Faithfulness Evaluation (judge={summary.judge_name})",
        "=" * 64,
        f"Cases evaluated:          {summary.total_cases}",
        f"Total clinical claims:    {summary.total_claims} "
        f"(cited: {summary.cited_claims}, uncited: {summary.uncited_claims})",
        f"Uncited claim rate:       {_fmt_pct(summary.uncited_claim_rate)}",
        f"Explicit abstentions:     {summary.abstention_sentences}",
        f"WHO citations (unscored): {summary.who_citations}",
        f"Total PMID citations:     {summary.total_citations} (scored: {scored})",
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
            "Agreement vs gold labels: "
            f"{summary.manual_label_matches}/{summary.manual_label_total} "
            f"({_fmt_pct(summary.manual_label_agreement)})"
        )

    if summary.by_category:
        lines.extend(["", "Breakdown by category:"])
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
        lines.extend(["", "Per-case details:"])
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
