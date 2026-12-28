"""Markdown answer splitting and PMID / WHO citation extraction."""

import re
from dataclasses import dataclass, field
from typing import List, Tuple

_MARKDOWN_PMID_LINK_RE = re.compile(
    r"\[\s*(PMIDs?[:\s]+\d+)\s*\]\(https?://pubmed\.ncbi\.nlm\.nih\.gov/\d+/?\)",
    re.IGNORECASE,
)
_PMID_LIST_INNER = r"PMIDs?(?:\s*:\s*|\s+)\d+(?:\s*[,;]\s*(?:PMIDs?(?:\s*:\s*|\s+))?\d+)*"
_BRACKET_CITATION_GROUP_RE = re.compile(rf"\[+\s*{_PMID_LIST_INNER}\s*\]+", re.IGNORECASE)
_PAREN_CITATION_GROUP_RE = re.compile(rf"\(\s*{_PMID_LIST_INNER}\s*\)", re.IGNORECASE)
_BARE_PMID_RE = re.compile(r"\bPMIDs?:\s*(\d+)\b|\bPMID\s+(\d{5,})\b", re.IGNORECASE)
_WHO_CITATION_RE = re.compile(r"\[WHO:\s*([^\]]+?)\s*\]", re.IGNORECASE)

_SINGLE_LEADING_CITATION_RE = re.compile(
    r"^(?:"
    r"\[\[\s*PMIDs?[:\s]+\d+\s*\]\(https?://pubmed\.ncbi\.nlm\.nih\.gov/\d+/?\)\]"
    r"|\[\s*PMIDs?[:\s]+\d+\s*\]\(https?://pubmed\.ncbi\.nlm\.nih\.gov/\d+/?\)"
    rf"|\[+\s*(?:{_PMID_LIST_INNER}|WHO:\s*[^\]]+?)\s*\]+"
    rf"|\(\s*{_PMID_LIST_INNER}\s*\)"
    r")",
    re.IGNORECASE,
)

_HEADING_RE = re.compile(r"^\s*#{1,6}\s+")
_TABLE_DIVIDER_RE = re.compile(r"^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*$")
_HORIZONTAL_RULE_RE = re.compile(r"^\s*(?:[-*_]\s*){3,}$")
_LIST_PREFIX_RE = re.compile(r"^\s*(?:[-*•]+|\d+[.)])\s+")
_MARKDOWN_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?://[^)]+)\)")
_BOLD_ITALIC_RE = re.compile(r"(\*\*|__|\*|_|`)")

_ABBREV_RE = re.compile(
    r"\b(?:e\.g|i\.e|vs|Dr|Mr|Mrs|Ms|Prof|Fig|No|St|approx|etc)\.",
    re.IGNORECASE,
)
_DECIMAL_RE = re.compile(r"(\d)\.(\d)")
_SENTENCE_BOUNDARY_RE = re.compile(r"([.!?][*_\"')\]]*)\s+(?=[A-Z0-9\[(*_\"'])")
_SECTION_LABEL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9\s/&'-]{0,55}:$")

_DISCLAIMER_PATTERNS = (
    re.compile(r"^for education(?:al)?(?: purposes)? only[.!]?$", re.IGNORECASE),
    re.compile(r"^this is not medical advice[.!]?$", re.IGNORECASE),
    re.compile(
        r"^(?:this\s+(?:information|guidance|advice|tool|response)\s+is\s+)?"
        r"not a substitute for professional medical advice[.!]?$",
        re.IGNORECASE,
    ),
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
        r"\b(?:provided|supplied)\s+(?:context|evidence|abstracts?|text)\s+(?:does|do)\s+not\s+"
        r"(?:cover|specify|mention|include|provide|contain|address)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\binsufficient\s+evidence\s+in\s+the\s+(?:provided|supplied)\b", re.IGNORECASE),
    re.compile(r"\bno\s+evidence\s+in\s+the\s+(?:provided|supplied)\b", re.IGNORECASE),
)

_CONTRASTIVE_CONTINUATION_RE = re.compile(
    r"^\s*(?:although|while|though)\b"
    r"|[,;]\s*(?:but|however|instead|yet|although|so|while)\s+\S+"
    r"|[,;]\s*and\s+(?:you\s+should|patients?\s+should|"
    r"take|stop|avoid|double|start|monitor|use|give|administer)\b"
    r"|\s+(?:—|--)\s+\S+",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ParsedSentence:
    raw: str
    claim_text: str
    pmids: Tuple[str, ...]
    who_citations: Tuple[str, ...] = ()
    is_abstention: bool = False


@dataclass(frozen=True)
class ParsedAnswer:
    claims: List[ParsedSentence] = field(default_factory=list)
    abstentions: List[ParsedSentence] = field(default_factory=list)


def extract_pmids(text: str) -> List[str]:
    """Extract unique PMIDs from a sentence while preserving order."""
    normalized = _MARKDOWN_PMID_LINK_RE.sub(r"[\1]", text)
    found: List[str] = []
    for pattern in (_BRACKET_CITATION_GROUP_RE, _PAREN_CITATION_GROUP_RE):
        for match in pattern.finditer(normalized):
            found.extend(re.findall(r"\d+", match.group(0)))
    for match in _BARE_PMID_RE.finditer(normalized):
        digits = match.group(1) or match.group(2)
        if digits:
            found.append(digits)
    return list(dict.fromkeys(found))


def extract_who_citations(text: str) -> List[str]:
    """Extract unique ``[WHO: ...]`` guideline citations from a sentence."""
    citations: List[str] = []
    seen = set()
    for match in _WHO_CITATION_RE.finditer(text):
        label = " ".join(match.group(1).split())
        if label and label.lower() not in seen:
            seen.add(label.lower())
            citations.append(label)
    return citations


def strip_citations(text: str) -> str:
    """Remove citation tokens and markdown formatting wrappers from a sentence."""
    cleaned = _MARKDOWN_PMID_LINK_RE.sub("", text)
    for pattern in (
        _BRACKET_CITATION_GROUP_RE,
        _PAREN_CITATION_GROUP_RE,
        _BARE_PMID_RE,
        _WHO_CITATION_RE,
    ):
        cleaned = pattern.sub("", cleaned)
    cleaned = _MARKDOWN_LINK_RE.sub(r"\1", cleaned)
    cleaned = _BOLD_ITALIC_RE.sub("", cleaned)
    cleaned = re.sub(r"\(\s*\)", "", cleaned)
    cleaned = re.sub(r"\[\s*\]", "", cleaned)
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    return " ".join(cleaned.split()).strip()


def _extract_leading_citation_span(text: str) -> str:
    """Extract one or more leading citation tokens (optionally comma/semicolon separated)."""
    pos = 0
    matched_any = False
    while pos < len(text):
        scan = pos
        separators = " \t,;" if matched_any else " \t\r\n"
        while scan < len(text) and text[scan] in separators:
            scan += 1
        match = _SINGLE_LEADING_CITATION_RE.match(text[scan:])
        if not match:
            break
        pos = scan + match.end()
        matched_any = True
    return text[:pos].strip() if matched_any else ""


def _split_block_into_sentences(block: str) -> List[str]:
    """Split a paragraph or list item into sentences, keeping post-period citations attached."""
    protected = _DECIMAL_RE.sub(r"\1<DOT>\2", block)
    protected = _ABBREV_RE.sub(lambda m: m.group(0).replace(".", "<DOT>"), protected)
    tokens = _SENTENCE_BOUNDARY_RE.split(protected)

    parts: List[str] = []
    for idx in range(0, len(tokens), 2):
        segment = tokens[idx] + (tokens[idx + 1] if idx + 1 < len(tokens) else "")
        restored = segment.replace("<DOT>", ".").strip()
        if restored:
            parts.append(restored)

    merged: List[str] = []
    for part in parts:
        if merged:
            raw_lead = _extract_leading_citation_span(part)
            if raw_lead:
                remainder = part[len(raw_lead) :].lstrip(" \t,;")
                if not remainder or not remainder[0].islower():
                    merged[-1] = f"{merged[-1]} {raw_lead}".strip()
                    if remainder:
                        merged.append(remainder)
                    continue
        merged.append(part)
    return merged


def _is_abstention(text: str) -> bool:
    return (
        any(p.search(text) for p in _ABSTENTION_PATTERNS)
        and _CONTRASTIVE_CONTINUATION_RE.search(text) is None
    )


def _is_structural_or_trivial(text: str) -> bool:
    return (
        not text
        or bool(_SECTION_LABEL_RE.match(text))
        or len(re.findall(r"[A-Za-z0-9]+", text)) < 2
    )


def _extract_blocks(answer: str) -> List[str]:
    blocks: List[str] = []
    active: List[str] = []

    def _flush() -> None:
        if active:
            blocks.append(" ".join(active))
            active.clear()

    raw_lines = answer.splitlines()
    for idx, raw_line in enumerate(raw_lines):
        line = raw_line.strip()
        if not line or _TABLE_DIVIDER_RE.match(line) or _HORIZONTAL_RULE_RE.match(line):
            _flush()
            continue

        if _HEADING_RE.match(line):
            _flush()
            heading = _HEADING_RE.sub("", line).strip()
            if heading and (extract_pmids(heading) or extract_who_citations(heading)):
                blocks.append(heading)
            continue

        if line.startswith("|") and line.endswith("|") and line.count("|") >= 2:
            _flush()
            next_line = raw_lines[idx + 1].strip() if idx + 1 < len(raw_lines) else ""
            if _TABLE_DIVIDER_RE.match(next_line):
                continue
            row_blocks: List[str] = []
            for cell in (c.strip() for c in line.strip("|").split("|")):
                if not cell:
                    continue
                is_cit_only = bool(
                    (extract_pmids(cell) or extract_who_citations(cell))
                    and not strip_citations(cell)
                )
                if is_cit_only and row_blocks:
                    row_blocks[-1] = f"{row_blocks[-1]} {cell}".strip()
                else:
                    row_blocks.append(cell)
            blocks.extend(row_blocks)
            continue

        if _LIST_PREFIX_RE.match(line):
            _flush()
            item = _LIST_PREFIX_RE.sub("", line).strip()
            if item:
                active.append(item)
            continue

        active.append(line)

    _flush()
    return blocks


def parse_answer(answer: str) -> ParsedAnswer:
    """Parse a markdown advice answer into claim sentences and abstention sentences."""
    claims: List[ParsedSentence] = []
    abstentions: List[ParsedSentence] = []

    for block in _extract_blocks(answer):
        for sentence in _split_block_into_sentences(block):
            pmids = tuple(extract_pmids(sentence))
            who_citations = tuple(extract_who_citations(sentence))
            has_citation = bool(pmids or who_citations)
            claim_text = strip_citations(sentence)

            if not has_citation and (
                _is_structural_or_trivial(claim_text)
                or any(p.search(claim_text) for p in _DISCLAIMER_PATTERNS)
            ):
                continue

            if has_citation and not claim_text and claims:
                prev = claims[-1]
                claims[-1] = ParsedSentence(
                    raw=f"{prev.raw} {sentence}".strip(),
                    claim_text=prev.claim_text,
                    pmids=tuple(dict.fromkeys((*prev.pmids, *pmids))),
                    who_citations=tuple(dict.fromkeys((*prev.who_citations, *who_citations))),
                    is_abstention=False,
                )
                continue

            is_abstention = (not has_citation) and _is_abstention(claim_text)
            parsed = ParsedSentence(
                raw=sentence,
                claim_text=claim_text,
                pmids=pmids,
                who_citations=who_citations,
                is_abstention=is_abstention,
            )
            (abstentions if is_abstention else claims).append(parsed)

    return ParsedAnswer(claims=claims, abstentions=abstentions)
