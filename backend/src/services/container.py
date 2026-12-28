"""Lazy singleton container for backend services."""

import logging
from typing import Any, Callable, Dict, Optional, TypeVar

from src.services.drug_lookup import DrugLookup
from src.services.jina_scraper import JinaScraper
from src.services.llm_client import UnifiedLLMClient, get_llm_client
from src.services.medical_knowledge_graph import MedicalKnowledgeGraph
from src.services.vector_search import VectorSearch

logger = logging.getLogger(__name__)

T = TypeVar("T")
_REQUIRED_SERVICES = (
    "drug_lookup",
    "jina_scraper",
    "vector_search",
    "llm_client",
    "knowledge_graph",
)


def _create_vector_search() -> VectorSearch:
    instance = VectorSearch()
    if not instance._load_index():
        logger.info("Creating new vector search index")
        instance.load_processed_data()
    return instance


class ServiceContainer:
    """Initializes each backend service on first access and caches it."""

    def __init__(self) -> None:
        self._instances: Dict[str, Any] = {}

    def _get_or_create(self, name: str, factory: Callable[[], T]) -> T:
        if name not in self._instances:
            logger.info("Initializing %s service", name)
            self._instances[name] = factory()
        return self._instances[name]

    def drug_lookup(self) -> DrugLookup:
        return self._get_or_create("drug_lookup", DrugLookup)

    def jina_scraper(self) -> JinaScraper:
        return self._get_or_create("jina_scraper", JinaScraper)

    def vector_search(self) -> VectorSearch:
        return self._get_or_create("vector_search", _create_vector_search)

    def llm_client(self) -> UnifiedLLMClient:
        return self._get_or_create("llm_client", get_llm_client)

    def knowledge_graph(self) -> MedicalKnowledgeGraph:
        return self._get_or_create("knowledge_graph", MedicalKnowledgeGraph)

    def is_available(self, service_name: str) -> bool:
        return service_name in self._instances

    def all_available(self) -> bool:
        return all(name in self._instances for name in _REQUIRED_SERVICES)

    def get_health_status(self) -> Dict[str, bool]:
        checks: Dict[str, Callable[[Any], bool]] = {
            "drug_lookup": lambda svc: len(svc.drug_db) > 0,
            "vector_search": lambda svc: svc.index is not None,
            "llm_client": lambda svc: svc.is_available,
            "jina_scraper": lambda _svc: True,
            "knowledge_graph": lambda _svc: True,
        }
        return {
            name: check(self._instances[name])
            for name, check in checks.items()
            if name in self._instances
        }


_container: Optional[ServiceContainer] = None


def get_services() -> ServiceContainer:
    """Return the shared ServiceContainer singleton."""
    global _container
    if _container is None:
        _container = ServiceContainer()
    return _container
