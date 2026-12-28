"""Semantic search service using FAISS and sentence-transformers."""

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import faiss
import numpy as np
from sentence_transformers import SentenceTransformer

from config.settings import Paths, get_settings
from src.utils.document_formatter import DocumentFormatter, MedicalRelevanceScorer

logger = logging.getLogger(__name__)


class VectorSearch:
    """FAISS-backed medical literature search with relevance reranking."""

    def __init__(self, model_name: Optional[str] = None) -> None:
        settings = get_settings()
        self.model_name = model_name or settings.embedding_model
        self.model: Optional[SentenceTransformer] = None
        self.index: Optional[faiss.Index] = None
        self.documents: List[Dict[str, Any]] = []
        self.embeddings: Optional[np.ndarray] = None
        self.formatter = DocumentFormatter()
        self.scorer = MedicalRelevanceScorer()
        self._query_embedding_cache: Dict[str, np.ndarray] = {}
        self._cache_max_size = 1000
        self._load_model()

    def _load_model(self) -> None:
        try:
            self.model = SentenceTransformer(self.model_name)
            logger.info("Loaded sentence transformer model: %s", self.model_name)
        except Exception as exc:
            logger.error("Failed to load sentence transformer model: %s", exc)

    def _get_query_embedding(self, query: str) -> Optional[np.ndarray]:
        if self.model is None:
            return None
        if query in self._query_embedding_cache:
            return self._query_embedding_cache[query]

        embedding = self.model.encode([query])
        faiss.normalize_L2(embedding)
        if len(self._query_embedding_cache) >= self._cache_max_size:
            del self._query_embedding_cache[next(iter(self._query_embedding_cache))]
        self._query_embedding_cache[query] = embedding
        return embedding

    def load_processed_data(self, data_dir: Optional[str] = None) -> None:
        """Load JSON corpora from disk and build/persist a fresh FAISS index."""
        if self.model is None:
            logger.error("Model not loaded. Cannot process documents.")
            return

        data_path = Path(data_dir) if data_dir else Paths.PROCESSED_DIR
        json_files = list(data_path.glob("*.json"))
        if not json_files:
            logger.warning("No JSON files found in %s", data_path)
            return

        documents: List[Dict[str, Any]] = []
        for json_file in json_files:
            try:
                with open(json_file, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                items = data if isinstance(data, list) else [data]
                for item in items:
                    if isinstance(item, dict):
                        formatted = self.formatter.format_document(item, json_file.name)
                        if formatted:
                            documents.extend(formatted)
            except Exception as exc:
                logger.error("Error loading %s: %s", json_file, exc)

        self.documents = documents
        logger.info("Loaded %d documents from %s", len(documents), data_path)
        if documents:
            self._create_index()

    def _create_index(self) -> None:
        if self.model is None:
            return
        texts = self._prepare_texts_for_embedding()
        if not texts:
            return
        try:
            self.embeddings = self.model.encode(texts, show_progress_bar=True, batch_size=32)
            self.index = faiss.IndexFlatIP(self.embeddings.shape[1])
            faiss.normalize_L2(self.embeddings)
            self.index.add(self.embeddings)
            logger.info("Created index with %d documents", self.index.ntotal)
            self._save_index()
        except Exception as exc:
            logger.error("Error creating embeddings: %s", exc)

    def _prepare_texts_for_embedding(self) -> List[str]:
        texts: List[str] = []
        for doc in self.documents:
            parts = [doc["title"]] if doc.get("title") else []
            source_type = doc.get("source_type")
            if source_type == "pubmed_article":
                if doc.get("abstract"):
                    parts.append(doc["abstract"])
                if doc.get("mesh_terms"):
                    parts.append("Medical terms: " + " ".join(doc["mesh_terms"]))
            elif source_type == "who_guideline":
                body = doc.get("body", "")
                parts.append(body[:2000] + "..." if len(body) > 2000 else body)
            elif doc.get("content"):
                parts.append(doc["content"])
            texts.append(" ".join(" ".join(parts).split()))
        return texts

    def _save_index(self) -> None:
        try:
            faiss.write_index(self.index, str(Paths.FAISS_INDEX_PATH))
            with open(Paths.DOCUMENTS_METADATA_PATH, "w", encoding="utf-8") as fh:
                json.dump(self.documents, fh, indent=2, ensure_ascii=False)
            logger.info("Saved index and metadata to disk")
        except Exception as exc:
            logger.error("Error saving index: %s", exc)

    def _load_index(self) -> bool:
        try:
            if not Paths.FAISS_INDEX_PATH.exists() or not Paths.DOCUMENTS_METADATA_PATH.exists():
                return False
            self.index = faiss.read_index(str(Paths.FAISS_INDEX_PATH))
            with open(Paths.DOCUMENTS_METADATA_PATH, "r", encoding="utf-8") as fh:
                self.documents = json.load(fh)
            logger.info("Loaded index with %d documents from disk", len(self.documents))
            return True
        except Exception as exc:
            logger.error("Error loading index from disk: %s", exc)
            return False

    def search(self, query: str, k: Optional[int] = None) -> List[Dict[str, Any]]:
        """Return top-``k`` reranked documents matching ``query``."""
        if self.model is None or self.index is None:
            logger.error("Model or index not loaded")
            return []

        k = k or get_settings().vector_search_top_k
        try:
            query_embedding = self._get_query_embedding(query)
            if query_embedding is None:
                return []

            extended_k = min(k * 3, len(self.documents))
            scores, indices = self.index.search(query_embedding, extended_k)
            query_terms = set(query.lower().split())

            results: List[Dict[str, Any]] = []
            for rank, (score, idx) in enumerate(zip(scores[0], indices[0]), start=1):
                if idx < len(self.documents):
                    doc = self.documents[idx].copy()
                    doc["relevance_score"] = self.scorer.calculate_score(
                        doc, query_terms, float(score)
                    )
                    doc["rank"] = rank
                    results.append(doc)

            results.sort(key=lambda item: item["relevance_score"], reverse=True)
            return results[:k]
        except Exception as exc:
            logger.error("Error during search: %s", exc)
            return []

    def enhanced_medical_search(
        self,
        query: str,
        medications: Optional[List[str]] = None,
        patient_info: Optional[Dict[str, Any]] = None,
        k: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Multi-stage retrieval with medication filtering, MeSH expansion, and deduplication."""
        k = k or get_settings().vector_search_top_k
        initial_results = self.search(query, k * 2)
        filtered = (
            self._filter_medical_relevance(initial_results, medications)
            if medications
            else initial_results
        )
        diverse = self._ensure_result_diversity(filtered)

        if len(diverse) < k:
            expanded_query = self._expand_query_from_results(query, diverse)
            if expanded_query != query:
                diverse = self._ensure_result_diversity(diverse + self.search(expanded_query, k))
            if len(diverse) < k:
                diverse = self._ensure_result_diversity(diverse + initial_results)

        if patient_info:
            for result in diverse:
                factor = self.scorer._calculate_patient_relevance(result, patient_info)
                result["relevance_score"] = result.get("relevance_score", 0.5) * factor
            diverse.sort(key=lambda item: item.get("relevance_score", 0), reverse=True)

        return diverse[:k]

    @staticmethod
    def _filter_medical_relevance(
        results: List[Dict[str, Any]], medications: List[str]
    ) -> List[Dict[str, Any]]:
        med_terms = {med.lower() for med in medications}
        return [
            result
            for result in results
            if any(med in result.get("content", "").lower() for med in med_terms)
            or bool({term.lower() for term in result.get("mesh_terms", [])} & med_terms)
        ]

    @staticmethod
    def _expand_query_from_results(original_query: str, results: List[Dict[str, Any]]) -> str:
        additional_terms = {
            term.lower() for result in results[:3] for term in result.get("mesh_terms", [])[:5]
        }
        return " ".join([original_query, *sorted(additional_terms)])

    @staticmethod
    def _ensure_result_diversity(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        diverse: List[Dict[str, Any]] = []
        seen_sources = set()
        for result in results:
            source = result.get("source") or result.get("id")
            if source in seen_sources:
                continue
            if source:
                seen_sources.add(source)
            diverse.append(result)
        return diverse

    def get_stats(self) -> Dict[str, Any]:
        if self.embeddings is not None:
            embedding_dimension = int(self.embeddings.shape[1])
        elif self.index is not None:
            embedding_dimension = int(self.index.d)
        else:
            embedding_dimension = 0

        stats: Dict[str, Any] = {
            "total_documents": len(self.documents),
            "model_name": self.model_name,
            "index_loaded": self.index is not None,
            "embedding_dimension": embedding_dimension,
        }
        if self.documents:
            source_types: Dict[str, int] = {}
            for doc in self.documents:
                source_type = doc.get("source_type", "unknown")
                source_types[source_type] = source_types.get(source_type, 0) + 1
            stats["source_types"] = source_types
        return stats
