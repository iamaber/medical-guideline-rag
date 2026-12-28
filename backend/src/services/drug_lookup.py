"""Brand-name to MedEx URL lookup service."""

import json
import logging
from pathlib import Path
from typing import Dict, List, Optional

from config.settings import Paths

logger = logging.getLogger(__name__)


class DrugLookup:
    """Resolves Bangladeshi brand names to MedEx URLs with ambiguity protection."""

    MIN_MATCH_SCORE = 0.6
    AMBIGUITY_MARGIN = 0.05

    def __init__(self, db_path: Optional[str] = None) -> None:
        self.db_path = Path(db_path) if db_path else Paths.DRUG_DB_PATH
        self.drug_db: Dict[str, str] = self._load_drug_db()
        self._normalized_db: Dict[str, str] = self._build_normalized_db(self.drug_db)

    def _read_drug_db(self) -> Dict[str, str]:
        with open(self.db_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        brands = data["brands"] if isinstance(data, dict) and "brands" in data else data
        if not isinstance(brands, list):
            raise ValueError("Drug database must be a list of brand records")

        drug_lookup: Dict[str, str] = {}
        for brand in brands:
            if isinstance(brand, dict):
                name = brand.get("brand_name", brand.get("name", ""))
                url = brand.get("brand_url", brand.get("url", ""))
                if name and url:
                    drug_lookup[name.lower()] = url
        logger.info("Loaded %d drugs from database", len(drug_lookup))
        return drug_lookup

    def _load_drug_db(self) -> Dict[str, str]:
        try:
            return self._read_drug_db()
        except FileNotFoundError:
            logger.error("Drug database not found at %s", self.db_path)
            return {}
        except json.JSONDecodeError as exc:
            logger.error("Invalid JSON in drug database: %s", exc)
            return {}
        except Exception as exc:
            logger.error("Error loading drug database: %s", exc)
            return {}

    @staticmethod
    def _normalize(name: str) -> str:
        return " ".join(name.casefold().replace("-", " ").replace("/", " ").split())

    @classmethod
    def _build_normalized_db(cls, drug_db: Dict[str, str]) -> Dict[str, str]:
        return {cls._normalize(name): url for name, url in drug_db.items()}

    @staticmethod
    def _match_score(query: str, candidate: str) -> float:
        if query == candidate:
            return 1.0
        if candidate.startswith(query):
            return 0.7 + 0.3 * (len(query) / len(candidate))
        if query in candidate:
            return 0.6 + 0.2 * (len(query) / len(candidate))
        query_tokens = set(query.split())
        candidate_tokens = set(candidate.split())
        if query_tokens and query_tokens.issubset(candidate_tokens):
            return 0.5 + 0.2 * (len(query_tokens) / len(candidate_tokens))
        return 0.0

    def find_drug_url(self, drug_name: str) -> Optional[str]:
        """Return an unambiguous MedEx URL for ``drug_name``, or ``None``."""
        query = self._normalize(drug_name) if drug_name else ""
        if not query:
            return None

        exact = self._normalized_db.get(query)
        if exact:
            return exact

        scored = [
            (score, candidate, url)
            for candidate, url in self._normalized_db.items()
            if (score := self._match_score(query, candidate)) >= self.MIN_MATCH_SCORE
        ]
        if not scored:
            logger.warning("Drug not found in database: %s", drug_name)
            return None

        scored.sort(key=lambda entry: entry[0], reverse=True)
        best_score, best_name, best_url = scored[0]
        rivals = {
            url for score, _, url in scored[1:] if best_score - score < self.AMBIGUITY_MARGIN
        } - {best_url}
        if rivals:
            logger.warning(
                "Ambiguous drug lookup for '%s': '%s' matches %d different brands",
                drug_name,
                best_name,
                len(rivals) + 1,
            )
            return None
        return best_url

    def search_drugs(self, query: str, limit: int = 10) -> List[str]:
        if not query or len(query) < 2:
            return []
        query_lower = query.lower()
        matches = [name for name in self.drug_db if query_lower in name]
        matches.sort(key=lambda name: (not name.startswith(query_lower), len(name), name))
        return [" ".join(word.capitalize() for word in name.split()) for name in matches[:limit]]

    def reload_database(self) -> bool:
        """Reload the drug database atomically, preserving prior data on failure."""
        try:
            drug_db = self._read_drug_db()
            self._normalized_db = self._build_normalized_db(drug_db)
            self.drug_db = drug_db
            return True
        except Exception as exc:
            logger.error("Failed to reload drug database: %s", exc)
            return False
