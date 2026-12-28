"""Markdown answer splitting and PMID / WHO citation extraction."""

import re
from dataclasses import dataclass, field
from typing import List, Tuple

# Markdown linked PMIDs such as [PMID:12345678](https://pubmed.ncbi.nlm.nih.gov/12345678/)
_MARKDOWN_PMID_LINK_RE = re.compile(
    r"\[\s*(PMIDs?[:\s]+\d+)\s*\]\(https?://pubmed\.ncbi\.nlm\.nih\.gov/\d+/?\)",
    re.IGNORECASE,
)

# Bracketed or parenthesized citation groups:
# [PMID:12345678], [PMID 12345678], [PMID:123, PMID:456], [PMID:123, 456],
# (PMID: 12345678), (PMIDs: 12345678, 87654321), [[PMID:12345678]]
_PMID_LIST_INNER = r"PMIDs?(?:\s*:\s*|\s+)\d+(?:\s*[,;]\s*(?:PMIDs?(?:\s*:\s*|\s+))?\d+)*"
_BRACKET_CITATION_GROUP_RE = re.compile(
    rf"\[+\s*{_PMID_LIST_INNER}\s*\]+",
    re.IGNORECASE,
)
_PAREN_CITATION_GROUP_RE = re.compile(
    rf"\(\s*{_PMID_LIST_INNER}\s*\)",
    re.IGNORECASE,
)
_BARE_PMID_RE = re.compile(r"\bPMIDs?:\s*(\d+)\b|\bPMID\s+(\d{5,})\b", re.IGNORECASE)
_WHO_CITATION_RE = re.compile(r"\[WHO:\s*([^\]]+?)\s*\]", re.IGNORECASE)

# Leading citation group(s) at the start of a split segment (caused by citations placed
# after sentence-ending punctuation, e.g. "Sentence one. [PMID:123] Sentence two.").
_LEADING_CITATION_RE = re.compile(
    rf"^(?:(?:\[+\s*(?:{_PMID_LIST_INNER}|WHO:\s*[^\]]+?)\s*\]+)"
    rf"|(?:\(\s*{_PMID_LIST_INNER}\s*\)))+",
    re.IGNORECASE,
)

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
_SENTENCE_BOUNDARY_RE = re.compile(r"([.!?][*_\"')\]]*)\s+(?=[A-Z0-9\[(*_\"'])")

_DISCLAIMER_PATTERNS = (
    re.compile(r"^for education(?:al)?(?: purposes)? only[.!]?$", re.IGNORECASE),
    re.compile(r"^this is not medical advice[.!]?$", re.IGNORECASE),
    re.compile(r"\bnot a substitute for professional medical advice\b", re.IGNORECASE),
    re.compile(
        r"^(?:always\s+)?consult\s+(?:a|your)\s+"
        r"(?:doctor|physician|pharmacist|healthcare\s+provider)"
        r"(?:\s+(?:before\s+making\s+(?:any\s+)?changes|for\s+(?:personalized\s+)?"
        r"(?:medical\s+)?(?:advice|guidance)|if\s+you\s+have\s+questions))?[.!]?$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^for medical emergencies,\s+please contact your healthcare provider"
        r"(?:\s+immediately)?[.!]?$",
        re.IGNORECASE,
    ),
)

_ABSTENTION_PATTERNS = (
    re.compile(
        r"\bnot\s+(?:detailed|covered|specified|addressed|reported|mentioned)\s+in\s+the\s+"
        r"(?:provided|supplied)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bno\s+matching\s+literature\s+was\s+retrieved\b", re.IGNORECASE),
    re.compile(
        r"\b(?:provided|supplied)\s+(?:context|evidence|abstracts?|text)\s+does\s+not\s+"
        r"(?:cover|specify|mention|include|provide|contain|address)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\binsufficient\s+evidence\s+in\s+the\s+(?:provided|supplied)\b", re.IGNORECASE),
    re.compile(r"\bno\s+evidence\s+in\s+the\s+(?:provided|supplied)\b", re.IGNORECASE),
)

# If an abstention phrase is followed by a contrastive clinical clause ("...not detailed
# in the provided text, but double the warfarin dose"), treat the sentence as a claim.
_CONTRASTIVE_CONTINUATION_RE = re.compile(
    r"[,;]\s*(?:but|however|instead|yet|although)\s+\S+",
    re.IGNORECASE,
)

# Short standalone label lines such as "Monitoring parameters:"
_SECTION_LABEL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9\s/&'-]{0,55}:$")


@dataclass(frozen=True)
class ParsedSentence:
    """One extracted sentence from an answer."""

    raw: str
    claim_text: str
    pmids: Tuple[str, ...]
    who_citations: Tuple[str, ...] = ()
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

    for pattern in (_BRACKET_CITATION_GROUP_RE, _PAREN_CITATION_GROUP_RE):
        for group_match in pattern.finditer(normalized):
            for digits in re.findall(r"\d+", group_match.group(0)):
                if digits not in seen:
                    seen.add(digits)
                    pmids.append(digits)

    for bare_match in _BARE_PMID_RE.finditer(normalized):
        digits = bare_match.group(1) or bare_match.group(2)
        if digits and digits not in seen:
            seen.add(digits)
            pmids.append(digits)

    return pmids


def extract_who_citations(text: str) -> List[str]:
    """Extract unique [WHO: ...] guideline citations from a sentence."""
    citations: List[str] = []
    seen = set()
    for match in _WHO_CITATION_RE.finditer(text):
        label = " ".join(match.group(1).split())
        key = label.lower()
        if label and key not in seen:
            seen.add(key)
            citations.append(label)
    return citations


def strip_citations(text: str) -> str:
    """Remove citation brackets/parentheses and markdown wrappers from a sentence."""
    cleaned = _MARKDOWN_PMID_LINK_RE.sub("", text)
    cleaned = _BRACKET_CITATION_GROUP_RE.sub("", cleaned)
    cleaned = _PAREN_CITATION_GROUP_RE.sub("", cleaned)
    cleaned = _BARE_PMID_RE.sub("", cleaned)
    cleaned = _WHO_CITATION_RE.sub("", cleaned)
    cleaned = _MARKDOWN_LINK_RE.sub(r"\1", cleaned)
    cleaned = _BOLD_ITALIC_RE.sub("", cleaned)
    cleaned = re.sub(r"\(\s*\)", "", cleaned)
    cleaned = re.sub(r"\[\s*\]", "", cleaned)
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    return " ".join(cleaned.split()).strip()


def _attach_post_period_citations(parts: List[str]) -> List[str]:
    """Keep citations placed after sentence-ending punctuation glued to the prior sentence."""
    merged: List[str] = []
    for part in parts:
        candidate = part.strip()
        if not candidate:
            continue
        if merged:
            normalized_prefix = _MARKDOWN_PMID_LINK_RE.sub(r"[\1]", candidate)
            lead_match = _LEADING_CITATION_RE.match(normalized_prefix)
            if lead_match:
                # Re-match against original candidate to preserve raw markdown links.
                raw_lead = _extract_leading_citation_span(candidate)
                if raw_lead:
                    merged[-1] = f"{merged[-1]} {raw_lead}".strip()
                    remainder = candidate[len(raw_lead) :].lstrip(" \t")
                    if remainder:
                        merged.append(remainder)
                    continue
        merged.append(candidate)
    return merged


def _extract_leading_citation_span(text: str) -> str:
    """Extract one or more leading citation tokens from the start of text."""
    pos = 0
    length = len(text)
    while pos < length:
        while pos < length and text[pos].isspace():
            pos += 1
        sub = text[pos:]
        # Match markdown-linked PMID wrapped in outer brackets: [[PMID:123](url)]
        linked_outer = re.match(
            r"^\[\[\s*PMIDs?[:\s]+\d+\s*\]\(https?://pubmed\.ncbi\.nlm\.nih\.gov/\d+/?\)\]",
            sub,
            re.IGNORECASE,
        )
        if linked_outer:
            pos += linked_outer.end()
            continue
        linked = _MARKDOWN_PMID_LINK_RE.match(sub)
        if linked:
            pos += linked.end()
            continue
        lead = _LEADING_CITATION_RE.match(sub)
        if lead:
            pos += lead.end()
            continue
        break
    return text[:pos].strip()


def _split_block_into_sentences(block: str) -> List[str]:
    """Split a paragraph or list item into sentences without breaking abbreviations or citations."""
    protected = _DECIMAL_RE.sub(r"\1<DOT>\2", block)
    protected = _ABBREV_RE.sub(lambda m: m.group(0).replace(".", "<DOT>"), protected)
    tokens = _SENTENCE_BOUNDARY_RE.split(protected)
    raw_parts: List[str] = []
    idx = 0
    while idx < len(tokens):
        segment = tokens[idx]
        if idx + 1 < len(tokens):
            segment += tokens[idx + 1]
            idx += 2
        else:
            idx += 1
        restored = segment.replace("<DOT>", ".").strip()
        if restored:
            raw_parts.append(restored)
    return _attach_post_period_citations(raw_parts)


def _is_disclaimer(text: str) -> bool:
    return any(pattern.search(text) for pattern in _DISCLAIMER_PATTERNS)


def _is_abstention(text: str) -> bool:
    if not any(pattern.search(text) for pattern in _ABSTENTION_PATTERNS):
        return False
    return _CONTRASTIVE_CONTINUATION_RE.search(text) is None


def _is_structural_or_trivial(claim_text: str) -> bool:
    stripped = claim_text.strip()
    if not stripped:
        return True
    if _SECTION_LABEL_RE.match(stripped):
        return True
    words = re.findall(r"[A-Za-z0-9]+", stripped)
    return len(words) < 2


def _is_table_row(line: str) -> bool:
    return line.startswith("|") and line.endswith("|") and line.count("|") >= 2


def parse_answer(answer: str) -> ParsedAnswer:
    """Parse a markdown advice answer into claim sentences and abstention sentences."""
    claims: List[ParsedSentence] = []
    abstentions: List[ParsedSentence] = []

    blocks: List[str] = []
    active_lines: List[str] = []

    def _flush_active() -> None:
        if active_lines:
            blocks.append(" ".join(active_lines))
            active_lines.clear()

    raw_lines = answer.splitlines()
    for idx, raw_line in enumerate(raw_lines):
        line = raw_line.strip()
        if not line:
            _flush_active()
            continue
        if (
            _HEADING_RE.match(line)
            or _TABLE_DIVIDER_RE.match(line)
            or _HORIZONTAL_RULE_RE.match(line)
        ):
            _flush_active()
            continue

        # Markdown table row: skip header rows immediately preceding a table divider,
        # and treat body cells individually.
        if _is_table_row(line):
            _flush_active()
            next_line = raw_lines[idx + 1].strip() if idx + 1 < len(raw_lines) else ""
            if _TABLE_DIVIDER_RE.match(next_line):
                continue
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            for cell in cells:
                if cell:
                    blocks.append(cell)
            continue

        if _LIST_PREFIX_RE.match(line):
            _flush_active()
            item = _LIST_PREFIX_RE.sub("", line).strip()
            if item:
                active_lines.append(item)
            continue

        # Continuation line: appends to current paragraph or wrapped list item.
        active_lines.append(line)

    _flush_active()

    for block in blocks:
        for sentence in _split_block_into_sentences(block):
            pmids = tuple(extract_pmids(sentence))
            who_citations = tuple(extract_who_citations(sentence))
            has_citation = bool(pmids or who_citations)
            claim_text = strip_citations(sentence)

            if not has_citation and _is_structural_or_trivial(claim_text):
                continue
            if not has_citation and _is_disclaimer(claim_text):
                continue

            is_abstention = (not has_citation) and _is_abstention(claim_text)
            parsed = ParsedSentence(
                raw=sentence,
                claim_text=claim_text,
                pmids=pmids,
                who_citations=who_citations,
                is_abstention=is_abstention,
            )
            if is_abstention:
                abstentions.append(parsed)
            else:
                claims.append(parsed)

    return ParsedAnswer(claims=claims, abstentions=abstentions)
