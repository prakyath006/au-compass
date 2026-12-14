# AU Compass — Package A: Scalability and Reliability Engineering Report

**Acceptance · Locally verified on an isolated synthetic release stack.** Zero unexpected HTTP 5xx responses, zero incorrect financial answers, zero session leakage, and zero knowledge-safety violations were observed across 100 concurrent synthetic clients (backend trusted-proxy path), 50 concurrent single-host requests (public Nginx edge), and a 60-second sustained workload at 20 req/s (1,200 requests). Authorised AU Bank crawling, live OpenAI calls, and AWS cloud provisioning remain external dependencies.

All implementation and verification ran on branch `feature/scalability-reliability`, branched from published `main` (`0948061`) in a dedicated Git worktree, against an isolated Docker Compose project (`au-compass-scale`), dedicated PostgreSQL volume, and dedicated loopback ports (`55198` frontend, `55450` database). Existing checkpoints (`1d9a053`, `8001dc5`, `9aa895d`, `main`) and preview stacks were preserved untouched.

---

## 1. Benchmark Scope & Path Fairness

To avoid conflating single-IP edge rate-limiting with backend capacity, public-edge results and internal backend results are reported separately:

- **Public Nginx Edge (`127.0.0.1:55198`)**: All requests originate from one local loopback host (`$remote_addr`), so production Nginx `limit_req` (`60r/m`, `burst=59 nodelay`) intentionally rate-limits single-IP bursts above 60 requests/minute. Equivalent-path comparison between baseline (`0948061`) and optimised (`feature/scalability-reliability`) is therefore evaluated cleanly up to `50` simultaneous users in a fresh minute window (where all 50 requests fit inside the 60/min single-IP budget) and at `100` users to compare overload handling (`503` vs intentional `429`).
- **Internal Trusted-Proxy Backend (`http://backend:8000`)**: Simulates 100 distinct client IPs (`X-Real-IP` / `X-Forwarded-For` from a container inside `COMPASS_TRUSTED_PROXY_CIDRS`) with `query_requests_per_minute=60` and the per-worker global cap (`480/min`) active.
- **Local limitation**: Simultaneously generating 100 genuine network-level source IPs through the external Nginx listener is not practical on a single local Docker host without disabling production rate limiting or enabling untrusted header spoofing; therefore, 100-distinct-IP scaling is measured on the trusted-proxy backend path while Nginx edge behaviour, anti-spoofing, and 50-user concurrency are measured directly through Nginx.

---

## 2. Reproduced Baseline (`0948061`)

### 2.1 Unmodified `g5_local_load.py` Reproduction (Public Nginx Edge)

| Stage (Users) | HTTP 200 | HTTP 429 | Expected Answers | Client P50 (all) | Client P95 (all) | API P95 | Throughput (req/s) | Stopped |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | 1 | 0 | 1/1 | 138.36 ms | 138.36 ms | 127 ms | 7.07 | No |
| 10 | 10 | 0 | 10/10 | 246.80 ms | 378.49 ms | 348 ms | 26.05 | No |
| 25 | 12 | 13 | 12/25 | 95.01 ms | 404.97 ms | 363 ms | 58.92 | **Yes** |

### 2.2 Full-Stage Extended Baseline (Public Nginx Edge, [baseline_results.json](evidence/baseline_results.json))

| Workload | Requests | HTTP 200 | HTTP 429 | HTTP 503 (`non_json_http_503`) | Correct Answers | P50 / P95 (all, ms) | P50 / P95 (200 only, ms) | Throughput 200 (req/s) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- | ---: |
| 1 user | 1 | 1 | 0 | 0 | 1/1 | 64.01 / 64.01 | 64.01 / 64.01 | 15.45 |
| 10 users | 10 | 10 | 0 | 0 | 10/10 | 163.51 / 219.61 | 163.51 / 219.61 | 44.47 |
| 25 users | 25 | 12 | 13 | 0 | 12/25 | 60.34 / 428.02 | 268.44 / 461.44 | 25.72 |
| 50 users | 50 | 12 | 38 | 0 | 12/50 | 117.49 / 329.78 | 251.56 / 368.81 | 31.21 |
| 100 users | 100 | 7 | 0 | **93** | 7/100 | 402.00 / 1046.68 | 1323.60 / 1397.47 | 4.19 |
| Sustained (20 rps × 10s) | 200 | 18 | 182 | 0 | 18/200 | 20.46 / 106.36 | 106.36 / 395.49 | 1.81 |

Fast HTTP 429 rejections artificially lowered `all`-request medians at 25/50 users; actual HTTP 200 P95 reached `1397.47 ms` at 100 users while Uvicorn `--limit-concurrency 40` dropped 93 connections with non-JSON `503 Service Unavailable`.

---

## 3. Verified Root Causes & Changes Implemented

1. **`RequestBoundary` immediate rejection at 12 slots (`backend/app/main.py`, `backend/app/config.py`)**: Replaced `Semaphore(12)` immediate rejection with configurable bounded concurrency (`max_in_flight_requests=32`), bounded waiting (`max_queued_requests=96`), and explicit wait deadline (`admission_wait_seconds=4.0`), returning JSON `429 request_limit` on queue overflow/rate exhaustion and JSON `503 admission_timeout` (`Retry-After: 2`) on deadline expiry. Preserved `RequestBoundary` class defaults (`12`/`0`) for existing unit test compatibility and sized AnyIO's threadpool limiter in `lifespan`.
2. **Small fixed DB pool (`backend/app/db.py`, `backend/app/evolve.py`)**: Replaced hardcoded `pool_size=5, max_overflow=0` with configurable bounded settings (`db_pool_size=12`, `db_max_overflow=4`, `db_pool_timeout=3.0`, `db_statement_timeout_ms=3000`, `pool_recycle=1800`) and constrained the background worker to `pool_size=2, max_overflow=1`.
3. **DB connections held across external model calls (`backend/app/main.py`, `backend/app/g1_query.py`, `backend/app/g2_query.py`)**: Introduced `ServingFence` and split `prepare_textual`/`finalize_textual` so DB checkouts and `SAFETY_LOCK` are released before `interpret()`, `embed()`, and `select_evidence()`, then re-acquired briefly for response finalization.
4. **Global exclusive lock & synchronous deletes on session writes (`backend/app/conversation.py`, `backend/app/evolve.py`)**: Removed `pg_advisory_xact_lock(7260334)` from `SharedSessions.remember()`, replaced it with atomic per-row `INSERT ... ON CONFLICT (id) DO UPDATE` with conditional JSONB scope merge (`WHERE customer_sessions.corpus = excluded.corpus`), and decoupled expired/overflow cleanup into non-blocking `cleanup_sessions()` (`pg_try_advisory_xact_lock(7260334)`).
5. **Long-held `SAFETY_LOCK` (`backend/app/main.py`)**: Shortened `pg_advisory_lock_shared(SAFETY_LOCK)` to the fast DB/finalization phase only. At finalization, `ServingFence` verifies `ready_release == active`, checks `_suspended_products`, and executes `_verify_final_citations` against `serving_release_members`, `blocked_evidence`, `effective_date`, and `knowledge_items`.
6. **Single-process Uvicorn & `--limit-concurrency 40` (`deployment/compose.release.yaml`)**: Updated release Uvicorn to configurable `--workers ${COMPASS_WEB_WORKERS:-2}` and `--limit-concurrency ${COMPASS_UVICORN_LIMIT_CONCURRENCY:-256} --backlog 2048`.
7. **Proxy peer-IP collapsing & spoofing (`frontend/release.conf`, `backend/app/main.py`)**: Nginx overwrites client-supplied `X-Real-IP`/`X-Forwarded-For` with `$remote_addr`, enforces deployment-wide `limit_req` (`60r/m burst=59 nodelay`, JSON `429`), and balances dynamically across replicas (`resolver 127.0.0.11 valid=5s`). `RequestBoundary._client_ip()` trusts forwarded headers strictly from `COMPASS_TRUSTED_PROXY_CIDRS` (default `[]`; private Docker subnets only in `compose.release.yaml` where `backend` publishes no host ports).
8. **Test-only slow provider & load harness (`backend/app/model_adapters.py`, `evaluation/g5_local_load.py`)**: Added `SimulatedTestProvider` (blocked by `check_mode` and `__init__` unless `provider_mode == "fixture"` and non-`-approved` profile) and extended `g5_local_load.py` with `--continue-on-error`, `--workload`, `--distinct-ips`, `--sustained-rps`, `--sustained-seconds`, and separated `all` vs. `200` percentiles.

---

## 4. Before-and-After Comparison

### 4.1 Equivalent-Path Public Nginx Edge Comparison (Single Loopback Client Host)

| Scenario (Through Nginx) | Baseline (`0948061`) | Optimised (`feature/scalability-reliability`) |
| --- | --- | --- |
| Fresh-minute 50-user burst (`1` + `50` ≤ 60/min limit, [post_nginx_50_equiv.json](evidence/post_nginx_50_equiv.json)) | 12/50 HTTP 200, 38×429 (`Semaphore(12)`), P95_200 `368.81 ms` | **50/50** HTTP 200, **50/50** correct, 0×429, 0×5xx, P50 `1426.71 ms`, P95 `1913.72 ms` |
| Multi-stage cumulative bursts + spoofed `X-Forwarded-For` ([post_nginx_single_ip.json](evidence/post_nginx_single_ip.json)) | 25 users: 12/25; 100 users: 7/100 + **93×503** | 1, 10, 25 users: **100% 200**; 50 users: 24×200 + 26×429 (exact 60/min cap); 100 users: 1×200 + 99×429 (**0×5xx**). Spoofed headers overwritten. |

### 4.2 Trusted-Proxy Backend Capacity (100 Distinct Synthetic Client IPs, `rate=60/min` Active)

| Stage | Baseline (`0948061` Nginx) 200/Total | Optimised `WORKERS=2` Run 1 ([file](evidence/post_multiworker_run1.json)) | Optimised `WORKERS=2` Run 2 ([file](evidence/post_multiworker_run2.json)) | Optimised `--scale backend=2` ([file](evidence/post_multireplica.json)) |
| --- | ---: | --- | --- | --- |
| 1 user | 1/1 (P95 64.01 ms) | 1/1 (103.41 ms) | 1/1 (477.93 ms) | 1/1 (135.33 ms) |
| 10 users | 10/10 (P95 219.61 ms) | 10/10 (P50 167.39 / P95 208.76 ms) | 10/10 (P50 1524.32 / P95 1917.32 ms) | 10/10 (P50 180.13 / P95 233.73 ms) |
| 25 users | 12/25 (13×429) | 25/25 (P50 425.92 / P95 500.60 ms) | 25/25 (P50 474.84 / P95 519.85 ms) | 25/25 (P50 581.40 / P95 719.26 ms) |
| 50 users | 12/50 (38×429) | 50/50 (P50 664.50 / P95 952.69 ms) | 50/50 (P50 336.36 / P95 572.02 ms) | 50/50 (P50 861.67 / P95 1038.75 ms) |
| **100 users** | **7/100 (93×503)** | **100/100** (P50 1054.67 / P95 **1586.83** / P99 1641.70 ms, 56.69 rps) | **100/100** (P50 642.28 / P95 **1379.07** / P99 1393.41 ms, 69.22 rps) | **100/100** (P50 1041.83 / P95 **1394.60** / P99 1468.57 ms, 61.46 rps) |

### 4.3 Single-Worker vs. Multi-Worker & Overload Recovery

- **Single worker (`WORKERS=1`, [post_singleworker.json](evidence/post_singleworker.json))**: 100/100 HTTP 200 at 100 users (P50 `1377.50 ms`, P95 `2505.35 ms`, `38.57 rps`), compared to **1379–1587 ms P95** and **56.69–69.22 rps** with `WORKERS=2`.
- **Overload & recovery (`WORKERS=1`, capacity `32 + 96 = 128`)**: At `160` simultaneous requests ([post_overload.json](evidence/post_overload.json)), **128/160** succeeded with HTTP 200 (P95 `2549.54 ms`) and **32/160** returned graceful JSON HTTP `429` (`request_limit`, `0×5xx`), followed immediately by **25/25** HTTP 200 recovery ([post_recovery.json](evidence/post_recovery.json)).
- **Cross-replica session continuity**: With `--scale backend=2` behind Nginx (`127.0.0.1:55198`), 8 sequential follow-ups for one `session_id` (`652a5253-9e46-408b-87fb-2cf09843caa0`) balanced across `backend-1` and `backend-2` with 100% contextual accuracy.

---

## 5. Targeted 60-Second Sustained Load (20 req/s × 60s = 1,200 Requests)

Executed against `--scale backend=2` (`WORKERS=2` per replica, global capacity `4 × 480 = 1,920 req/min`, [post_sustained_60s.json](evidence/post_sustained_60s.json)):

- **Requests & correctness**: **1,200 / 1,200** HTTP 200 (`0 × 429`, `0 × 5xx`, `0` transport errors), **1,200 / 1,200** semantically correct (`20.00 req/s`).
- **Latency**: P50 **78.41 ms**, P95 **641.56 ms**, P99 **1,203.74 ms** (API P95 **604 ms**).
- **Database peak (`pg_stat_activity`, 12 samples)**: `max_total = 41` (`max_connections = 100`), `max_active = 5`, **`max_lock_waits = 0`**.
- **Peak container resources (`docker stats`)**: `backend-1` `114.35%` CPU / `424.6 MiB`; `backend-2` `82.39%` CPU / `420.2 MiB`; `db-1` `260.75%` CPU / `323.9 MiB`; `worker-1` `2.21%` CPU / `185.8 MiB`; `frontend-1` `0.0%` CPU / `12.93 MiB`.
- **Immediate post-sustained recovery through Nginx (`127.0.0.1:55198`)**: `1/1` (`61.96 ms`) and `10/10` (`P95 129.32 ms`) HTTP 200, 100% correct answers.

---

## 6. Simulated Slow-Provider Results (`300 ms` Artificial Latency)

With `COMPASS_SIMULATED_TEST_PROVIDER=true`, `COMPASS_SIMULATED_PROVIDER_LATENCY_MS=300`, `db_pool_size=4`, `db_max_overflow=0`, `pool_timeout=0.5s`, `WORKERS=1` ([post_slow_provider.json](evidence/post_slow_provider.json)):

- `1` user: **1/1** (421.84 ms); `10` users: **10/10** (P95 565.01 ms); `25` users: **25/25** (P95 721.60 ms); `50` users: **50/50** (P50 680.21 ms, P95 1,057.95 ms, `44.83 rps`). Zero pool timeouts despite `db_pool_size=4 < 50` concurrent requests.
- `SimulatedTestProvider` is strictly test-only and is not a measurement of real OpenAI latency or quotas.

---

## 7. Safety Review & Regression Verification

- **Safety audit**:
  - `check_mode()` fails closed (`503 ProviderUnavailable`) if `simulated_test_provider=True` is combined with `provider_mode != "fixture"` or `*-approved` profiles.
  - `ServingFence` verifies `ready_release == active` (returning `503 unavailable` if no active release remains, or `abstained` if superseded), re-checks `_suspended_products`, re-runs `_verify_final_citations`, skips `sessions.remember()` when finalization rejects invalidated citations, and guarantees rollback/unlock/close in `finally` on exceptions and cancellations.
  - `COMPASS_TRUSTED_PROXY_CIDRS` defaults to `[]`; in `compose.release.yaml`, `backend` publishes no host ports (`ports: !reset []`) and Nginx overwrites untrusted `X-Real-IP`/`X-Forwarded-For` with `$remote_addr`.
  - **Aggregate DB pool budget**: `replicas × workers × (db_pool_size + db_max_overflow) + worker_pool (3) <= 100` (`2 × 2 × 16 + 3 = 67 <= 100`). Larger replica counts must reduce `db_pool_size`/`db_max_overflow` or increase PostgreSQL `max_connections`.
- **Backend `pytest` (55 passed, 0 failed, 0 skipped)** on isolated DBs:
  - Existing cohorts (`31` G0/G1/G5/DB-errors + `9` G2 + `3` G3 + `6` G4 = **49 passed**).
  - New concurrency & safety cohort ([test_scalability.py](../../../backend/tests/test_scalability.py) = **6 passed**): bounded queueing & overload recovery, `503 admission_timeout` & anti-spoofing, concurrent `SharedSessions` updates (identical + distinct + product switch), slow-provider pool isolation + timeout/transient failure recovery + `-approved`/`live` rejection, in-flight quarantine & release activation withholding, and genuine wall-clock 24h freshness expiration mid-flight.
- **Browser & release verification**:
  - Edge Playwright [g4.spec.ts](../../../frontend/tests/g4.spec.ts) **passed (`1 passed (7.4s)`)** against the 2-replica Compose release stack (`127.0.0.1:55198`), confirming CSP `frame-ancestors 'self'`, persisted citation rendering, monitor dashboard, and `403` RBAC on refresh.
  - Frontend TypeScript + Vite production build (`npm run build`) succeeded inside `frontend/Dockerfile.release`; `verify_release_workflow.py` verified `/readyz`, customer answers/abstentions, `422 sensitive_input`, and `403` admin RBAC.
  - `python -m compileall` and `git diff --check` passed.
- **Ruff limitation**: `ruff` lint/format could not execute because `ruff` is not declared in `backend/pyproject.toml`, no `ruff.exe` binary is present in `backend/.venv` or local caches, and offline/sandboxed `uvx` cannot fetch `ruff` from PyPI.

---

## 8. Reproduction Commands

From the repository root on branch `feature/scalability-reliability` (after copying `.env.example` to `.env` with a disposable `POSTGRES_PASSWORD`, `COMPASS_RETRIEVAL_PROFILE=g4-local`, `COMPASS_PROVIDER_MODE=fixture`, and `COMPASS_ADMIN_ROLE_TOKENS` configured):

```powershell
# 1. Start the 2-replica production-style Compose stack on http://127.0.0.1:5173
docker compose --env-file .env -f compose.yaml -f deployment/compose.release.yaml `
  --profile app --profile evolve up -d --build --scale backend=2 --wait

# 2. Equivalent-path public Nginx single-IP burst (50 <= 60/min per-IP budget)
backend\.venv\Scripts\python.exe evaluation/g5_local_load.py `
  --origin http://127.0.0.1:5173 --continue-on-error --workload mixed --levels 1 50

# 3. Trusted-proxy 100-distinct-IP burst + 60s sustained 20 req/s workload
docker compose --env-file .env -f compose.yaml -f deployment/compose.release.yaml `
  --profile app run --rm --no-deps -T -v "${PWD}\evaluation:/eval:ro" `
  backend python /eval/g5_local_load.py --origin http://backend:8000 --allow-docker-service `
  --continue-on-error --workload mixed --distinct-ips --levels 1 10 25 50 100 `
  --sustained-rps 20 --sustained-seconds 60
```

---

## 9. Remaining External Dependencies & Git Status

- **External dependencies**: Organiser-approved AU Bank sitemap/domain scope, OpenAI project credentials/model IDs, human financial rule review, independent held-out evaluation adjudication, and AWS Mumbai (`ap-south-1`) sandbox provisioning/cost/load testing remain open.
- **Git status**: Verified local checkpoint committed on `feature/scalability-reliability` (based on `0948061`). `main`, `feature/ui-ux-refinement` (`1d9a053`, `8001dc5`), and `feature/g4b-live-integration` (`9aa895d`) remain untouched; no merges or pushes were performed.
