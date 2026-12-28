# Citation Faithfulness Evaluation (`backend/eval/`)

Offline, reproducible evaluation harness for measuring `[PMID:…]` citation grounding and uncited clinical claim rate against the bundled PubMed corpus (`backend/data/documents_metadata.json`).

## Usage

Run from `backend/`:

```bash
# Default deterministic offline lexical judge (no API key or network needed)
uv run python -m eval.run_eval

# Score using the curated gold labels in eval/cases.json
uv run python -m eval.run_eval --judge manual

# Per-case breakdown with flagged citations and uncited claims
uv run python -m eval.run_eval --verbose

# Machine-readable JSON output or CI threshold gates
uv run python -m eval.run_eval --json
uv run python -m eval.run_eval --category grounded --min-support-rate 1.0 --max-uncited-rate 0.0

# Optional LLM judge (uses configured LLM_PROVIDER / GROQ_API_KEY; fails fast if unset)
uv run python -m eval.run_eval --judge llm
```

Exit codes: `0` on success, `1` if `--min-support-rate` or `--max-uncited-rate` is breached, `2` on invalid inputs, empty dataset, missing LLM credentials, or per-call judge errors.

## Dataset (`cases.json`)

28 **synthetic, curated** patient consultation cases backed by real PubMed abstracts from `backend/data/documents_metadata.json`. These saved answers are hand-authored fixtures for validating the evaluation harness and baselining judges — **they are not live RAG pipeline outputs**, and scores on `cases.json` do not measure live end-to-end system accuracy.

- **16 `grounded` cases**: Faithful cited answers spanning hypertension, diabetes, pregnancy/GDM, CKD, dengue, MDR-TB, MDR typhoid, malaria, childhood diarrhea/ORS/zinc, community UTI antimicrobial stewardship, chronic hepatitis B, preeclampsia, and heart failure (including honest abstentions when the retrieved context does not cover a question).
- **12 `failure_mode` cases**: Targeted regressions covering fabricated PMIDs, out-of-context (unretrieved) corpus PMIDs, off-topic unsupported claims, uncited clinical claims, mixed answers, and **3 near-miss semantic inversions** (negation flip, discouraged-drug swap, and reversed risk direction).

## Judges & Known Limitations

- `lexical` (default): Deterministic offline scorer verifying corpus existence, retrieved-context membership, and normalized content-token grounding against title + abstract. On the 28-case fixture set it catches 100% of fabricated PMIDs (2/2), unretrieved PMIDs (2/2), and off-topic claims (4/4), while missing all 3 near-miss semantic inversions — reaching **57/60 (95.0%)** agreement with the curated gold labels.
- `manual`: Uses the curated `expected_labels` in `cases.json` directly as the gold baseline. Automated judges also report agreement against these curated labels.
- `llm`: Optional LLM verifier (`LLMJudge`) accepting any sync generation callable (fully mockable in tests) or the configured `UnifiedLLMClient`. Infrastructure/parse failures are recorded as `judge_error` (excluded from support-rate denominators) and exit non-zero.
- **WHO citations**: `[WHO: …]` labels count as cited claims (excluded from `uncited_claim_rate`) and are tallied separately under `who_citations`; only `[PMID:…]` citations are verified against abstracts.
- **Preprocessed corpus caveat**: `backend/data/documents_metadata.json` was built with stopword removal during ingestion, which removed most negation words (such as `"not"`) from abstracts. When running an NLI or LLM judge on negated findings, supply raw PubMed abstracts via per-case `abstract_overrides` (or re-index unstripped abstracts).

This harness evaluates **citation faithfulness and uncited claim rate** on saved answers; it does not clinically validate medical recommendations.
