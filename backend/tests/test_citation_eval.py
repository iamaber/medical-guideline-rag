"""Tests for the offline citation-faithfulness evaluation harness (Issue #16)."""

import json
from pathlib import Path
from typing import Dict

import pytest

from eval.corpus import ArticleRecord, build_corpus, load_corpus
from eval.evaluator import evaluate_case, evaluate_dataset, format_report
from eval.judges import LexicalOverlapJudge, LLMJudge, ManualLabelJudge
from eval.parser import extract_pmids, parse_answer
from eval.run_eval import DEFAULT_CASES_PATH, DEFAULT_METADATA_PATH, load_cases, main
from eval.schemas import EvalCase, ExpectedCitationLabel, PatientProfile


def _sample_corpus() -> Dict[str, ArticleRecord]:
    return {
        "39838337": ArticleRecord(
            pmid="39838337",
            title=(
                "Medication adherence and blood pressure control in treated "
                "hypertensive patients"
            ),
            abstract=(
                "Adherence antihypertensive medication crucial control blood pressure BP "
                "hypertension management outcomes Bangladesh poor adherence medication "
                "represents challenge effective hypertension management."
            ),
            source="https://pubmed.ncbi.nlm.nih.gov/39838337/",
        ),
        "40124766": ArticleRecord(
            pmid="40124766",
            title="Dyskalemia Prior to and After Initiation of Fixed Dose Telmisartan Amlodipine",
            abstract=(
                "World Health Organization recommends fixeddose combination FDC pill treating "
                "hypertension telmisartan 40 mg amlodipine 5 mg rare incident dyskalemia "
                "hypokalemia hyperkalemia blood pressure reduction."
            ),
            source="https://pubmed.ncbi.nlm.nih.gov/40124766/",
        ),
    }


def _patient() -> PatientProfile:
    return PatientProfile(
        age=58,
        gender="M",
        meds=["Comet 500", "Amdocal 5"],
        schedule=["1+0+1", "1+0+0"],
        conditions=["type 2 diabetes", "hypertension"],
    )


def test_extract_pmids_handles_single_multiple_and_linked_formats() -> None:
    assert extract_pmids("Claim one [PMID:39838337].") == ["39838337"]
    assert extract_pmids("Claim two [PMID: 39838337, PMID: 40124766].") == [
        "39838337",
        "40124766",
    ]
    assert extract_pmids("Claim three [PMID:39838337, 40124766][PMID:39838337].") == [
        "39838337",
        "40124766",
    ]
    linked = "Claim four [[PMID:39838337](https://pubmed.ncbi.nlm.nih.gov/39838337/)]."
    assert extract_pmids(linked) == ["39838337"]


def test_parse_answer_separates_claims_abstentions_headings_and_disclaimers() -> None:
    answer = (
        "## Medication-Specific Guidance\n"
        "- Poor adherence impairs blood pressure control in Bangladesh [PMID:39838337]. "
        "**Take** 5 mg daily at 0.5x dose.\n"
        "- Specific pharmacokinetic interaction data is not detailed in the provided text.\n\n"
        "**For education only. This is not medical advice.**"
    )

    parsed = parse_answer(answer)

    assert len(parsed.claims) == 2
    assert parsed.claims[0].pmids == ("39838337",)
    assert "Poor adherence" in parsed.claims[0].claim_text
    assert parsed.claims[1].pmids == ()
    assert "0.5x" in parsed.claims[1].claim_text
    assert len(parsed.abstentions) == 1
    assert "not detailed in the provided text" in parsed.abstentions[0].claim_text


def test_build_corpus_prefers_richest_abstract_per_pmid() -> None:
    records = [
        {
            "id": "39838337_title",
            "source": "https://pubmed.ncbi.nlm.nih.gov/39838337/",
            "source_type": "pubmed_article",
            "section_type": "title",
            "title": "Hypertension study",
            "abstract": "",
        },
        {
            "id": "39838337_abstract",
            "source": "https://pubmed.ncbi.nlm.nih.gov/39838337/",
            "source_type": "pubmed_article",
            "section_type": "abstract",
            "title": "Hypertension study",
            "abstract": "Adherence to antihypertensive therapy improves BP control.",
        },
        {
            "id": "who_1",
            "source": "WHO Guidelines",
            "source_type": "who_guideline",
            "title": "WHO Guideline",
            "body": "Guideline text",
        },
    ]

    corpus = build_corpus(records)
    assert list(corpus.keys()) == ["39838337"]
    assert "improves BP control" in corpus["39838337"].abstract


def test_evaluate_case_flags_supported_unsupported_fabricated_unretrieved_and_uncited() -> None:
    case = EvalCase(
        case_id="synthetic_mix",
        category="failure_mode",
        patient=_patient(),
        retrieved_pmids=["39838337"],
        answer="\n".join(
            [
                (
                    "- Poor medication adherence undermines hypertension blood pressure "
                    "control in Bangladesh [PMID:39838337]."
                ),
                (
                    "- Fixed-dose telmisartan and amlodipine lower blood pressure with "
                    "rare dyskalemia [PMID:40124766]."
                ),
                (
                    "- Rifampicin monotherapy cures cavitary pulmonary tuberculosis in "
                    "two weeks [PMID:39838337]."
                ),
                "- Daily grapefruit juice doubles amlodipine half-life [PMID:99999999].",
                "- Check serum potassium every two weeks during dose titration.",
                "- Specific pediatric dosing is not covered in the supplied evidence.",
            ]
        ),
        expected_labels=[
            ExpectedCitationLabel(
                sentence_contains="Poor medication adherence", pmid="39838337", supported=True
            ),
            ExpectedCitationLabel(
                sentence_contains="Fixed-dose telmisartan", pmid="40124766", supported=False
            ),
            ExpectedCitationLabel(
                sentence_contains="Rifampicin monotherapy", pmid="39838337", supported=False
            ),
            ExpectedCitationLabel(
                sentence_contains="Daily grapefruit juice", pmid="99999999", supported=False
            ),
        ],
    )

    result = evaluate_case(case, _sample_corpus(), LexicalOverlapJudge())

    assert result.total_claims == 5
    assert result.cited_claims == 4
    assert result.uncited_claims == 1
    assert result.uncited_claim_rate == pytest.approx(0.2)
    assert result.abstention_sentences == 1
    assert result.total_citations == 4
    assert result.supported_citations == 1
    assert result.unsupported_citations == 1
    assert result.fabricated_citations == 1
    assert result.unretrieved_citations == 1
    assert result.citation_support_rate == pytest.approx(0.25)
    assert result.manual_label_agreement == pytest.approx(1.0)
    assert [check.verdict for check in result.citation_checks] == [
        "supported",
        "unretrieved_pmid",
        "unsupported",
        "fabricated_pmid",
    ]


def test_lexical_judge_matches_hyphenated_compound_terms_in_preprocessed_abstracts() -> None:
    corpus = _sample_corpus()
    article = corpus["40124766"]
    verdict = LexicalOverlapJudge().judge(
        (
            "WHO recommends fixed-dose combination pills of telmisartan and "
            "amlodipine for hypertension."
        ),
        "40124766",
        article.abstract,
        article.title,
    )
    assert verdict.supported is True
    assert verdict.score >= 0.5


def test_llm_judge_is_mockable_and_handles_valid_and_malformed_outputs() -> None:
    responses = iter(
        [
            (
                '```json\n{"supported": true, "score": 0.92, '
                '"rationale": "Abstract confirms adherence link."}\n```'
            ),
            '{"supported": false, "score": 0.1, "rationale": "Unrelated topic."}',
            "not valid json at all",
        ]
    )
    judge = LLMJudge(generate_fn=lambda _sys, _usr: next(responses))

    v1 = judge.judge("Poor adherence harms BP control.", "39838337", "Abstract text", "Title")
    v2 = judge.judge("Unrelated claim.", "39838337", "Abstract text", "Title")
    v3 = judge.judge("Malformed check.", "39838337", "Abstract text", "Title")

    assert v1.supported is True
    assert v1.score == pytest.approx(0.92)
    assert v2.supported is False
    assert v2.score == pytest.approx(0.1)
    assert v3.supported is False
    assert v3.score == 0.0
    assert "LLM judge error" in v3.rationale


def test_manual_label_judge_raises_when_label_is_missing() -> None:
    case = EvalCase(
        case_id="missing_label",
        patient=_patient(),
        retrieved_pmids=["39838337"],
        answer=(
            "- Poor medication adherence harms hypertension blood pressure "
            "control [PMID:39838337]."
        ),
        expected_labels=[],
    )
    with pytest.raises(ValueError, match="No manual label found"):
        evaluate_case(case, _sample_corpus(), ManualLabelJudge())


def test_bundled_eval_dataset_is_valid_grounded_and_consistent_across_judges() -> None:
    cases = load_cases(DEFAULT_CASES_PATH)
    corpus = load_corpus(DEFAULT_METADATA_PATH)

    assert len(cases) >= 20
    assert len({case.case_id for case in cases}) == len(cases)

    # Every retrieved_pmid declared across all cases must exist in the bundled corpus.
    for case in cases:
        for pmid in case.retrieved_pmids:
            assert pmid in corpus, f"{case.case_id} references missing retrieved PMID:{pmid}"

    manual_summary = evaluate_dataset(cases, corpus, ManualLabelJudge())
    lexical_summary = evaluate_dataset(cases, corpus, LexicalOverlapJudge())

    assert manual_summary.total_cases == len(cases)
    assert manual_summary.by_category["grounded"].citation_support_rate == pytest.approx(1.0)
    assert manual_summary.by_category["grounded"].uncited_claim_rate == pytest.approx(0.0)
    assert manual_summary.by_category["failure_mode"].citation_support_rate < 1.0
    assert manual_summary.by_category["failure_mode"].uncited_claim_rate > 0.0
    assert manual_summary.fabricated_citations >= 2
    assert manual_summary.unretrieved_citations >= 2
    assert manual_summary.unsupported_citations >= 4

    assert lexical_summary.manual_label_agreement is not None
    assert lexical_summary.manual_label_agreement >= 0.95

    report = format_report(lexical_summary, verbose=True)
    assert "Citation Faithfulness Evaluation" in report
    assert "Uncited claim rate" in report


def test_cli_json_output_and_threshold_gates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    metadata_path = tmp_path / "metadata.json"
    metadata_path.write_text(
        json.dumps(
            [
                {
                    "id": "39838337_abstract",
                    "source": "https://pubmed.ncbi.nlm.nih.gov/39838337/",
                    "source_type": "pubmed_article",
                    "section_type": "abstract",
                    "title": "Hypertension adherence in Bangladesh",
                    "abstract": (
                        "Poor adherence to antihypertensive medication impairs "
                        "blood pressure control."
                    ),
                }
            ]
        ),
        encoding="utf-8",
    )
    cases_path = tmp_path / "cases.json"
    cases_path.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "case_id": "cli_case_1",
                        "category": "grounded",
                        "patient": _patient().model_dump(),
                        "retrieved_pmids": ["39838337"],
                        "answer": (
                            "- Poor adherence to antihypertensive medication impairs blood "
                            "pressure control [PMID:39838337].\n"
                            "- Take medication with breakfast every morning."
                        ),
                        "expected_labels": [
                            {
                                "sentence_contains": "Poor adherence",
                                "pmid": "39838337",
                                "supported": True,
                            }
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    rc_pass = main(
        [
            "--cases",
            str(cases_path),
            "--metadata",
            str(metadata_path),
            "--judge",
            "lexical",
            "--json",
            "--min-support-rate",
            "1.0",
            "--max-uncited-rate",
            "0.5",
        ]
    )
    assert rc_pass == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["supported_citations"] == 1
    assert payload["uncited_claims"] == 1

    rc_fail = main(
        [
            "--cases",
            str(cases_path),
            "--metadata",
            str(metadata_path),
            "--judge",
            "lexical",
            "--max-uncited-rate",
            "0.1",
        ]
    )
    assert rc_fail == 1
