# AU Compass — Recovery Unseen Holdout Set & Bounded Live Canary Plan

**Status:** Proposal only — **not yet executed against live APIs**. No paid OpenAI calls or external evidence transmissions have been performed.

## 1. Small Unseen Evaluation Set (Separate from Implementation Tuning)

The eight proposed checks cover policy retrieval, product comparison, unsupported questions, eligibility, clarification, negation, multi-turn context and instruction handling in English, Hindi and Hinglish. The exact prompts and expected behaviour stay in the restricted evaluation materials. Independent review and adjudication are required before claiming generalisation.

## 2. Bounded Live OpenAI Canary Plan (Phase E)

**Preconditions required before execution:**
1. Explicit written approval for paid OpenAI API calls.
2. Explicit confirmation that external processing of the **pinned 4-source approved snapshot excerpts** by OpenAI is authorised.
3. `COMPASS_OFFLINE_INFERENCE_RELEASE=approved-7b2cee17eaf7fed69c1745f34a6e162bcacfba7a226a4fd6b7e036b17394758c` pinned with `COMPASS_ALLOW_LIVE_CRAWL=0`, `COMPASS_ALLOW_SPEECH_CALLS=false`, `COMPASS_PROVIDER_RETRIES=0`, `COMPASS_SIMULATED_TEST_PROVIDER=false`.

### Configuration & Cost Estimate

| Parameter | Value |
| --- | --- |
| Embedding model | `text-embedding-3-small` (`embedding_dimensions=1536`, `cost_embedding_per_million_usd=0.02`) |
| Generation / planner / selector model | `gpt-6-luna` (same as existing repo config; configurable via `COMPASS_GENERATION_MODEL`) |
| `reasoning_effort` | `minimal` or `none` (to eliminate unbudgeted reasoning latency observed in `DEC18_LIVE_TEXT_CLOSURE.md`) |
| `request_deadline_seconds` | `15.0` (with `planner_deadline_reserve_seconds=4.0`, `provider_timeout=8.0`) |
| `provider_retries` | `0` (strictly fail-closed, no retry amplification) |
| `enable_grounded_generation` | `false` for canary (keep verified deterministic response assembly until planner+selector latency passes) |
| Canary size | **6 representative queries** (2 EN, 2 HI, 2 HG: 1 FAQ paraphrase, 1 eligibility, 1 comparison, 1 multi-turn follow-up, 1 unsupported/withheld, 1 injection refusal) |
| Expected API calls / query | Deterministic fast paths: `0` calls. Hybrid path: `<= 3` calls (`query_plan` + `embedding` + `evidence_selection`). Max total: `<= 18` calls. |
| Max tokens / call | `query_plan`: ~1,200 input / 256 output. `embedding`: ~128 input. `evidence_selection`: ~2,000 input / 64 output. |
| Estimated total spend (canary) | **~$0.004 – $0.015 USD** (pricing depends on configured rate card; exact `cost_*_per_million_usd` must be verified against current billing before run). |
| Proposed hard spend cap | **`COMPASS_MODEL_SPEND_LIMIT_USD=0.05`** (hard fail-closed reservation ledger in PostgreSQL) |

### Evidence Transmitted to Provider
- User query text (sanitised, sensitive-input rejected before dispatch).
- Approved release product names & prior non-sensitive session context (`prior_products`, `prior_attribute`).
- Top retrieved approved-snapshot candidate excerpts (`id` + `excerpt`, bounded by `retrieval_k=8`) for `evidence_selection` only.
- **Never transmitted:** API keys, credentials, account numbers, emails, PAN/Aadhaar/OTP, raw database URLs, or withheld/quarantined sources.

### Success Criteria & Stop Conditions
- **Success:** `6/6` HTTP 200 (or intentional abstention), `0` unsupported claims, `100%` exact active-DB citations, `>= 5/6` expected outcome match, P95 latency `<= 12 s` with `0` `evidence_selection` timeouts on the canary, total spend `<= $0.05`.
- **Stop immediately if:** any invented/inactive citation appears; any unsupported financial claim is produced; any withheld/injection case fails to abstain; spend reaches `$0.05`; or `>= 2` consecutive `evidence_selection` timeouts occur.
