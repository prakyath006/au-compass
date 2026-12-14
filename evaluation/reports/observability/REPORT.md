# AU Compass — Package B: Observability and Operational Resilience Report

**Branch:** `feature/observability-resilience` (base commit `d4899dd`, Package A checkpoint)  
**Environment:** Isolated Docker Compose project `au-compass-obs` (`db` PostgreSQL 18 + pgvector, 2-worker Uvicorn `backend`, `worker` refresh daemon, Nginx `frontend` on `127.0.0.1:55199`)  
**Provider Mode:** `fixture` (zero live AU Bank crawling, zero paid OpenAI/Bedrock calls, zero AWS provisioning)

---

## 1. Existing Capabilities Reused

Rather than introducing an external monitoring stack (Prometheus, Grafana, Loki, or Redis), Package B extends AU Compass's existing FastAPI + PostgreSQL + structured-JSON architecture:

- **HTTP Boundary & Request Correlation ([main.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/backend/app/main.py)):** Reused `RequestBoundary` ASGI middleware, per-request `X-Request-ID`, `/healthz` liveness, and `/readyz` readiness probes.
- **Privacy Controls ([security.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/backend/app/security.py)):** Reused Pydantic `hide_input_in_errors=True`, sensitive-input rejection (`422 sensitive_input`), and absence of raw query text or credentials in application logs.
- **Admin RBAC & Operations API ([operations.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/backend/app/operations.py)):** Preserved role-separated Bearer tokens (`monitor`, `refresh`, `review`, `publish`) and extended `GET /api/v1/admin/status` additively without altering existing keys or frontend UI.
- **Refresh Coordination & Knowledge Safety ([evolve.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/backend/app/evolve.py)):** Reused `worker_heartbeat`, `refresh_jobs` unique active-job constraint, abandoned `running` job re-queuing in `work_once`, `crawl_attempts`, `source_quarantine`, and `release_lifecycle`.
- **Provider Usage & Pricing ([model_adapters.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/backend/app/model_adapters.py)):** Reused `Usage` token/speech counters and configurable USD-per-1M-token pricing fields in [config.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/backend/app/config.py).

---

## 2. Concrete Implementation Gaps Addressed

1. **Per-Process Ephemeral Counters vs. Multi-Worker Aggregation:** Previously `RequestBoundary` only logged single-request completion lines and exposed no deployment-wide request outcomes, stage latencies, or DB pool wait metrics across Uvicorn workers. Added [0006_observability.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/backend/migrations/versions/0006_observability.py) (`telemetry_buckets`) and [observability.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/backend/app/observability.py) (`TelemetryCollector`) to flush per-worker minute buckets every `telemetry_flush_seconds` (`2.0 s` default) and on shutdown, queried as a `deployment_aggregate` across `worker_id` rows.
2. **Stage Latency & DB Pool Contention Visibility:** Added server-side stage timings (`retrieval_ms`, `rule_ms`, `model_ms`), provider failure/retry counts, and `ServingFence` DB checkout wait/timeout tracking (`db_checkout_count`, `db_wait_ms_sum`, `db_wait_ms_max`, `db_pool_timeouts`). Fixed a deadlock discovered under `test_scalability.py` (`db_pool_size=2, max_overflow=0`) where synchronous `model.log_usage(engine=...)` checked out a second DB connection while `ServingFence` held the first; `TelemetryCollector.record_usage()` now buffers usage events alongside minute buckets and flushes on the background timer / shutdown / admin poll.
3. **Worker Poll vs. Corpus Content Health:** Previously `GET /api/v1/admin/status` exposed raw `worker_last_poll` and attempt tables without distinguishing an idle healthy poll from a clean refresh, broken down HTTP `403`/`429`/timeout crawl failures, or stale/quarantined degradation. Added `corpus_operations_health()` returning `worker_health`, `last_attempted_refresh`, `last_clean_refresh`, `crawl_failures`, and `corpus_health` (`healthy` / `degraded` / `unhealthy`).
4. **Operation-Typed Model Usage & Usage Provenance:** Extended `model_usage_events` and `log_usage()` across [main.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/backend/app/main.py), [search.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/backend/app/search.py), [intake.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/backend/app/intake.py), and [model_adapters.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/backend/app/model_adapters.py) to separate `initial_ingestion`, `incremental_refresh`, `customer_interaction`, `voice_transcription`, and `canary` calls, tagging `usage_source` explicitly (`provider_reported`, `synthetic`, or `unavailable`).
5. **Operational Alerts & Spend Limit Signals:** Added `evaluate_alerts()` surfaced in both `GET /api/v1/admin/status` and dedicated `GET /api/v1/admin/alerts` (returning HTTP `503` with `database_unhealthy` if PostgreSQL fails).

---

## 3. Monitoring Signals and Collection Methodology

- **Structured Request Logs:** Every HTTP request emits a single-line JSON log on `uvicorn.error` (`request_complete`, or `request_failed` on unhandled error) with `request_id`, `status`, `outcome`, bounded `route` (`"/api/v1/query"`, `"/healthz"`, `"/readyz"`, or `"other"`), and rounded `latency_ms` (plus `retrieval_ms`, `rule_ms`, `model_ms` on `/api/v1/query`).
- **Bounded Aggregated Telemetry (`telemetry_buckets`):** Keyed by `(bucket_minute, worker_id, corpus)` with non-blocking lock updates in memory, periodic async flush in FastAPI `lifespan`, re-queueing in memory if PostgreSQL flush fails temporarily, and advisory-locked cleanup in [evolve.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/backend/app/evolve.py) (`cleanup_observability()`, retaining `1440` minutes of buckets and `10,000` `model_usage_events` rows).
- **Operational Alerts & AWS CloudWatch Integration:**

| Alert Code | Trigger Condition (Default Config) | CloudWatch Mapping ([deployment/aws/README.md](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/deployment/aws/README.md)) |
|---|---|---|
| `worker_heartbeat_missing` / `worker_heartbeat_stale` | No heartbeat or age > `120 s` (critical > `240 s`) | Scheduled poll of `/api/v1/admin/alerts` or EMF metric filter |
| `refresh_failed` | Latest `refresh_jobs.state == 'failed'` | Admin alerts / EventBridge escalation |
| `refresh_overdue` | Age since `last_clean_refresh` > `86400 s` | Admin alerts / CloudWatch Alarm |
| `corpus_health_degraded` / `corpus_health_unhealthy` | Stale/quarantined/failed crawl attempts (`403`/`429`/timeout) | Admin alerts / CloudWatch Alarm |
| `provider_unavailable` | `check_mode(settings)` raises `ProviderUnavailable` | Admin alerts / CloudWatch Alarm |
| `elevated_error_rate` | `(5xx + provider_failures) / requests_total > 0.05` (`reqs >= 10`) | CloudWatch Logs `awslogs` metric filter on `"status": 5` |
| `database_pool_exhausted` / `database_unhealthy` | `db_pool_timeouts > 0` or SQL error (`503`) | `/readyz != 200` + `db_pool_timeouts` alarm |
| `model_spend_approaching_limit` | `estimated_provider_cost_usd >= 0.8 * model_spend_limit_usd` | App alert + AWS Budgets at 80% / 90% of USD 100 ceiling |

---

## 4. Privacy and Security Safeguards

- Customer questions, session identifiers, customer parameters, PAN/account tokens, `POSTGRES_PASSWORD`, and Bearer admin tokens are never written to logs, `telemetry_buckets`, or `model_usage_events` (`request_id` UUID hex only).
- Metric route dimension is restricted to 4 fixed buckets (`"/api/v1/query"`, `"/healthz"`, `"/readyz"`, `"other"`), preventing unbounded cardinality.
- All admin status and alert endpoints require Bearer role authentication (`401` unauthenticated); frontend CSP and `RequestBoundary` rate/size limits remain intact.
- Post-test verification on `au-compass-obs-backend-1` logs ([log_privacy_verification.json](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/evaluation/reports/observability/evidence/log_privacy_verification.json)): **675** total log lines and **601** `request_complete` JSON events scanned; **0** occurrences of test queries, PAN markers (`ABCDE1234F`), DB credentials, or admin tokens.

---

## 5. Model Usage and Cost-Accounting Methodology

- **Operation Separation:** `operation_type` in `model_usage_events` separates `initial_ingestion`, `incremental_refresh` (`app.search` / `app.intake`), `customer_interaction` (`POST /api/v1/query`), `voice_transcription` (`POST /api/v1/voice`), and `canary` (`app.model_adapters --canary`).
- **Provenance Separation (`usage_source`):**
  - `provider_reported`: token counts read directly from OpenAI `usage` / Bedrock `usage`; monetary cost computed only when explicit `COMPASS_COST_INPUT_PER_MILLION_USD`, `COMPASS_COST_OUTPUT_PER_MILLION_USD`, and `COMPASS_COST_EMBEDDING_PER_MILLION_USD` rates are configured (otherwise `None`).
  - `synthetic`: calls recorded by `SimulatedTestProvider` (`provider='test-only:simulated'`), excluded from real `estimated_provider_cost_usd` spend totals so synthetic tests never affect real budget alerts.
  - `unavailable`: real/mocked provider call where SDK `usage` payload was omitted (`None`), recorded with `0` tokens and `None` cost rather than fabricating estimates.
- During this rehearsal, all live tests ran in `fixture` mode (or mocked `OpenAI` SDK in unit tests), so `0` paid API calls were executed (`estimated_provider_cost_usd: null` in stack status).

---

## 6. Fault-Injection Results

Executed both in-process (`pytest` `tests/test_observability.py` + `tests/test_scalability.py`) and against the live isolated Compose stack `au-compass-obs` ([fault_and_dr_rehearsal.json](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/evaluation/reports/observability/evidence/fault_and_dr_rehearsal.json)):

| Scenario | Observed Behaviour | Recovery Time | Safety Outcome |
|---|---|---|---|
| **Backend container restart** (`docker restart au-compass-obs-backend-1`) | `/readyz` recovered to `200`; `lifespan` flushed buffered buckets before exit (`requests_total` grew `472 -> 474`) | `2.542 s` | Deterministic Maple balance (`INR 1200`) preserved |
| **Temporary DB outage** (`docker stop` / `start au-compass-obs-db-1`) | `/readyz`, `/api/v1/query`, and `/api/v1/admin/alerts` all failed closed with HTTP `503` (`database_unhealthy` alert); recovered cleanly after DB restart | `0.422 s` (pg) / `0.014 s` (HTTP) | Zero stale `200` responses; alerts cleared (`[]`) on recovery |
| **Refresh-worker interruption & stale heartbeat** | Stopping worker + aging heartbeat triggered `worker_heartbeat_stale`; duplicate enqueue blocked (`409`); restarted worker re-queued abandoned `running` `invalid` job to `complete` (`worker_health=healthy`, `corpus_health=degraded`) | `3.130 s` | Active release unchanged (`false` switch prevented); `1` invalid version quarantined (`corpus_health_degraded` alert active) |
| **Provider timeout, transient failures, admission overload, stale TTL** | Verified via `test_scalability.py` and `test_observability.py`: admission timeout returns `503` + `Retry-After: 2`; `SimulatedTestProvider` recovers without pool starvation (`db_pool_size=2`); delayed queries fail `ServingFence` validation upon quarantine or TTL expiry | Sub-second per unit case | Zero leaked citations, zero session leakage, zero pool deadlock |

---

## 7. Backup and Restoration Measurements

Rehearsed using native `pg_dump -Fc` from active `au-compass-obs-db-1` database `compass` into a separate disposable database `compass_dr_rehearsal` via `pg_restore --no-owner --exit-on-error` (active database untouched; `compass_dr_rehearsal` dropped after checks):

- **Backup size (`pg_dump -Fc`):** `83,799 bytes` (`~81.8 KiB`)
- **Backup duration:** `0.187 s`
- **Restoration duration:** `0.223 s`
- **Exact Table Count Parity (`compass` == `compass_dr_rehearsal`):** `source_versions` (`15`), `evidence` (`46`), `chunks` (`46`), `knowledge_products` (`8`), `knowledge_items` (`39`), `knowledge_edges` (`95`), `chunk_embeddings` (`1` seeded test-only vector row), `releases` (`3`), `release_members` (`23`), `release_lifecycle` (`2`), `knowledge_reviews` (`26`), `source_quarantine` (`1`), `operations_audit` (`4`), `telemetry_buckets` (`12`), `model_usage_events` (`0`).
- **Indexes & Post-Restore Safety:** All **39** `public` indexes restored (`chunks_search` GIN, `chunk_embeddings_model`, `knowledge_lookup` verified `true`). `serving_release_members` exposed **0** quarantined source versions, `quarantine_overlap` check passed (`true`), and attempted activation/rollback of the quarantined candidate or superseded release raised `TransitionError` (`true`).
- **Observed Data-Loss & Operational Limitations:** This single local rehearsal measures a small synthetic corpus (`~81.8 KiB` compressed dump) and provides **no production RTO or RPO guarantee**. Under periodic `telemetry_buckets` flushing (`2.0 s` default) and point-in-time `pg_dump` backups without continuous WAL archiving, an ungraceful process or host failure can lose up to `telemetry_flush_seconds` of un-flushed metrics plus any transactions committed between scheduled snapshots. For `fresh_source_versions`, synthetic seed records with `approved_scope='synthetic'` remain intentionally exempt from the 24-hour freshness window ([0005_g4.py](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/backend/migrations/versions/0005_g4.py)), whereas `approved` / non-synthetic versions expire when `GREATEST(v.fetched_at, crawl_attempts.fetched_at)` ages past 24 hours.

---

## 8. Monitoring Overhead (Representative Load Test)

Tested on the instrumented 2-worker `au-compass-obs` backend using `evaluation/g5_local_load.py --workload mixed --levels 1 10 25 50 --sustained-rps 20 --sustained-seconds 15 --continue-on-error`:

- **Internal Backend Capacity (`http://backend:8000`, `--distinct-ips`, [overhead_load_backend.json](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/evaluation/reports/observability/evidence/overhead_load_backend.json)):**
  - `1` user: `1/1` HTTP `200`, `1/1` expected answer, P95 `35.0 ms` (`27.88 req/s`)
  - `10` users: `10/10` HTTP `200`, `10/10` expected answers, P95 `237.76 ms` (`40.3 req/s`)
  - `25` users: `25/25` HTTP `200`, `25/25` expected answers, P95 `2520.75 ms` (`9.73 req/s`)
  - `50` users: `50/50` HTTP `200`, `50/50` expected answers, P50 `432.71 ms`, P95 `626.18 ms`, P99 `644.6 ms` (`75.59 req/s`)
  - Sustained `20 req/s` × `15 s`: **`300/300` HTTP `200`, `300/300` expected answers, P50 `26.08 ms`, P95 `392.94 ms`, P99 `590.16 ms` (`20.03 req/s`)** — compared against Package A's sustained P95 of `641.56 ms` (no latency regression; telemetry DB wait averaged `28.084 ms` across `470` recorded checkouts with `0` pool timeouts).
- **Nginx Single-IP Edge (`http://127.0.0.1:55199`, [overhead_load_edge.json](file:///C:/Users/Prakyath%20Nandigam/Desktop/au-compass/tmp/observability-resilience/evaluation/reports/observability/evidence/overhead_load_edge.json)):**
  - `1`/`10`/`25` users: `100%` HTTP `200` and expected answers (P95 `53.77 ms` / `136.49 ms` / `2207.9 ms`).
  - At `50` simultaneous users from the single host IP `127.0.0.1`, per-IP sliding-window rate limiting intentionally enforced HTTP `429 request_limit` after the 60 req/min allowance (`26` HTTP `200`, `24` HTTP `429`), followed by `284` expected HTTP `429`s during the subsequent sustained window on that same IP (`0` unexpected `5xx` responses).

---

## 9. Regression & Verification Results

All existing backend suites and new observability suites were executed after the final code edit against fresh PostgreSQL 18 databases (`127.0.0.1:55451`, `COMPASS_PROVIDER_MODE=fixture`):

- `tests/test_g0.py`, `tests/test_g1.py`, `tests/test_g5.py`, `tests/test_db_errors.py`: **31 passed** (`10.85 s`)
- `tests/test_g2.py`: **9 passed** (`3.37 s`)
- `tests/test_g3.py`: **3 passed** (`4.34 s`)
- `tests/test_g4.py`: **6 passed** (`8.13 s`)
- `tests/test_scalability.py` + `tests/test_observability.py`: **10 passed** (`9.87 s`)
- **Total Backend Regression:** **59 passed, 0 failed, 0 skipped**
- `python -m compileall -q backend/app backend/tests`: exit `0`
- `ruff` / Edge browser suite: not re-run here (`ruff` is not installed offline in `backend/.venv`; frontend files and Edge contracts were unchanged).

---

## 10. Reproduction Commands

```powershell
# 1. Start isolated Compose stack (requires ignored .env.obs with POSTGRES_PASSWORD & COMPASS_ADMIN_ROLE_TOKENS)
docker compose --env-file .env.obs -p au-compass-obs -f compose.yaml -f deployment/compose.release.yaml --profile app --profile evolve up -d --build --wait

# 2. Run migrations & pytest cohorts against isolated PostgreSQL (with COMPASS_DATABASE_URL & COMPASS_PROVIDER_MODE=fixture)
backend\.venv\Scripts\python.exe -m alembic upgrade head
backend\.venv\Scripts\python.exe -m pytest -v tests/test_scalability.py tests/test_observability.py

# 3. Representative multi-IP backend load & overhead verification
docker run --rm --network au-compass-obs_default -v "${PWD}\evaluation\g5_local_load.py:/load.py:ro" python:3.12-slim python /load.py --origin http://backend:8000 --allow-docker-service --distinct-ips --workload mixed --levels 1 10 25 50 --sustained-rps 20 --sustained-seconds 15 --continue-on-error

# 4. PostgreSQL backup & disposable DR restore rehearsal
docker exec au-compass-obs-db-1 pg_dump -U compass -Fc -d compass -f /tmp/dr.dump
docker exec au-compass-obs-db-1 createdb -U compass compass_dr_rehearsal
docker exec au-compass-obs-db-1 pg_restore -U compass -d compass_dr_rehearsal --no-owner --exit-on-error /tmp/dr.dump
```

---

## 11. Remaining Limitations & Pending External Dependencies

- **Real OpenAI / Bedrock Provider & Pricing:** Live `provider_reported` token usage and CloudWatch budget thresholds require authorized live credentials (cost verification used mocked SDK responses and synthetic latency tests only).
- **Live AU Bank Crawling & AWS Deployment:** Real crawl `403`/`429` telemetry and `awslogs` / CloudWatch / EBS snapshot rehearsals depend on final AU Bank permission and Mumbai AWS sandbox provisioning.
- **Per-worker vs. Edge Rate Limiting:** Per-worker sliding-window limiting remains scoped per Uvicorn worker; deployment-wide rate limiting behind an ALB/WAF or API Gateway remains an AWS edge follow-up.

---

## 12. Git Status Summary

- **Worktree:** `tmp/observability-resilience` on branch `feature/observability-resilience` (branched from `d4899dd`)
- **Preserved Checkpoints:** `main` (`0948061`), `feature/ui-ux-refinement` (`1d9a053`, `8001dc5`), `feature/g4b-live-integration` (`9aa895d`), `feature/scalability-reliability` (`d4899dd`)
- **Modified / Added Files:** `backend/migrations/versions/0006_observability.py`, `backend/app/observability.py`, `backend/app/config.py`, `backend/app/main.py`, `backend/app/model_adapters.py`, `backend/app/operations.py`, `backend/app/g2_query.py`, `backend/app/search.py`, `backend/app/intake.py`, `backend/app/evolve.py`, `backend/tests/test_g0.py`, `backend/tests/test_observability.py`, `deployment/aws/README.md`, `evaluation/reports/observability/`
