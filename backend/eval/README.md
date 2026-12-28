# Citation Faithfulness Evaluation (`backend/eval/`)

Offline, reproducible evaluation harness for measuring `[PMID:…]` citation grounding and uncited clinical claim rate against the bundled PubMed corpus (`backend/data/documents_metadata.json`).

## Usage

Run from `backend/`:

```bash
# Default deterministic offline lexical judge (no API key or network needed)
uv run python -m eval.run_eval

# Score using curated human-verified labels in cases.json
uv run python -m eval.run_eval --judge manual

# Per-case breakdown with flagged citations and uncited claims
uv run python -m eval.run_eval --verbose

# Machine-readable JSON output or CI threshold gates
uv run python -m eval.run_eval --json
uv run python -m eval.run_eval --category grounded --min-support-rate 1.0 --max-uncited-rate 0.0

# Optional LLM judge (uses configured LLM_PROVIDER / GROQ_API_KEY)
uv run python -m eval.run_eval --judge llm
```

## Dataset (`cases.json`)

25 curated patient consultation cases backed by real PubMed abstracts from `backend/data/documents_metadata.json`:

- **16 `grounded` cases**: Faithful cited answers spanning hypertension, diabetes, pregnancy/GDM, CKD, dengue, MDR-TB, MDR typhoid, malaria, childhood diarrhea/ORS/zinc, community UTI antimicrobial stewardship, chronic hepatitis B, preeclampsia, and heart failure (including honest abstentions when the retrieved context does not cover a question).
- **9 `failure_mode` cases**: Targeted regressions testing fabricated PMIDs, out-of-context (unretrieved) corpus PMIDs, unsupported/mismatched claims citing retrieved PMIDs, uncited clinical claims, and mixed answers.

## Judges & Scope

- `lexical` (default): Deterministic offline scorer verifying corpus existence, retrieved-context membership, and normalized content-token grounding against title + abstract. Fast and reproducible, but does not detect subtle semantic polarity inversions.
- `manual`: Uses the curated `expected_labels` in `cases.json` directly as a human-labeled gold baseline. Automated judges also report agreement against these gold labels.
- `llm`: Optional LLM verifier (`LLMJudge`) accepting any sync generation callable (fully mockable in tests) or the configured `UnifiedLLMClient`.

This harness evaluates **citation faithfulness and uncited claim rate** on saved answers; it does not clinically validate medical recommendations.
