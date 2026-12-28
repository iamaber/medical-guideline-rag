"""Jina Reader scraper for MedEx drug monographs."""

import logging
import re
import threading
from dataclasses import dataclass
from typing import Optional

import requests

from config.settings import get_settings
from src.utils.ttl_cache import TTLCache

logger = logging.getLogger(__name__)

_GENERIC_LINK = re.compile(
    r"\[([^\]\r\n]+)\]\(https?://(?:www\.)?medex\.com\.bd/generics/\d+/[\w-]+/?\)"
)


@dataclass(frozen=True)
class MedexPage:
    text: str
    generic_name: Optional[str]


class JinaScraper:
    """Fetches MedEx monographs through the Jina Reader API with a 6-hour cache."""

    def __init__(self, api_key: Optional[str] = None) -> None:
        settings = get_settings()
        self.base_url = settings.jina_base_url
        self.timeout = settings.request_timeout
        self.session = requests.Session()
        self._page_cache: TTLCache[MedexPage] = TTLCache(max_entries=256, ttl_seconds=6 * 60 * 60)
        self._cache_lock = threading.Lock()

        headers = {
            "User-Agent": "Mozilla/5.0 (compatible; MedicalAdvisor/1.0)",
            "Accept": "text/plain, application/json",
            "Accept-Language": "en-US,en;q=0.9",
        }
        effective_key = api_key or (
            settings.jina_api_key.get_secret_value() if settings.jina_api_key else None
        )
        if effective_key:
            headers["Authorization"] = f"Bearer {effective_key}"
        self.session.headers.update(headers)

    def scrape_medex_page(self, medex_url: str) -> Optional[MedexPage]:
        """Return scraped monograph text and generic name, or ``None`` on failure."""
        if not medex_url:
            return None

        with self._cache_lock:
            cached = self._page_cache.get(medex_url)
        if cached is not None:
            logger.info("Serving cached monograph for: %s", medex_url)
            return cached

        try:
            logger.info("Scraping URL: %s", medex_url)
            response = self.session.get(
                f"{self.base_url}{medex_url}",
                headers={"X-With-Links-Summary": "true"},
                timeout=self.timeout,
            )
            if response.status_code != 200:
                logger.warning("Failed to scrape %s: HTTP %s", medex_url, response.status_code)
                return None

            text, _, links = response.text.partition("\nLinks/Buttons:\n")
            generic = _GENERIC_LINK.search(links)
            page = MedexPage(text=text, generic_name=generic.group(1) if generic else None)
            with self._cache_lock:
                self._page_cache.put(medex_url, page)
            return page
        except Exception as exc:
            logger.error("Unexpected error scraping %s: %s", medex_url, exc)
            return None
