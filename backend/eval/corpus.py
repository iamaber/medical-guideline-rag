"""Offline loader for PubMed articles bundled in documents_metadata.json."""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

PUBMED_URL_RE = re.compile(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d+)")
DOC_ID_PMID_RE = re.compile(r"^(\d+)(?:_|$)")


@dataclass(frozen=True)
class ArticleRecord:
    """Normalized PubMed article record indexed by PMID."""

    pmid: str
    title: str
    abstract: str
    source: str


def extract_pmid_from_record(record: Dict[str, Any]) -> Optional[str]:
    """Extract a numeric PMID from a documents_metadata.json entry."""
    source = str(record.get("source", ""))
    match = PUBMED_URL_RE.search(source)
    if match:
        return match.group(1)
    if record.get("source_type") == "pubmed_article":
        id_match = DOC_ID_PMID_RE.match(str(record.get("id", "")))
        if id_match:
            return id_match.group(1)
    return None


def build_corpus(records: Iterable[Dict[str, Any]]) -> Dict[str, ArticleRecord]:
    """Index PubMed records by PMID, keeping the richest abstract text per article."""
    corpus: Dict[str, ArticleRecord] = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        pmid = extract_pmid_from_record(record)
        if not pmid:
            continue

        title = str(record.get("title", "")).strip()
        abstract = str(record.get("abstract") or "").strip()
        if not abstract and record.get("section_type") != "title":
            abstract = str(record.get("content") or "").strip()
        source = str(record.get("source") or f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/").strip()

        existing = corpus.get(pmid)
        if existing is None or len(abstract) > len(existing.abstract):
            corpus[pmid] = ArticleRecord(
                pmid=pmid,
                title=title or (existing.title if existing else ""),
                abstract=abstract or (existing.abstract if existing else ""),
                source=source,
            )
    return corpus


def load_corpus(metadata_path: Path) -> Dict[str, ArticleRecord]:
    """Load the PubMed corpus from a JSON metadata file."""
    with open(metadata_path, "r", encoding="utf-8") as fh:
        records = json.load(fh)
    if not isinstance(records, list):
        raise ValueError(f"Metadata file must contain a JSON list of records: {metadata_path}")
    corpus = build_corpus(records)
    if not corpus:
        raise ValueError(f"No PubMed articles with PMIDs found in metadata file: {metadata_path}")
    return corpus
