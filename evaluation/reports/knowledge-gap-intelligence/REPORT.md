# AU Compass — Package C: Knowledge Gap Intelligence and Safe Feedback Report

**Branch:** `feature/knowledge-gap-intelligence` (created from Package B checkpoint `493b373`, uncommitted pending review)  
**Worktree:** `tmp/knowledge-gap-intelligence`  
**Verification Mode:** Synthetic `fixture` mode in isolated PostgreSQL 18 + pgvector databases and temporary multi-worker Docker Compose stack `au-compass-gaps` (zero live AU Bank crawling, zero paid OpenAI/Bedrock calls, zero AWS provisioning)

---

## 1. Existing Functionality Reused

Package C extends the Package B observability pipeline and Package A request boundary without introducing a parallel storage or telemetry system:

- **Shared Telemetry Collector & Lifecycle Flush ([observability.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/backend/app/observability.py)):** Reused `TelemetryCollector` in-memory buffering, background async periodic flushing, shutdown flushing, and advisory-locked `cleanup_observability()` retention sweeps.
- **Deterministic Intent & Product Classification ([g2_query.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/backend/app/g2_query.py), [conversation.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/backend/app/conversation.py)):** Reused validated indexed product resolution (`context_question`) and deterministic `route()` intents (`information`, `eligibility`, `comparison`, `fee`, `discovery`), leaving unknown products as `"unknown"`.
- **Session & Security Controls ([main.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/backend/app/main.py), [security.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/backend/app/security.py)):** Reused `RequestBoundary` sliding-window IP rate limiting and `MAX_BODY_BYTES` enforcement for `/api/v1/feedback`, Pydantic `extra="forbid"` + `hide_input_in_errors=True`, and sensitive-input detection.
- **Admin RBAC & Operations Health ([operations.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/backend/app/operations.py)):** Reused role-token Bearer authentication and `corpus_operations_health()` for coverage limitation metadata.
- **Authorized Lifecycle Controls ([evolve.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/backend/app/evolve.py)):** Preserved manual approval, candidate validation checks, quarantine blocks, and atomic release activation.

---

## 2. Actual Changes & Targeted Package B Safety Fixes

### Knowledge Gap Intelligence & Safe Feedback

- **Migration [0007_knowledge_gaps.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/backend/migrations/versions/0007_knowledge_gaps.py):** Added `model_usage_totals`, `knowledge_gap_buckets`, `answer_feedback_tokens`, and `answer_feedback_events`.
- **Gap Categorization & Safe Feedback ([gaps.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/backend/app/gaps.py), [g2_query.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/backend/app/g2_query.py), [api.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/backend/app/api.py)):**
  - Tagged `Answer.gap_reason` on clarification and abstention paths in `g2_query.py` (fixing a SQL column typo caught during G2 regression: checking `knowledge_items.validation = 'conflict'` accurately).
  - Buffered bounded per-worker minute buckets for 9 interaction categories via `TelemetryCollector.record_gap()`.
  - Issued scoped `answer_ref` UUID tokens (`answer_feedback_tokens`) on completed `answered`/`partial` responses inside the existing `ServingFence` transaction (zero extra DB connection checkout), and implemented `POST /api/v1/feedback`.
- **Admin Analytics Endpoints ([operations.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/backend/app/operations.py)):** Added `GET /api/v1/admin/gaps` and `GET /api/v1/admin/feedback` with strict `local` vs. `approved` corpus separation and advisory-only improvement recommendations (`auto_apply_permitted: false`).
- **Minimum Reusable UI Hooks ([main.tsx](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/frontend/src/main.tsx), [admin.tsx](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/frontend/src/admin.tsx)):** Added optional `Helpful` / `Not helpful` + predefined reason controls on answered customer views and a compact `Knowledge gaps and feedback` panel in `Admin` (verified with `tsc --noEmit && vite build`).

### Targeted Package B Safety Fixes

1. **Bounded Telemetry Buffers During Prolonged Outage ([observability.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/backend/app/observability.py)):** Added `_trim_buckets_locked()` capping in-memory buffers at `120` minute buckets (`_MAX_BUFFERED_BUCKETS`), `250` gap keys (`_MAX_BUFFERED_GAP_BUCKETS`), and `5,000` usage events (`_MAX_BUFFERED_USAGE_EVENTS`), tracking `_dropped_buckets` instead of growing unboundedly on long DB outages. Removed synchronous `self.flush()` from `RequestBoundary`'s hot path so telemetry flushing never blocks the ASGI event loop or steals scarce pool connections under bursts (tested with `db_pool_size=2`).
2. **Cumulative Spend-Limit Retention ([0007_knowledge_gaps.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/backend/migrations/versions/0007_knowledge_gaps.py), [observability.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/backend/app/observability.py)):** Added cumulative `model_usage_totals` updated alongside `model_usage_events` inserts so `model_usage_summary()` and spend-limit alerts retain full cumulative spend even after `cleanup_observability()` trims old `model_usage_events` rows beyond `max_usage_rows`.
3. **Eliminated 5xx / Provider Failure Double Counting ([observability.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/backend/app/observability.py)):** Changed `evaluate_alerts()` error-rate numerator from `status_5xx + provider_failures` to `max(status_5xx, provider_failures)`, so one failed provider request yielding HTTP `503` is counted once rather than twice.
4. **Snapshot Recovery Pre-Traffic Gate ([deployment/aws/README.md](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/deployment/aws/README.md)):** Documented the mandatory recovery gate prohibiting `g4-approved` customer traffic directly from an older snapshot until out-of-band quarantine/withdrawal audit logs are reconciled and an authorized refresh cycle runs.

---

## 3. Database and API Design

- **Database Tables (`0007_knowledge_gaps`):**
  - `knowledge_gap_buckets`: keyed by `(bucket_minute, worker_id, corpus, release_id, category, product, intent, reason_code)` with DB `CHECK` constraint limiting `category` to the 9 bounded categories (`missing_source`, `insufficient_evidence`, `conflicting_knowledge`, `stale_or_quarantined`, `ambiguous_intent`, `missing_parameters`, `out_of_scope`, `infrastructure_error`, `sensitive_input`). Retained for `10,080` minutes (`7 days`) by `cleanup_observability()`.
  - `answer_feedback_tokens`: `token_id UUID PK`, bound to `session_id`, `corpus`, `release_id`, `product`, `intent`, `response_status` (`answered`/`partial`), `expires_at` (`feedback_token_ttl_seconds=3600` default), and `used_at`.
  - `answer_feedback_events`: `UNIQUE(token_id)` enforcing one submission per issued response, storing only discrete `rating` (`helpful` | `not_helpful`) and predefined `reason` (`none`, `outdated_information`, `did_not_address_question`, `source_or_citation_issue`, `other`). Both feedback tables are capped at `10,000` rows by advisory-locked cleanup.
- **API Endpoints:**
  - `POST /api/v1/query`: returns optional `answer_ref: UUID | null` alongside `session_id` on completed answers (`answered`/`partial`) in `g3-local`, `g4-local`, and `g4-approved`.
  - `POST /api/v1/feedback`: accepts `FeedbackRequest` (`session_id`, `answer_ref`, `rating`, `reason`), enforces `extra="forbid"`, atomically claims `used_at` in SQL, returning `201 recorded`, `403 feedback_forbidden`, `404 feedback_not_found`, `409 feedback_duplicate`, `410 feedback_expired`, or `422 invalid_feedback`.
  - `GET /api/v1/admin/gaps` & `GET /api/v1/admin/feedback`: RBAC-protected analytics accepting `corpus` (`current` | `local` | `approved` | `all`) and `minutes` (`5..10080`), separating `fixture` and `approved_corpus` scopes.

---

## 4. Privacy and Security Controls

- Zero raw customer queries, question embeddings, session transcripts, account numbers, PANs, or unrestricted free-text fields are stored in `knowledge_gap_buckets`, `answer_feedback_tokens`, `answer_feedback_events`, or logs.
- Product attribution only accepts validated indexed product names (`product`) or falls back to `"unknown"`.
- Granular product breakdowns in analytics aggregate cells below `COMPASS_GAP_PRIVACY_MIN_COUNT` (`3` default) into `"aggregated_small_groups"` with count metadata rather than exposing single-interaction product cells.
- `POST /api/v1/feedback` is covered by `RequestBoundary` per-IP sliding-window rate limiting and `MAX_BODY_BYTES` payload cap (`60 req/min` default per peer).
- Post-demo scan of `au-compass-gaps-backend-1` logs recorded **0** leaks of raw query strings, synthetic PAN (`ABCDE1234F`), DB credentials, or Bearer tokens ([functional_demo.json](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/evaluation/reports/knowledge-gap-intelligence/evidence/functional_demo.json)).

---

## 5. Metric Definitions and Denominators

- **`total_eligible_interactions`** = `answered + clarification + abstained` (explicitly excludes `422` sensitive rejections, `429` admission rejections, and `503` provider/DB unavailability).
- **`genuine_knowledge_gaps`** = sum of events in `{"missing_source", "insufficient_evidence", "conflicting_knowledge", "stale_or_quarantined"}` (explicitly excludes ordinary clarifications `ambiguous_intent` / `missing_parameters`, refusals `out_of_scope` / `sensitive_input`, and `infrastructure_error`).
- **`genuine_gap_rate`** = `genuine_knowledge_gaps / total_eligible_interactions` (`0.0` when `0`).
- **`helpful_rate`** = `helpful_count / feedback_submitted` (`submitted_feedback_only` denominator; unrated answers never inflate helpfulness).
- **`feedback_response_rate`** = `feedback_submitted / completed_answers` (`completed_answers` denominator).
- **Authority Invariant:** Feedback payloads expose `authoritative: false`, and `advisory_workflow.auto_apply_permitted: false`. Feedback never alters `knowledge_items`, `source_quarantine`, source authority, or `releases`.

---

## 6. Functional Demonstration

Executed live against the 2-worker `au-compass-gaps` Compose stack ([functional_demo.json](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/evaluation/reports/knowledge-gap-intelligence/evidence/functional_demo.json)):

1. **Observe & Categorise:** Executed `9` customer requests (`3` answered, `1` missing-parameter clarification, `1` ambiguous-product clarification, `1` out-of-scope overdraft abstention, `1` `insufficient_evidence` Maple Savings locker query, `1` `missing_source` cryptocurrency custody query, `1` HTTP `422` sensitive input). `/api/v1/admin/gaps` accurately reported `total_eligible_interactions: 8`, `genuine_knowledge_gaps: 2`, `genuine_gap_rate: 0.25`, and aggregated the single-product cell into `aggregated_small_groups`.
2. **Safe Feedback:** Submitted `1` helpful (`201`) and `1` `not_helpful` (`outdated_information`, `201`) while blocking duplicate replay (`409`) and cross-session spoofing (`403`). `/api/v1/admin/feedback` reported `completed_answers: 3`, `feedback_submitted: 2`, `helpful_rate: 0.5`, and `feedback_response_rate: 0.6667`.
3. **Authorized Lifecycle Transition:** Confirmed `active_before` remained unchanged until an authorized operator ran `POST /api/v1/admin/refresh` (`updated`), reviewed all `6` candidate items (`POST /review`), and activated candidate `local-ea231a2e3c4cda71622d569d26c79352132c4d39e7a1474e699cd5ce3b3f05c8` (`POST /activate`).

---

## 7. Regression & Verification Results

All tests passed after the final code edit against fresh isolated PostgreSQL 18 databases (`COMPASS_PROVIDER_MODE=fixture`):

- `tests/test_g0.py`, `tests/test_g1.py`, `tests/test_g5.py`, `tests/test_db_errors.py`: **31 passed** (`10.43 s`)
- `tests/test_g2.py`: **9 passed** (`2.93 s`)
- `tests/test_g3.py`: **3 passed** (`3.92 s`)
- `tests/test_g4.py`: **6 passed** (`8.19 s`)
- `tests/test_scalability.py` + `tests/test_observability.py`: **10 passed** (`9.79 s`)
- `tests/test_knowledge_gaps.py`: **4 passed** (`3.47 s`)
- **Total Backend Suite:** **63 passed, 0 failed, 0 skipped**
- `python -m compileall -q backend/app backend/tests`: exit `0`
- Frontend TypeScript & bundle build inside Docker (`tsc --noEmit && vite build`): exit `0` (`30 modules transformed`, `built in 1.15s`)
- Runtime load benchmark was not repeated for Package C because `query()` fast-path telemetry uses non-blocking in-memory increment + single conditional SQL `INSERT` in the already-active `ServingFence` transaction (verified concurrently under `db_pool_size=2` in `test_scalability.py`).

---

## 8. Known Limitations & Integration Requirements

- **Live Corpus & OpenAI Usage:** Approved-corpus separation (`corpus=approved`) is structurally enforced and schema/endpoint-verified, while real traffic measurements and live `model_usage_totals` accumulation require authorized AU Bank crawling and live OpenAI/Bedrock credentials.
- **Per-Worker In-Memory Gap Buffering:** Un-flushed per-worker gap increments (up to `telemetry_flush_seconds=2.0 s` window) are buffered in memory per worker and flushed periodically, on shutdown, and on `/admin/gaps` read; an ungraceful `SIGKILL` can drop up to `2.0 s` of un-flushed counts, and prolonged DB outages past `120` minutes drop the oldest buffered buckets cleanly rather than exhausting RAM.
- **Final Consolidation Integration:** Merge `feature/knowledge-gap-intelligence` alongside `feature/ui-ux-refinement` (`1d9a053`), `feature/scalability-reliability` (`d4899dd`), and `feature/observability-resilience` (`493b373`), run `alembic upgrade head` through `0007_knowledge_gaps`, and run an Edge browser regression pass against the consolidated frontend + admin views.

---

## 9. Git Status & Evidence Artifacts

- **Sanitized Evidence:** [functional_demo.json](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/knowledge-gap-intelligence/evaluation/reports/knowledge-gap-intelligence/evidence/functional_demo.json)
- **Git Branch:** `feature/knowledge-gap-intelligence` at `493b373` (changes uncommitted for review as requested)
- **Preserved Checkpoints:** `main` (`0948061`), `feature/ui-ux-refinement` (`1d9a053`, `8001dc5`), `feature/g4b-live-integration` (`9aa895d`), `feature/scalability-reliability` (`d4899dd`), `feature/observability-resilience` (`493b373`)
