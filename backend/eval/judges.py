"""Citation-support judges (offline lexical, manual gold-label, and mockable LLM)."""

import json
import re
from typing import Any, Callable, List, Optional, Protocol, Set, Tuple

from eval.schemas import EvalCase, JudgeVerdict

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

_STOPWORDS: Set[str] = {
    "a",
    "about",
    "above",
    "across",
    "after",
    "again",
    "against",
    "all",
    "also",
    "although",
    "among",
    "an",
    "and",
    "any",
    "are",
    "as",
    "at",
    "be",
    "because",
    "been",
    "before",
    "being",
    "between",
    "both",
    "but",
    "by",
    "can",
    "could",
    "despite",
    "did",
    "do",
    "does",
    "during",
    "each",
    "et",
    "al",
    "even",
    "for",
    "from",
    "had",
    "has",
    "have",
    "having",
    "here",
    "however",
    "if",
    "in",
    "including",
    "into",
    "is",
    "it",
    "its",
    "may",
    "might",
    "more",
    "most",
    "must",
    "no",
    "nor",
    "not",
    "of",
    "on",
    "only",
    "or",
    "other",
    "our",
    "out",
    "over",
    "per",
    "should",
    "since",
    "so",
    "some",
    "still",
    "such",
    "than",
    "that",
    "the",
    "their",
    "them",
    "then",
    "there",
    "therefore",
    "these",
    "they",
    "this",
    "those",
    "through",
    "to",
    "under",
    "until",
    "up",
    "upon",
    "very",
    "vs",
    "versus",
    "was",
    "we",
    "well",
    "were",
    "what",
    "when",
    "where",
    "whereas",
    "whether",
    "which",
    "while",
    "who",
    "whom",
    "will",
    "with",
    "within",
    "without",
    "would",
}


class CitationJudge(Protocol):
    """Protocol implemented by all citation-support judges."""

    name: str

    def judge(
        self,
        claim_text: str,
        pmid: str,
        abstract: str,
        title: str = "",
        *,
        case: Optional[EvalCase] = None,
        raw_sentence: str = "",
    ) -> JudgeVerdict:
        """Judge whether the cited article supports the claim sentence."""
        ...


def _light_stem(token: str) -> str:
    """Apply conservative suffix normalization for clinical English tokens."""
    if len(token) <= 3 or token.isdigit():
        return token
    if token.endswith("ies") and len(token) > 5:
        return token[:-3] + "y"
    if token.endswith("ing") and len(token) > 6:
        return token[:-3]
    if token.endswith("ed") and len(token) > 5:
        return token[:-2]
    if token.endswith("es") and len(token) > 5:
        return token[:-2]
    if token.endswith("s") and not token.endswith("ss") and len(token) > 4:
        return token[:-1]
    return token


def _extract_content_tokens(text: str) -> List[str]:
    """Tokenize text into normalized content tokens while preserving compound parts."""
    tokens: List[str] = []
    for raw in _TOKEN_RE.findall(text.lower()):
        if "-" in raw:
            parts = [part for part in raw.split("-") if part and part not in _STOPWORDS]
            joined = "".join(raw.split("-"))
            if joined and joined not in _STOPWORDS:
                tokens.append(joined)
            tokens.extend(parts)
        elif raw not in _STOPWORDS:
            tokens.append(raw)
    return tokens


def _build_evidence_vocab(title: str, abstract: str) -> Tuple[Set[str], Set[str], Set[str]]:
    """Build normalized exact, stemmed, and joined-bigram sets from evidence text."""
    raw_tokens = _extract_content_tokens(f"{title} {abstract}")
    exact = set(raw_tokens)
    stemmed = {_light_stem(tok) for tok in raw_tokens}

    # Preprocessed PubMed abstracts sometimes concatenate adjacent terms (e.g. fixeddose).
    bigrams: Set[str] = set()
    for first, second in zip(raw_tokens, raw_tokens[1:]):
        bigrams.add(first + second)

    # Also keep normalized numeric strings without punctuation (e.g. "0.54" -> "054").
    for digits in re.findall(r"\d+(?:\.\d+)?", f"{title} {abstract}"):
        exact.add(digits.replace(".", ""))

    return exact, stemmed, bigrams


def _token_matches_evidence(
    token: str,
    exact: Set[str],
    stemmed: Set[str],
    bigrams: Set[str],
) -> bool:
    """Check whether a normalized claim token is grounded in the evidence vocabulary."""
    stem = _light_stem(token)
    if token in exact or stem in stemmed or token in bigrams:
        return True
    if token.replace(".", "") in exact:
        return True
    if len(stem) >= 6:
        prefix = stem[:6]
        if any(ev.startswith(prefix) for ev in stemmed if len(ev) >= 6):
            return True
    return False


class LexicalOverlapJudge:
    """Deterministic offline judge scoring token grounding against title + abstract."""

    name = "lexical"

    def __init__(self, min_overlap: float = 0.35, min_matched_tokens: int = 2) -> None:
        if not 0.0 <= min_overlap <= 1.0:
            raise ValueError("min_overlap must be between 0.0 and 1.0")
        if min_matched_tokens < 1:
            raise ValueError("min_matched_tokens must be at least 1")
        self.min_overlap = min_overlap
        self.min_matched_tokens = min_matched_tokens

    def judge(
        self,
        claim_text: str,
        pmid: str,
        abstract: str,
        title: str = "",
        *,
        case: Optional[EvalCase] = None,
        raw_sentence: str = "",
    ) -> JudgeVerdict:
        if not (title.strip() or abstract.strip()):
            return JudgeVerdict(
                supported=False,
                score=0.0,
                rationale=f"PMID:{pmid} has no title or abstract text in the corpus.",
            )

        # Deduplicate while preserving order; treat hyphenated words as one claim unit.
        claim_units: List[str] = []
        seen: Set[str] = set()
        for raw in _TOKEN_RE.findall(claim_text.lower()):
            if raw in _STOPWORDS:
                continue
            if raw not in seen:
                seen.add(raw)
                claim_units.append(raw)

        if not claim_units:
            return JudgeVerdict(
                supported=False,
                score=0.0,
                rationale="Claim contains no content tokens to verify.",
            )

        exact, stemmed, bigrams = _build_evidence_vocab(title, abstract)

        matched: List[str] = []
        for unit in claim_units:
            if "-" in unit:
                joined = unit.replace("-", "")
                parts = [p for p in unit.split("-") if p and p not in _STOPWORDS]
                if _token_matches_evidence(joined, exact, stemmed, bigrams) or (
                    parts
                    and all(_token_matches_evidence(p, exact, stemmed, bigrams) for p in parts)
                ):
                    matched.append(unit)
            elif _token_matches_evidence(unit, exact, stemmed, bigrams):
                matched.append(unit)

        overlap = len(matched) / len(claim_units)
        required_matches = min(self.min_matched_tokens, len(claim_units))
        supported = overlap >= self.min_overlap and len(matched) >= required_matches
        comparator = ">=" if supported else "<"
        rationale = (
            f"{len(matched)}/{len(claim_units)} content tokens grounded "
            f"({overlap:.2f} {comparator} {self.min_overlap:.2f})"
        )
        return JudgeVerdict(supported=supported, score=round(overlap, 4), rationale=rationale)


def find_expected_label(
    case: Optional[EvalCase], pmid: str, sentence: str, claim_text: str
) -> Optional[bool]:
    """Look up a curated manual support label for (sentence, pmid) if present."""
    if case is None or not case.expected_labels:
        return None
    haystacks = (sentence.lower(), claim_text.lower())
    for label in case.expected_labels:
        if label.pmid != pmid:
            continue
        needle = label.sentence_contains.lower()
        if any(needle in text for text in haystacks):
            return label.supported
    return None


class ManualLabelJudge:
    """Judge that scores citations directly from curated manual ground-truth labels."""

    name = "manual"

    def judge(
        self,
        claim_text: str,
        pmid: str,
        abstract: str,
        title: str = "",
        *,
        case: Optional[EvalCase] = None,
        raw_sentence: str = "",
    ) -> JudgeVerdict:
        expected = find_expected_label(case, pmid, raw_sentence, claim_text)
        if expected is None:
            case_id = case.case_id if case else "<unknown>"
            raise ValueError(
                f"No manual label found for case '{case_id}', PMID:{pmid}, "
                f"sentence: {raw_sentence!r}"
            )
        return JudgeVerdict(
            supported=expected,
            score=1.0 if expected else 0.0,
            rationale=(
                "Curated manual label: supported"
                if expected
                else "Curated manual label: unsupported"
            ),
        )


_LLM_JUDGE_SYSTEM_PROMPT = (
    "You are a strict clinical citation verifier. Given a claim sentence and a cited "
    "PubMed article title and abstract, decide whether the article directly supports "
    "the claim. Respond ONLY with a compact JSON object containing keys "
    '"supported" (boolean), "score" (number 0.0 to 1.0), and "rationale" (short string).'
)


class LLMJudge:
    """Optional judge backed by any sync LLM generation callable (mockable offline)."""

    name = "llm"

    def __init__(self, generate_fn: Optional[Callable[[str, str], str]] = None) -> None:
        self._generate_fn = generate_fn

    def preflight(self) -> None:
        """Fail fast before evaluation when using the live LLM client without a key."""
        if self._generate_fn is not None:
            return
        from src.services.llm_client import get_llm_client

        client = get_llm_client()
        if not client.is_available:
            raise RuntimeError(
                "LLM judge requested, but no LLM API key is configured. "
                "Set GROQ_API_KEY (or LLM_API_KEY) or use --judge lexical / --judge manual."
            )

    def _default_generate(self, system_prompt: str, user_prompt: str) -> str:
        from src.services.llm_client import get_llm_client

        client = get_llm_client()
        if not client.is_available:
            raise RuntimeError(
                "LLM judge requested, but no LLM API key is configured. "
                "Set GROQ_API_KEY (or LLM_API_KEY) or use --judge lexical / --judge manual."
            )
        generation = client.generate_sync(system_prompt, user_prompt)
        if not generation.from_llm:
            raise RuntimeError("LLM judge call failed and returned fallback output.")
        return generation.text

    def judge(
        self,
        claim_text: str,
        pmid: str,
        abstract: str,
        title: str = "",
        *,
        case: Optional[EvalCase] = None,
        raw_sentence: str = "",
    ) -> JudgeVerdict:
        user_prompt = (
            f"Claim sentence:\n{claim_text}\n\n"
            f"Cited article [PMID:{pmid}]:\n"
            f"Title: {title}\n"
            f"Abstract: {abstract}"
        )
        generator = self._generate_fn or self._default_generate
        try:
            raw_output = generator(_LLM_JUDGE_SYSTEM_PROMPT, user_prompt)
            payload = self._parse_response(raw_output)
        except Exception as exc:
            return JudgeVerdict(
                supported=False,
                score=0.0,
                rationale=f"LLM judge error: {type(exc).__name__}: {exc}",
                error=True,
            )

        supported = bool(payload["supported"])
        raw_score = float(payload.get("score", 1.0 if supported else 0.0))
        score = min(1.0, max(0.0, raw_score))
        rationale = str(payload.get("rationale", "")).strip() or "LLM judge verdict"
        return JudgeVerdict(supported=supported, score=round(score, 4), rationale=rationale)

    @staticmethod
    def _parse_response(raw_output: str) -> dict[str, Any]:
        cleaned = _CODE_FENCE_RE.sub("", raw_output.strip()).strip()
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end < start:
            raise ValueError("Response did not contain a JSON object")
        parsed = json.loads(cleaned[start : end + 1])
        if not isinstance(parsed, dict) or "supported" not in parsed:
            raise ValueError("JSON object must contain a boolean 'supported' field")
        if not isinstance(parsed["supported"], bool):
            raise ValueError("'supported' field must be a boolean")
        return parsed
