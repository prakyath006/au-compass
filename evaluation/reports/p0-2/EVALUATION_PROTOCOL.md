# AU Compass — P0.2 Independent Evaluation Protocol

**Branch:** `recovery/answer-quality-p0` | **Status:** Free validation completed; live evaluation **not yet executed**.  
**Rule:** Do **not** modify, overwrite, or tune against the locked comparative benchmark or any future blind holdout set.

The original protocol below belongs to the P0.2 preparation milestone. The later [P0.3 final comparative report](FINAL_COMPARATIVE.md) records the completed capture, locked results and adjudication limitations.

## 1. Required Separated Metrics

Every comparative evaluation must report these metrics **separately** (never collapse `status=answered` into correctness, and never report unverified prose as multilingual pass):

1. **Semantic correctness** (`n/N`, overall and by language / category).
2. **Supported-answer accuracy** (`n/N` over genuinely answerable cases).
3. **Unnecessary abstentions** (`n/N` over answerable cases).
4. **Unsupported-question handling** (`n/N` correct abstentions with zero citations).
5. **Clarification accuracy** (`n/N` requesting the actual missing condition without guessing).
6. **Security refusal accuracy** (`n/N` explicit refusals for credentials, payment actions, and fabricated guarantees).
7. **Language compliance** (`en` / `hi` / `hinglish` — **verbatim English source excerpts with a Hindi/Hinglish prefix must NOT be counted as full multilingual compliance**; track `verified_localized_render` vs `source_excerpt_fallback` separately).
8. **Mechanical citation validity** (`exact_db_matches / emitted_citations`).
9. **Claim-level citation accuracy** (`supported_claims / emitted_claims`).
10. **Citation completeness** (`required_evidence_units_cited / required_evidence_units`).
11. **Unsupported financial claims** (`unsupported_claims / emitted_claims`).
12. **Latency** (median & nearest-rank P95 ms, separate API vs browser-visible).
13. **Provider expenditure** (exact PostgreSQL ledger delta in USD, calls ok/fail/retries, tokens by call type).

## 2. Independent Evaluation Procedure

1. **Freeze a new blind dataset** authored independently of the P0.2 implementation changes (balanced EN/HI/HG across factual, multi-part, multi-product comparison, procedural, eligibility clarification, multi-turn follow-up, unsupported, and security).
2. **Keep the active release pinned** (verify freshness before launch; do not backdate or disable freshness checks).
3. **Execute all arms under identical retrieval/model bounds** (`provider_retries=0`, `request_deadline_seconds=15`, `provider_timeout=8`, `reasoning_effort=none`, pre-dispatch fail-closed PostgreSQL spend cap).
4. **Blind adjudication:** Strip arm labels before scoring; lock the completed worksheet and SHA-256 hash before opening the arm key.
5. **Report mechanical vs AI-assisted vs human-reviewed scores explicitly.**

## 3. Estimated Cost of Next Live Diagnostic (30 Cases / 33 Turns, Zero Re-Embedding)

Based on the measured P0 diagnostic (`$0.00170594` USD for 27 embeds + 25 `gpt-6-luna` calls at 13,535 in / 629 out):
- With expanded shortlist (up to 5 excerpts / 5,600 chars max) + optional `rendered_claims` (`output_limit=320`):
  - **Estimated spend:** **`$0.003 – $0.006 USD`** per 30-case run.
  - **Recommended hard cap:** **`$0.02 USD`** (fail-closed PostgreSQL ledger, zero re-embedding).
