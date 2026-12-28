"""Citation-support judges: offline lexical overlap, curated manual labels, and mockable LLM."""

import json
import re
from typing import Any, Callable, FrozenSet, List, Optional, Protocol, Set, Tuple

from eval.schemas import EvalCase, JudgeVerdict

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

_STOPWORDS: FrozenSet[str] = frozenset("""
    a about above across after again against all also although among an and any are as at be
    because been before being between both but by can could despite did do does during each et al
    even for from had has have having here however if in including into is it its may might more
    most must no nor not of on only or other our out over per should since so some still such than
    that the their them then there therefore these they this those through to under until up upon
    very vs versus was we well were what when where whereas whether which while who whom will with
    within without would
    """.split())

_LLM_JUDGE_SYSTEM_PROMPT = (
    "You are a strict clinical citation verifier. Given a claim sentence and a cited "
    "PubMed article title and abstract, decide whether the article directly supports "
    "the claim. Respond ONLY with a compact JSON object containing keys "
    '"supported" (boolean), "score" (number 0.0 to 1.0), and "rationale" (short string).'
)


class CitationJudge(Protocol):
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
    ) -> JudgeVerdict: ...


def _light_stem(token: str) -> str:
    if len(token) <= 3 or token.isdigit():
        return token
    for suffix, min_len, replacement in (
        ("ies", 6, "y"),
        ("ing", 7, ""),
        ("ed", 6, ""),
        ("es", 6, ""),
    ):
        if token.endswith(suffix) and len(token) >= min_len:
            return token[: -len(suffix)] + replacement
    if token.endswith("s") and not token.endswith("ss") and len(token) > 4:
        return token[:-1]
    return token


def _extract_content_tokens(text: str) -> List[str]:
    tokens: List[str] = []
    for raw in _TOKEN_RE.findall(text.lower()):
        if "-" in raw:
            joined = raw.replace("-", "")
            if joined and joined not in _STOPWORDS:
                tokens.append(joined)
            tokens.extend(part for part in raw.split("-") if part and part not in _STOPWORDS)
        elif raw not in _STOPWORDS:
            tokens.append(raw)
    return tokens


def _build_evidence_vocab(title: str, abstract: str) -> Tuple[Set[str], Set[str], Set[str]]:
    text = f"{title} {abstract}"
    raw_tokens = _extract_content_tokens(text)
    exact = set(raw_tokens)
    stemmed = {_light_stem(tok) for tok in raw_tokens}
    bigrams = {first + second for first, second in zip(raw_tokens, raw_tokens[1:])}
    for digits in re.findall(r"\d+(?:\.\d+)?", text):
        exact.add(digits.replace(".", ""))
    return exact, stemmed, bigrams


def _token_matches_evidence(
    token: str, exact: Set[str], stemmed: Set[str], bigrams: Set[str]
) -> bool:
    stem = _light_stem(token)
    if token in exact or stem in stemmed or token in bigrams or token.replace(".", "") in exact:
        return True
    if len(stem) >= 6:
        prefix = stem[:6]
        return any(ev.startswith(prefix) for ev in stemmed if len(ev) >= 6)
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

        claim_units = list(
            dict.fromkeys(t for t in _TOKEN_RE.findall(claim_text.lower()) if t not in _STOPWORDS)
        )
        if not claim_units:
            return JudgeVerdict(
                supported=False, score=0.0, rationale="Claim contains no content tokens to verify."
            )

        vocab = _build_evidence_vocab(title, abstract)
        matched = 0
        for unit in claim_units:
            if "-" in unit:
                parts = [p for p in unit.split("-") if p and p not in _STOPWORDS]
                if _token_matches_evidence(unit.replace("-", ""), *vocab) or (
                    parts and all(_token_matches_evidence(p, *vocab) for p in parts)
                ):
                    matched += 1
            elif _token_matches_evidence(unit, *vocab):
                matched += 1

        overlap = matched / len(claim_units)
        supported = overlap >= self.min_overlap and matched >= min(
            self.min_matched_tokens, len(claim_units)
        )
        cmp = ">=" if supported else "<"
        rationale = (
            f"{matched}/{len(claim_units)} content tokens grounded "
            f"({overlap:.2f} {cmp} {self.min_overlap:.2f})"
        )
        return JudgeVerdict(supported=supported, score=round(overlap, 4), rationale=rationale)


def find_expected_label(
    case: Optional[EvalCase], pmid: str, sentence: str, claim_text: str
) -> Optional[bool]:
    """Look up a curated ground-truth support label for ``(sentence, pmid)`` if present."""
    if case is None or not case.expected_labels:
        return None
    haystacks = (sentence.lower(), claim_text.lower())
    for label in case.expected_labels:
        if label.pmid == pmid and any(label.sentence_contains.lower() in h for h in haystacks):
            return label.supported
    return None


class ManualLabelJudge:
    """Scores citations directly from curated ground-truth labels in ``cases.json``."""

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
            rationale=f"Curated manual label: {'supported' if expected else 'unsupported'}",
        )


class LLMJudge:
    """Optional judge backed by any sync LLM generation callable (mockable offline)."""

    name = "llm"

    def __init__(self, generate_fn: Optional[Callable[[str, str], str]] = None) -> None:
        self._generate_fn = generate_fn

    @staticmethod
    def _require_llm_client() -> Any:
        from src.services.llm_client import get_llm_client

        client = get_llm_client()
        if not client.is_available:
            raise RuntimeError(
                "LLM judge requested, but no LLM API key is configured. "
                "Set GROQ_API_KEY (or LLM_API_KEY) or use --judge lexical / --judge manual."
            )
        return client

    def preflight(self) -> None:
        """Fail fast before evaluation when using the live LLM client without a key."""
        if self._generate_fn is None:
            self._require_llm_client()

    def _default_generate(self, system_prompt: str, user_prompt: str) -> str:
        generation = self._require_llm_client().generate_sync(system_prompt, user_prompt)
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
            f"Cited article [PMID:{pmid}]:\nTitle: {title}\nAbstract: {abstract}"
        )
        generator = self._generate_fn or self._default_generate
        try:
            payload = self._parse_response(generator(_LLM_JUDGE_SYSTEM_PROMPT, user_prompt))
        except Exception as exc:
            return JudgeVerdict(
                supported=False,
                score=0.0,
                rationale=f"LLM judge error: {type(exc).__name__}: {exc}",
                error=True,
            )

        supported = payload["supported"]
        score = min(1.0, max(0.0, float(payload.get("score", 1.0 if supported else 0.0))))
        rationale = str(payload.get("rationale", "")).strip() or "LLM judge verdict"
        return JudgeVerdict(supported=supported, score=round(score, 4), rationale=rationale)

    @staticmethod
    def _parse_response(raw_output: str) -> dict[str, Any]:
        cleaned = _CODE_FENCE_RE.sub("", raw_output.strip()).strip()
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end < start:
            raise ValueError("Response did not contain a JSON object")
        parsed = json.loads(cleaned[start : end + 1])
        if not isinstance(parsed, dict) or not isinstance(parsed.get("supported"), bool):
            raise ValueError("JSON object must contain a boolean 'supported' field")
        return parsed
