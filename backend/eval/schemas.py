"""Data models for citation-faithfulness evaluation."""

from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field, model_validator

CitationVerdict = Literal[
    "supported", "unsupported", "fabricated_pmid", "unretrieved_pmid", "judge_error"
]


class PatientProfile(BaseModel):
    """Patient metadata for an evaluation case."""

    age: int = Field(..., ge=0, le=120)
    gender: Literal["M", "F", "O"]
    meds: List[str] = Field(..., min_length=1)
    schedule: List[str] = Field(..., min_length=1)
    conditions: List[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_schedule_length(self) -> "PatientProfile":
        if len(self.meds) != len(self.schedule):
            raise ValueError("meds and schedule must have the same length")
        return self


class ExpectedCitationLabel(BaseModel):
    """Curated ground-truth label for one cited sentence and PMID."""

    sentence_contains: str = Field(..., min_length=1)
    pmid: str = Field(..., pattern=r"^\d+$")
    supported: bool
    note: str = ""


class EvalCase(BaseModel):
    """A patient consultation case with retrieved context, saved answer, and labels."""

    case_id: str = Field(..., min_length=1)
    category: Literal["grounded", "failure_mode"] = "grounded"
    tags: List[str] = Field(default_factory=list)
    patient: PatientProfile
    # None = retrieval context unknown (check against full corpus);
    # [] = empty retrieval (any cited PMID is out of context).
    retrieved_pmids: Optional[List[str]] = None
    answer: str = Field(..., min_length=1)
    expected_labels: List[ExpectedCitationLabel] = Field(default_factory=list)
    abstract_overrides: Dict[str, str] = Field(default_factory=dict)
    notes: str = ""


class JudgeVerdict(BaseModel):
    """Decision returned by a citation judge for a single (claim, article) pair."""

    supported: bool
    score: float = Field(..., ge=0.0, le=1.0)
    rationale: str
    error: bool = False


class CitationCheck(BaseModel):
    """Evaluation result for one (sentence, pmid) citation."""

    sentence: str
    claim_text: str
    pmid: str
    in_corpus: bool
    in_retrieved_context: bool
    verdict: CitationVerdict
    support_score: float = Field(..., ge=0.0, le=1.0)
    rationale: str
    expected_supported: Optional[bool] = None


class CaseEvaluation(BaseModel):
    """Aggregated citation-faithfulness metrics for one patient case."""

    case_id: str
    category: str
    tags: List[str] = Field(default_factory=list)
    total_claims: int
    cited_claims: int
    uncited_claims: int
    uncited_claim_rate: float
    abstention_sentences: int
    who_citations: int = 0
    total_citations: int
    valid_corpus_citations: int
    in_context_citations: int
    supported_citations: int
    unsupported_citations: int
    fabricated_citations: int
    unretrieved_citations: int
    judge_errors: int = 0
    citation_support_rate: Optional[float]
    citation_checks: List[CitationCheck] = Field(default_factory=list)
    uncited_claim_sentences: List[str] = Field(default_factory=list)
    manual_label_total: int = 0
    manual_label_matches: int = 0
    manual_label_agreement: Optional[float] = None


class CategoryMetrics(BaseModel):
    """Subset summary grouped by case category."""

    cases: int
    total_claims: int
    uncited_claims: int
    uncited_claim_rate: float
    who_citations: int = 0
    total_citations: int
    supported_citations: int
    judge_errors: int = 0
    citation_support_rate: Optional[float]


class EvaluationSummary(BaseModel):
    """Aggregate report across an entire evaluation dataset."""

    judge_name: str
    total_cases: int
    total_claims: int
    cited_claims: int
    uncited_claims: int
    uncited_claim_rate: float
    abstention_sentences: int
    who_citations: int = 0
    total_citations: int
    valid_corpus_citations: int
    in_context_citations: int
    supported_citations: int
    unsupported_citations: int
    fabricated_citations: int
    unretrieved_citations: int
    judge_errors: int = 0
    citation_support_rate: Optional[float]
    valid_corpus_citation_rate: Optional[float]
    in_context_citation_rate: Optional[float]
    fabricated_pmid_rate: Optional[float]
    manual_label_total: int = 0
    manual_label_matches: int = 0
    manual_label_agreement: Optional[float] = None
    by_category: Dict[str, CategoryMetrics] = Field(default_factory=dict)
    cases: List[CaseEvaluation] = Field(default_factory=list)
