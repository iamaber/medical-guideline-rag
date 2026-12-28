"""Document formatting and relevance scoring for medical vector search."""

from datetime import datetime
from typing import Any, Dict, List, Optional

_SECTION_PRIORITIES = {
    "conclusions": 5,
    "results": 4,
    "abstract": 3,
    "methodology": 2,
    "title": 1,
    "guideline": 4,
    "general": 2,
}

_SECTION_KEYWORDS = {
    "methods": ("methods", "methodology", "design", "participants"),
    "results": ("results", "findings", "outcomes", "data"),
    "conclusion": ("conclusion", "conclusions", "summary", "implications"),
}

_DECAY_RATES = {
    "drug_safety": 0.9,
    "guidelines": 0.7,
    "mechanisms": 0.3,
    "case_studies": 0.8,
}


class DocumentFormatter:
    """Formats raw PubMed articles, WHO guidelines, and generic records for indexing."""

    def format_document(
        self, item: Dict[str, Any], source_file: str
    ) -> Optional[List[Dict[str, Any]]]:
        if "pmid" in item:
            return self._format_pubmed_article(item, source_file)
        if "id" in item and "body" in item:
            return [self._format_who_guideline(item, source_file)]
        result = self._format_generic_document(item, source_file)
        return [result] if result else None

    def _format_pubmed_article(
        self, item: Dict[str, Any], source_file: str
    ) -> List[Dict[str, Any]]:
        return [
            {
                "id": f"{item['pmid']}_{section_type}",
                "title": item.get("title", ""),
                "content": content,
                "source": item.get("source", source_file),
                "source_type": "pubmed_article",
                "section_type": section_type,
                "section_priority": _SECTION_PRIORITIES.get(section_type, 1),
                "mesh_terms": item.get("mesh_terms", []),
                "publication_year": item.get("year", 0),
                "abstract": item.get("abstract", ""),
                "publication_date": item.get("publication_date", ""),
            }
            for section_type, content in self._extract_medical_sections(item).items()
            if content
        ]

    @staticmethod
    def _format_who_guideline(item: Dict[str, Any], source_file: str) -> Dict[str, Any]:
        title = item.get("title", "")
        body = item.get("body", "")
        return {
            "id": str(item["id"]),
            "title": title,
            "content": f"{title}. {body}" if title and body else (title or body),
            "source": item.get("source", source_file),
            "source_type": "who_guideline",
            "section_type": "guideline",
            "section_priority": 4,
            "body": body,
            "keywords": item.get("keywords", []),
        }

    @staticmethod
    def _format_generic_document(
        item: Dict[str, Any], source_file: str
    ) -> Optional[Dict[str, Any]]:
        text_content = next(
            (
                str(item[field])
                for field in ("title", "abstract", "body", "content", "text", "description")
                if item.get(field)
            ),
            "",
        )
        if not text_content:
            return None
        return {
            "id": str(item.get("id", item.get("pmid", item.get("guid", "")))),
            "title": str(item.get("title", "")),
            "content": text_content,
            "source": str(item.get("source", source_file)),
            "source_type": "processed_data",
            "section_type": "general",
            "section_priority": 2,
            "mesh_terms": item.get("mesh_terms", []),
            "keywords": item.get("keywords", []),
        }

    def _extract_medical_sections(self, item: Dict[str, Any]) -> Dict[str, str]:
        abstract = item.get("abstract", "")
        sections = {"title": item.get("title", ""), "abstract": abstract}
        if abstract:
            lower = abstract.lower()
            if "methods" in lower or "methodology" in lower:
                sections["methodology"] = self._extract_section(abstract, "methods")
            if "results" in lower:
                sections["results"] = self._extract_section(abstract, "results")
            if "conclusion" in lower:
                sections["conclusions"] = self._extract_section(abstract, "conclusion")
        return sections

    @staticmethod
    def _extract_section(text: str, section_type: str) -> str:
        lower = text.lower()
        for keyword in _SECTION_KEYWORDS.get(section_type, ()):
            start = lower.find(keyword)
            if start != -1:
                sentences = text[start:].split(".")
                return ". ".join(sentences[:2]) + "." if len(sentences) > 1 else sentences[0]
        return ""


class MedicalRelevanceScorer:
    """Reranks vector-search hits using term overlap, section priority, recency, and patient fit."""

    def __init__(self, current_year: Optional[int] = None) -> None:
        self._current_year = current_year

    @property
    def current_year(self) -> int:
        return self._current_year if self._current_year is not None else datetime.now().year

    def calculate_score(
        self,
        doc: Dict[str, Any],
        query_terms: set,
        base_score: float,
        patient_info: Optional[Dict[str, Any]] = None,
    ) -> float:
        score = (
            base_score
            + self._calculate_term_overlap(doc, query_terms)
            + (doc.get("section_priority", 1) / 5) * 0.1
            + self._calculate_recency_bonus(doc)
        )
        score *= self._calculate_temporal_weight(doc)
        if patient_info:
            score *= self._calculate_patient_relevance(doc, patient_info)
        return score

    @staticmethod
    def _calculate_term_overlap(doc: Dict[str, Any], query_terms: set) -> float:
        if not query_terms:
            return 0.0
        content_terms = set(doc.get("content", "").lower().split())
        mesh_terms = {term.lower() for term in doc.get("mesh_terms", [])}
        return (
            len(query_terms & content_terms) / len(query_terms) * 0.2
            + len(query_terms & mesh_terms) / len(query_terms) * 0.3
        )

    def _calculate_recency_bonus(self, doc: Dict[str, Any]) -> float:
        if doc.get("source_type") != "pubmed_article":
            return 0.0
        pub_year = doc.get("publication_year") or 0
        if pub_year <= 0:
            return 0.0
        span = max(1, self.current_year - 2000)
        return min(1.0, max(0.0, (pub_year - 2000) / span)) * 0.1

    def _calculate_temporal_weight(self, doc: Dict[str, Any]) -> float:
        pub_year = doc.get("publication_year") or 0
        if pub_year <= 0:
            return 0.5
        decay_rate = _DECAY_RATES.get(self._classify_document_type(doc), 0.5)
        years_old = max(0, self.current_year - pub_year)
        return max(0.1, 1 - (years_old * decay_rate / 20))

    @staticmethod
    def _classify_document_type(doc: Dict[str, Any]) -> str:
        combined = (doc.get("title", "") + doc.get("content", "")).lower()
        for doc_type, cues in (
            ("drug_safety", ("adverse", "safety", "warning")),
            ("guidelines", ("guideline", "recommendation")),
            ("mechanisms", ("mechanism", "pathway", "target")),
            ("case_studies", ("case", "patient", "report")),
        ):
            if any(term in combined for term in cues):
                return doc_type
        return "general"

    @staticmethod
    def _calculate_patient_relevance(doc: Dict[str, Any], patient_info: Dict[str, Any]) -> float:
        relevance = 1.0
        content = doc.get("content", "").lower()
        age = patient_info.get("age", 0)
        gender = patient_info.get("gender", "O")

        if age > 65 and "elderly" in content:
            relevance += 0.3
        elif age < 18 and any(term in content for term in ("pediatric", "children")):
            relevance += 0.3
        elif 18 <= age <= 65 and "adult" in content:
            relevance += 0.1

        if gender == "F" and any(term in content for term in ("women", "female", "pregnancy")):
            relevance += 0.2
        elif gender == "M" and any(term in content for term in ("men", "male")):
            relevance += 0.2

        return min(2.0, relevance)
