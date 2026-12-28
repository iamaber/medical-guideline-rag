"""Tests for document formatting and medical relevance scoring."""

from datetime import datetime as real_datetime

import pytest

from src.utils import document_formatter
from src.utils.document_formatter import MedicalRelevanceScorer


def test_relevance_scorer_uses_dynamic_current_year(monkeypatch: pytest.MonkeyPatch) -> None:
    """When current_year is omitted, scoring reflects the live calendar year."""
    fake_year = {"value": 2026}

    class _FakeDateTime:
        @classmethod
        def now(cls) -> real_datetime:
            return real_datetime(fake_year["value"], 6, 15)

    monkeypatch.setattr(document_formatter, "datetime", _FakeDateTime)

    scorer = MedicalRelevanceScorer()
    doc_2026 = {
        "source_type": "pubmed_article",
        "title": "Metformin clinical trial",
        "content": "Metformin safety and efficacy.",
        "publication_year": 2026,
    }

    assert scorer.current_year == 2026
    assert scorer._calculate_recency_bonus(doc_2026) == pytest.approx(0.1)
    assert scorer._calculate_temporal_weight(doc_2026) == pytest.approx(1.0)

    # Advancing the calendar year updates the same scorer instance dynamically.
    fake_year["value"] = 2030
    assert scorer.current_year == 2030
    assert scorer._calculate_recency_bonus(doc_2026) < 0.1
    assert scorer._calculate_temporal_weight(doc_2026) < 1.0


def test_relevance_scorer_respects_explicit_current_year() -> None:
    """Passing current_year explicitly pins reference-year calculations."""
    scorer = MedicalRelevanceScorer(current_year=2025)
    doc_2025 = {
        "source_type": "pubmed_article",
        "title": "Hypertension guideline",
        "content": "Guideline recommendation for blood pressure.",
        "publication_year": 2025,
    }
    doc_2020 = {**doc_2025, "publication_year": 2020}

    assert scorer.current_year == 2025
    assert scorer._calculate_recency_bonus(doc_2025) == pytest.approx(0.1)
    assert scorer._calculate_recency_bonus(doc_2020) < scorer._calculate_recency_bonus(doc_2025)
    assert scorer._calculate_temporal_weight(doc_2025) == pytest.approx(1.0)
    assert scorer._calculate_temporal_weight(doc_2020) < 1.0


def test_relevance_scorer_handles_boundary_and_future_years() -> None:
    """Years at 2000 or ahead of current_year stay safely bounded."""
    scorer = MedicalRelevanceScorer(current_year=2000)
    doc = {
        "source_type": "pubmed_article",
        "title": "Future study",
        "content": "Clinical results.",
        "publication_year": 2027,
    }
    assert scorer._calculate_recency_bonus(doc) == pytest.approx(0.1)
    assert scorer._calculate_temporal_weight(doc) == pytest.approx(1.0)
