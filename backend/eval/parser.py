"""Markdown answer splitting and PMID citation extraction."""

import re
from dataclasses import dataclass, field
from typing import List, Tuple

# Matches bracketed groups like [PMID:12345678], [PMID: 12345678, PMID: 87654321],
# or [PMID:12345678, 87654321], as well as standalone PMID:12345678 tokens.
_MARKDOWN_PMID_LINK_RE = re.compile(
    r"\[\s*(PMID:\s*\d+)\s*\]\(https?://pubmed\.ncbi\.nlm\.nih\.gov/\d+/?\)",
    re.IGNORECASE,
)
_BRACKET_CITATION_GROUP_RE = re.compile(
    r"\[+\s*(?:PMID:\s*\d+(?:\s*[,;]\s*(?:PMID:\s*)?\d+)*)\s*\]+",
    re.IGNORECASE,
)
_BARE_PMID_RE = re.compile(r"\bPMID:\s*(\d+)\b", re.IGNORECASE)
_WHO_CITATION_RE = re.compile(r"\[WHO:[^\]]+\]", re.IGNORECASE)
_HEADING_RE = re.compile(r"^\s*#{1,6}\s+")
_TABLE_DIVIDER_RE = re.compile(r"^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*$")
_HORIZONTAL_RULE_RE = re.compile(r"^\s*(?:[-*_]\s*){3,}$")
_LIST_PREFIX_RE = re.compile(r"^\s*(?:[-*•]+|\d+[.)])\s+")
_MARKDOWN_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?://[^)]+)\)")
_BOLD_ITALIC_RE = re.compile(r"(\*\*|__|\*|_|`)")

# Protect common abbreviations and decimals from naive sentence splitting.
_ABBREV_RE = re.compile(
    r"\b(?:e\.g|i\.e|vs|Dr|Mr|Mrs|Ms|Prof|Fig|No|St|approx|etc)\.",
    re.IGNORECASE,
)
_DECIMAL_RE = re.compile(r"(\d)\.(\d)")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\[(*_\"'])")

_DISCLAIMER_PATTERNS = (
    re.compile(r"\bfor education(?:al)?(?: purposes)? only\b", re.IGNORECASE),
    re.compile(r"\bthis is not medical advice\b", re.IGNORECASE),
    re.compile(r"\bnot a substitute for professional medical advice\b", re.IGNORECASE),
    re.compile(
        r"^(?:always\s+)?consult\s+(?:a|your)\s+"
        r"(?:doctor|physician|pharmacist|healthcare\s+provider)",
        re.IGNORECASE,
    ),
    re.compile(
        r"^for medical emergencies,\s+please contact your healthcare provider",
        re.IGNORECASE,
    ),
)

_ABSTENTION_PATTERNS = (
    re.compile(
        r"\bnot\s+(?:detailed|covered|specified|addressed|reported)\s+in\s+the\s+"
        r"(?:provided|supplied)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bno\s+matching\s+literature\s+was\s+retrieved\b", re.IGNORECASE),
    re.compile(
        r"\b(?:provided|supplied)\s+(?:context|evidence|abstracts?|text)\s+does\s+not\s+"
        r"(?:cover|specify|mention|include|provide)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\binsufficient\s+evidence\s+in\s+the\s+(?:provided|supplied)\b", re.IGNORECASE),
    re.compile(r"\bno\s+evidence\s+in\s+the\s+(?:provided|supplied)\b", re.IGNORECASE),
)

# Short standalone label lines such as "Monitoring parameters:" or "Do's and Don'ts"
_SECTION_LABEL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9\s/&'-]{0,55}:$")


@dataclass(frozen=True)
class ParsedSentence:
    """One extracted sentence from an answer."""

    raw: str
    claim_text: str
    pmids: Tuple[str, ...]
    is_abstention: bool = False


@dataclass(frozen=True)
class ParsedAnswer:
    """Structured decomposition of an advice answer into claims and abstentions."""

    claims: List[ParsedSentence] = field(default_factory=list)
    abstentions: List[ParsedSentence] = field(default_factory=list)


def extract_pmids(text: str) -> List[str]:
    """Extract unique PMIDs from a sentence while preserving order."""
    normalized = _MARKDOWN_PMID_LINK_RE.sub(r"[\1]", text)
    pmids: List[str] = []
    seen = set()

    for group_match in _BRACKET_CITATION_GROUP_RE.finditer(normalized):
        for digits in re.findall(r"\d+", group_match.group(0)):
            if digits not in seen:
                seen.add(digits)
                pmids.append(digits)

    for bare_match in _BARE_PMID_RE.finditer(normalized):
        digits = bare_match.group(1)
        if digits not in seen:
            seen.add(digits)
            pmids.append(digits)

    return pmids


def strip_citations(text: str) -> str:
    """Remove citation brackets and markdown wrappers from a sentence."""
    cleaned = _MARKDOWN_PMID_LINK_RE.sub("", text)
    cleaned = _BRACKET_CITATION_GROUP_RE.sub("", cleaned)
    cleaned = _BARE_PMID_RE.sub("", cleaned)
    cleaned = _WHO_CITATION_RE.sub("", cleaned)
    cleaned = _MARKDOWN_LINK_RE.sub(r"\1", cleaned)
    cleaned = _BOLD_ITALIC_RE.sub("", cleaned)
    cleaned = re.sub(r"\(\s*\)", "", cleaned)
    cleaned = re.sub(r"\[\s*\]", "", cleaned)
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    return " ".join(cleaned.split()).strip()


def _split_block_into_sentences(block: str) -> List[str]:
    """Split a paragraph or list item into sentences without breaking abbreviations."""
    protected = _DECIMAL_RE.sub(r"\1<DOT>\2", block)
    protected = _ABBREV_RE.sub(lambda m: m.group(0).replace(".", "<DOT>"), protected)
    parts = _SENTENCE_SPLIT_RE.split(protected)
    return [part.replace("<DOT>", ".").strip() for part in parts if part.strip()]


def _is_disclaimer(text: str) -> bool:
    return any(pattern.search(text) for pattern in _DISCLAIMER_PATTERNS)


def _is_abstention(text: str) -> bool:
    return any(pattern.search(text) for pattern in _ABSTENTION_PATTERNS)


def _is_structural_or_trivial(claim_text: str) -> bool:
    stripped = claim_text.strip()
    if not stripped:
        return True
    if _SECTION_LABEL_RE.match(stripped):
        return True
    words = re.findall(r"[A-Za-z0-9]+", stripped)
    return len(words) < 3


def parse_answer(answer: str) -> ParsedAnswer:
    """Parse a markdown advice answer into claim sentences and abstention sentences."""
    claims: List[ParsedSentence] = []
    abstentions: List[ParsedSentence] = []

    blocks: List[str] = []
    paragraph_lines: List[str] = []

    def _flush_paragraph() -> None:
        if paragraph_lines:
            blocks.append(" ".join(paragraph_lines))
            paragraph_lines.clear()

    for raw_line in answer.splitlines():
        line = raw_line.strip()
        if not line:
            _flush_paragraph()
            continue
        if (
            _HEADING_RE.match(line)
            or _TABLE_DIVIDER_RE.match(line)
            or _HORIZONTAL_RULE_RE.match(line)
        ):
            _flush_paragraph()
            continue

        # Markdown table row -> evaluate each non-header cell individually.
        if line.startswith("|") and line.endswith("|") and line.count("|") >= 2:
            _flush_paragraph()
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            header_labels = {"DO", "DON'T", "DO'S", "DON'TS", "RECOMMENDATION", "WARNING"}
            if all(cell.upper() in header_labels for cell in cells if cell):
                continue
            for cell in cells:
                if cell:
                    blocks.append(cell)
            continue

        if _LIST_PREFIX_RE.match(line):
            _flush_paragraph()
            item = _LIST_PREFIX_RE.sub("", line).strip()
            if item:
                blocks.append(item)
            continue

        paragraph_lines.append(line)

    _flush_paragraph()

    for block in blocks:
        for sentence in _split_block_into_sentences(block):
            pmids = tuple(extract_pmids(sentence))
            claim_text = strip_citations(sentence)
            if _is_structural_or_trivial(claim_text):
                continue
            if not pmids and _is_disclaimer(claim_text):
                continue

            is_abstention = (not pmids) and _is_abstention(claim_text)
            parsed = ParsedSentence(
                raw=sentence,
                claim_text=claim_text,
                pmids=pmids,
                is_abstention=is_abstention,
            )
            if is_abstention:
                abstentions.append(parsed)
            else:
                claims.append(parsed)

    return ParsedAnswer(claims=claims, abstentions=abstentions)
