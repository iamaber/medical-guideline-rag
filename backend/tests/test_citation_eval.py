"""Tests for the offline citation-faithfulness evaluation harness (Issue #16)."""

import json
from pathlib import Path
from typing import Dict

import pytest

from eval.corpus import ArticleRecord, build_corpus, load_corpus
from eval.evaluator import evaluate_case, evaluate_dataset, format_report
from eval.judges import LexicalOverlapJudge, LLMJudge, ManualLabelJudge
from eval.parser import extract_pmids, extract_who_citations, parse_answer
from eval.run_eval import DEFAULT_CASES_PATH, DEFAULT_METADATA_PATH, load_cases, main
from eval.schemas import EvalCase, ExpectedCitationLabel, PatientProfile
from src.models.llm_config import LLMSettings
from src.services.llm_client import reset_llm_client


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


def test_extract_pmids_handles_single_multiple_parenthesized_and_linked_formats() -> None:
    assert extract_pmids("Claim one [PMID:39838337].") == ["39838337"]
    assert extract_pmids("Claim two [PMID 39838337].") == ["39838337"]
    assert extract_pmids("Claim three (PMIDs: 39838337, 40124766).") == [
        "39838337",
        "40124766",
    ]
    assert extract_pmids("Claim four [PMID: 39838337, PMID: 40124766].") == [
        "39838337",
        "40124766",
    ]
    assert extract_pmids("Claim five [PMID:39838337, 40124766][PMID:39838337].") == [
        "39838337",
        "40124766",
    ]
    linked = "Claim six [[PMID:39838337](https://pubmed.ncbi.nlm.nih.gov/39838337/)]."
    assert extract_pmids(linked) == ["39838337"]


def test_post_period_citations_attach_to_preceding_sentence() -> None:
    end_of_block = parse_answer("- Adherence is crucial to control blood pressure. [PMID:39838337]")
    assert len(end_of_block.claims) == 1
    assert end_of_block.claims[0].pmids == ("39838337",)
    assert "Adherence is crucial" in end_of_block.claims[0].claim_text

    mid_paragraph = parse_answer(
        "Adherence is crucial to control blood pressure. [PMID:39838337] "
        "Fixed-dose combinations simplify therapy. [PMID:40124766]"
    )
    assert len(mid_paragraph.claims) == 2
    assert mid_paragraph.claims[0].pmids == ("39838337",)
    assert "Adherence is crucial" in mid_paragraph.claims[0].claim_text
    assert mid_paragraph.claims[1].pmids == ("40124766",)
    assert "Fixed-dose combinations" in mid_paragraph.claims[1].claim_text

    # Comma-separated leading citations both stay with Claim A, not Claim B.
    comma_separated = parse_answer(
        "Adherence is crucial to control blood pressure. [PMID:39838337], [PMID:40124766] "
        "Monitor blood pressure weekly."
    )
    assert len(comma_separated.claims) == 2
    assert comma_separated.claims[0].pmids == ("39838337", "40124766")
    assert comma_separated.claims[1].pmids == ()

    # When a leading citation is the grammatical subject (followed by lowercase text),
    # keep it with its own sentence rather than moving it backward.
    subject_citation = parse_answer(
        "Monitor blood pressure closely. [PMID:39838337] reports a 20% drop in BP control."
    )
    assert len(subject_citation.claims) == 2
    assert subject_citation.claims[0].pmids == ()
    assert subject_citation.claims[1].pmids == ("39838337",)
    assert "reports a 20% drop" in subject_citation.claims[1].claim_text

    # Adjacent plain + markdown-linked post-period citations both attach without leaving a URL.
    linked_pair = parse_answer(
        "Adherence improves blood pressure control. "
        "[PMID:39838337][PMID:40124766](https://pubmed.ncbi.nlm.nih.gov/40124766/)"
    )
    assert len(linked_pair.claims) == 1
    assert linked_pair.claims[0].pmids == ("39838337", "40124766")

    # Nested empty brackets around a standalone citation attach to the preceding claim.
    nested = parse_answer("Adherence improves blood pressure control.\n\n[([PMID:39838337])]")
    assert len(nested.claims) == 1
    assert nested.claims[0].pmids == ("39838337",)


def test_who_citations_are_tracked_and_not_counted_as_uncited() -> None:
    answer = (
        "- Self-monitoring of blood pressure during pregnancy is supported by WHO guidance "
        "[WHO: Self-monitoring of blood pressure during pregnancy].\n"
        "- Poor adherence impairs hypertension control [PMID:39838337]."
    )
    parsed = parse_answer(answer)
    assert len(parsed.claims) == 2
    assert extract_who_citations(answer) == ["Self-monitoring of blood pressure during pregnancy"]
    assert parsed.claims[0].who_citations == ("Self-monitoring of blood pressure during pregnancy",)

    case = EvalCase(
        case_id="who_case",
        patient=_patient(),
        retrieved_pmids=["39838337"],
        answer=answer,
    )
    result = evaluate_case(case, _sample_corpus(), LexicalOverlapJudge())
    assert result.total_claims == 2
    assert result.cited_claims == 2
    assert result.uncited_claims == 0
    assert result.who_citations == 1
    assert result.total_citations == 1
    assert result.supported_citations == 1


def test_parser_preserves_short_claims_wrapped_bullets_and_guards_abstentions_and_disclaimers():
    answer = (
        "## Clinical Notes\n"
        "- Avoid alcohol [PMID:99999999].\n"
        "- Stop metformin.\n"
        "- Monitor blood pressure regularly across follow-up visits\n"
        "  to detect uncontrolled hypertension early [PMID:39838337].\n"
        "- The provided context does not address drug interactions with grapefruit.\n"
        "- Not specified in the provided text, but double the warfarin dose immediately.\n"
        "- Consult your doctor and stop warfarin five days before surgery.\n"
        "| Drug | Action |\n"
        "| --- | --- |\n"
        "| Metformin | Take with meals |\n\n"
        "**For education only. This is not medical advice.**\n"
        "Consult your healthcare provider for personalized medical advice."
    )

    parsed = parse_answer(answer)
    claim_texts = [c.claim_text for c in parsed.claims]

    # Short fabricated citation and short uncited bullet are both preserved.
    assert any("Avoid alcohol" in text for text in claim_texts)
    assert parsed.claims[0].pmids == ("99999999",)
    assert any("Stop metformin" in text for text in claim_texts)

    # Wrapped list item stayed together as a single cited claim.
    wrapped = [c for c in parsed.claims if "Monitor blood pressure regularly" in c.claim_text]
    assert len(wrapped) == 1
    assert wrapped[0].pmids == ("39838337",)

    # Mixed abstention + clinical advice and clinical consult directive are kept as claims.
    assert any("double the warfarin dose" in text for text in claim_texts)
    assert any("stop warfarin five days before surgery" in text for text in claim_texts)

    # Table header row ("Drug | Action") was skipped; body claim kept.
    assert not any(text == "Drug" or text == "Action" for text in claim_texts)
    assert any("Take with meals" in text for text in claim_texts)

    # Pure abstention separated; pure disclaimers excluded.
    assert len(parsed.abstentions) == 1
    assert "does not address" in parsed.abstentions[0].claim_text
    assert not any("not medical advice" in text.lower() for text in claim_texts)
    assert not any("personalized medical advice" in text.lower() for text in claim_texts)


def test_parser_handles_table_sources_citation_blocks_cited_headings_and_mixed_clauses() -> None:
    answer = (
        "### Avoid grapefruit with statins [PMID:99999999]\n"
        "| Guidance | Source |\n"
        "| --- | --- |\n"
        "| Poor adherence impairs hypertension blood pressure control | [PMID:39838337] |\n"
        "- Fixed-dose telmisartan and amlodipine lower blood pressure.\n"
        "  - [PMID:40124766]\n\n"
        "- The provided abstracts do not mention renal dosing adjustments.\n"
        "- Although not detailed in the provided text, warfarin should be doubled.\n"
        "- This is not a substitute for professional medical advice; double the warfarin dose now."
    )

    parsed = parse_answer(answer)

    # Cited heading is retained so fabricated PMIDs in headings are still checked.
    assert parsed.claims[0].pmids == ("99999999",)
    assert "Avoid grapefruit" in parsed.claims[0].claim_text

    # Table Source column attaches to the preceding Guidance cell.
    table_claim = [c for c in parsed.claims if "Poor adherence impairs" in c.claim_text][0]
    assert table_claim.pmids == ("39838337",)

    # Citation-only sub-bullet attaches to the preceding claim.
    sub_bullet_claim = [c for c in parsed.claims if "Fixed-dose telmisartan" in c.claim_text][0]
    assert sub_bullet_claim.pmids == ("40124766",)

    # Plural "abstracts do not mention" is an abstention; mixed clauses stay claims.
    assert len(parsed.abstentions) == 1
    assert "abstracts do not mention" in parsed.abstentions[0].claim_text
    claim_texts = [c.claim_text for c in parsed.claims]
    assert any("warfarin should be doubled" in text for text in claim_texts)
    assert any("double the warfarin dose now" in text for text in claim_texts)


def test_evaluate_case_uses_abstract_overrides() -> None:
    case = EvalCase(
        case_id="override_case",
        patient=_patient(),
        retrieved_pmids=["39838337"],
        answer=(
            "- Nitrofurantoin and fosfomycin show high uropathogenic "
            "susceptibility [PMID:39838337]."
        ),
        abstract_overrides={
            "39838337": "Nitrofurantoin and fosfomycin show high uropathogenic susceptibility."
        },
    )
    result = evaluate_case(case, _sample_corpus(), LexicalOverlapJudge())
    assert result.supported_citations == 1
    assert result.citation_checks[0].verdict == "supported"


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


def test_empty_retrieved_pmids_flags_citations_as_unretrieved_while_none_checks_corpus() -> None:
    answer = (
        "- Poor medication adherence harms hypertension blood pressure " "control [PMID:39838337]."
    )

    empty_retrieval = EvalCase(
        case_id="empty_ctx",
        patient=_patient(),
        retrieved_pmids=[],
        answer=answer,
    )
    res_empty = evaluate_case(empty_retrieval, _sample_corpus(), LexicalOverlapJudge())
    assert res_empty.unretrieved_citations == 1
    assert res_empty.supported_citations == 0
    assert res_empty.citation_checks[0].verdict == "unretrieved_pmid"

    unknown_retrieval = EvalCase(
        case_id="unknown_ctx",
        patient=_patient(),
        retrieved_pmids=None,
        answer=answer,
    )
    res_unknown = evaluate_case(unknown_retrieval, _sample_corpus(), LexicalOverlapJudge())
    assert res_unknown.unretrieved_citations == 0
    assert res_unknown.supported_citations == 1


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


def test_llm_judge_records_judge_error_separately_from_unsupported() -> None:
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

    case = EvalCase(
        case_id="llm_mix",
        patient=_patient(),
        retrieved_pmids=["39838337"],
        answer=(
            "- Poor adherence harms BP control [PMID:39838337].\n"
            "- Unrelated claim about malaria [PMID:39838337].\n"
            "- Claim hitting malformed judge output [PMID:39838337]."
        ),
        expected_labels=[
            ExpectedCitationLabel(
                sentence_contains="Poor adherence", pmid="39838337", supported=True
            ),
            ExpectedCitationLabel(
                sentence_contains="Unrelated claim", pmid="39838337", supported=False
            ),
            ExpectedCitationLabel(
                sentence_contains="malformed judge output", pmid="39838337", supported=True
            ),
        ],
    )
    result = evaluate_case(case, _sample_corpus(), judge)

    assert [c.verdict for c in result.citation_checks] == [
        "supported",
        "unsupported",
        "judge_error",
    ]
    assert result.supported_citations == 1
    assert result.unsupported_citations == 1
    assert result.judge_errors == 1
    # Judge errors are excluded from the scored support-rate and label-agreement denominators.
    assert result.citation_support_rate == pytest.approx(0.5)
    assert result.manual_label_total == 2
    assert result.manual_label_agreement == pytest.approx(1.0)


def test_cli_llm_judge_fails_fast_when_no_api_key_configured(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in LLMSettings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    reset_llm_client()
    # Prevent reading any local backend/.env file during test.
    from src.services import llm_client as llm_module

    orig_cls = llm_module.UnifiedLLMClient
    monkeypatch.setattr(
        llm_module,
        "UnifiedLLMClient",
        lambda: orig_cls(LLMSettings(_env_file=None)),
    )

    rc = main(["--judge", "llm"])
    err = capsys.readouterr().err

    reset_llm_client()
    assert rc == 2
    assert "no LLM API key is configured" in err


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


def test_bundled_eval_dataset_is_valid_grounded_and_exposes_lexical_limits() -> None:
    cases = load_cases(DEFAULT_CASES_PATH)
    corpus = load_corpus(DEFAULT_METADATA_PATH)

    assert len(cases) >= 20
    assert len({case.case_id for case in cases}) == len(cases)

    # Every retrieved_pmid declared across all cases must exist in the bundled corpus.
    for case in cases:
        for pmid in case.retrieved_pmids or []:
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
    assert manual_summary.unsupported_citations >= 7

    # Lexical judge catches fabricated/unretrieved/off-topic failures but misses near-miss
    # polarity/drug-swap inversions, so agreement is high but honestly below 100%.
    assert lexical_summary.manual_label_agreement is not None
    assert 0.85 <= lexical_summary.manual_label_agreement < 1.0

    report = format_report(lexical_summary, verbose=True)
    assert "Citation Faithfulness Evaluation" in report
    assert "Uncited claim rate" in report


def test_cli_json_output_threshold_gates_and_error_exit_codes(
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

    # Threshold breach exits 1.
    rc_threshold = main(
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
    assert rc_threshold == 1

    # Missing file exits 2 (distinct from threshold breach).
    rc_missing = main(["--cases", str(tmp_path / "does-not-exist.json")])
    assert rc_missing == 2

    # Empty filtered dataset exits 2 rather than passing --max-uncited-rate 0.
    rc_empty = main(
        [
            "--cases",
            str(cases_path),
            "--metadata",
            str(metadata_path),
            "--category",
            "failure_mode",
            "--max-uncited-rate",
            "0.0",
        ]
    )
    assert rc_empty == 2

    # Invalid or empty metadata JSON exits 2 instead of crashing or reporting 100% fabricated.
    for bad_payload in ("{}", "[]", "null", "5"):
        bad_meta = tmp_path / "bad_metadata.json"
        bad_meta.write_text(bad_payload, encoding="utf-8")
        assert main(["--cases", str(cases_path), "--metadata", str(bad_meta)]) == 2
