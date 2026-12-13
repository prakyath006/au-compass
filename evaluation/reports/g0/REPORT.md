# AU Compass G0 execution report

**Closure verdict · PASS.** The existing Compose stack ran end to end on PostgreSQL 18.7 with pgvector 0.8.7. The closure pass resolved the infrastructure verification gap and one evidence-scope defect.

## Executive summary

The G0 application first ran end to end on native PostgreSQL on 13 December 2026. Five synthetic documents went through fixture ingestion into PostgreSQL. The running FastAPI service returned a cited excerpt for a supported question and its paraphrase, and abstained on missing evidence for a known product. React displayed those outcomes through real HTTP requests. G0 verification used fictional products and local data only.

## Environment and startup

| Component | Observed environment |
| --- | --- |
| Repository | `main` at `0527f8efb42f04ba1871b3e45602ab9e32049083` before G0 changes |
| Python | System default 3.14.6. The project used available CPython 3.12.10 with `uv` 0.11.28. |
| Frontend tooling | Node.js 24.17.0, npm 12.0.1, Vite 7.3.8, installed Microsoft Edge |
| PostgreSQL | Native 18.4, an existing service on `5432`, and an isolated G0 cluster on loopback `55432` |
| Docker on initial run | CLI 29.6.2 and Compose 5.3.1. The Windows daemon named pipe was absent. Compose configuration validation passed. |
| Host capacity | Approximately 203.5 GiB of free `C:` disk space, 13.7 GiB memory total and 3.1 GiB available during inspection |

Initialising with `initdb` inside the sandbox failed on Windows restricted-token and path handling. Running the installed binaries in the normal Windows session succeeded. `initdb` used SCRAM authentication, UTF-8, and an ignored password file. `pg_ctl start` bound the isolated cluster to `127.0.0.1:55432`. `createdb` created `au_compass_g0_final` inside that cluster for the final migration pass. The existing PostgreSQL service was left alone.

The following commands ran from `backend/` with `COMPASS_PROVIDER_MODE=fixture` and `COMPASS_DATABASE_URL` pointing to the isolated database. The URL contained a generated local password and is omitted from the record.

```powershell
uv lock --python 3.12
uv sync --locked --python 3.12
& .venv/Scripts/python.exe -m alembic upgrade head
& .venv/Scripts/python.exe -m app.ingestion ../fixtures/synthetic
& .venv/Scripts/python.exe -m app.ingestion ../fixtures/synthetic
& .venv/Scripts/python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

`npm.cmd install --no-fund --no-audit` generated `frontend/package-lock.json`. `npm.cmd run dev` served the UI on `127.0.0.1:5173`. `/healthz` returned HTTP 200 with `status=ok`. `/readyz` returned HTTP 200 with `status=ready`, `database=ready`, `mode=fixture`, and the active release below. `docker compose --env-file .env.example --profile app config --quiet` exited zero on the initial run.

## Specification and architecture decisions

The official brief takes precedence over the slide appendix on cloud operations and requires refresh of the entire authorised corpus within 24 hours, with monitored admin-triggered refresh. The brief also requires approved-source answers, contextual follow-ups, official routing, a practical embed, reproducible evaluation, and third-party disclosure. The participant guide governs AWS access, regional restrictions, budget and cleanup. G0 covers the synthetic foundation. Prakyath Nandigam proposes primary implementation ownership. Teammate assignments require confirmation. The [decision log](../../../docs/decisions.md), [diagrams](../../../docs/architecture.md) and [coverage matrix](../../../docs/requirements.md) record the audit.

Slides 4–9 retain the three design commitments. Compile proposes typed, scoped rules that require evidence and reviewer approval. Verify checks applicability, claims and numbers against retrieved evidence. Evolve traces changes, revokes stale facts and publishes reviewed releases atomically. G0 supplies persistence, initial release membership, evidence retrieval and abstention for this work. The organiser's Phase 4 encompasses prototype delivery. Slide 15's Foundation, Differentiation and Integration stages map to G0–G1, G2–G3 and G3–G6 respectively. G3 bridges knowledge lifecycle and integration work. The internal schedule retains the committed capabilities and records the 24-hour refresh as an explicit G4 exit criterion. The 20 December planning date and the deck's timing do not replace portal confirmation.

G0 uses one PostgreSQL database, deterministic scope checks, database-native FTS, and exact evidence excerpts. A separate ingestion command seals the first release in one transaction. Provider mode is explicit. Readiness and queries return HTTP 503 in `live` mode because live adapters are pending. No external model was invoked.

## Database and HTTP evidence

| Database check | Observed result |
| --- | --- |
| Alembic revision | `0001_g0` |
| Sources / immutable versions | 5 / 5 |
| Chunks / evidence records | 10 / 10 |
| Active releases / release members | 1 / 5 |
| Second ingestion | `Already active` with identical release ID and row counts |
| Full-text index | `chunks_search`, GIN on a generated English `tsvector` |
| `vector` extension | Unavailable on native PostgreSQL. The migration opts in when the extension is available. |

Active release `fixture-64fb14ade47604527e7150753752b7cd0064f4fcffd23f8dbb56e6d4312677b9`.

The following sanitised fields come from actual HTTP responses. Both successful phrasings resolved to the same evidence ID, version and locator. Integration tests additionally joined the citation to its exact excerpt in the immutable source snapshot and active release. The source timestamp is when the synthetic fixture was first loaded.

| Query | Actual result |
| --- | --- |
| What is the minimum balance for Bramble Savings? | HTTP 200, `answered`. “Bramble Savings requires a minimum monthly average balance of INR 1,200.” Request `07248073631f4fa18d31bc1dd52137ad`. |
| How much balance do I need to maintain in Bramble Savings? | HTTP 200, `answered`, same excerpt. Request `2d5906067a4e434ea8eacd3de69bad2e`. |
| What is the overdraft interest rate for Bramble Savings? | HTTP 200, `abstained`. “The synthetic sources do not support an answer to this question.” Zero citations and claims. Request `799f93c3372d459bb4ccd6659e131fd3`. |

Supported responses contained one informational claim linked to citation `5`, URL `https://example.invalid/bramble-savings/overview`, locator `Minimum monthly balance`, source version `50a25d68010617db035e34183298e14ec1b1a4bbcac4bfdeb4a19a44c1d40319`, and `checked_at` `2026-12-13T18:09:42.922013Z`. The answer and claim are the exact citation excerpt.

## Initial frontend and test evidence

| Check | Result |
| --- | --- |
| `python -m pytest -q` in the project venv against PostgreSQL | 14 passed, 0 failed, 0 skipped |
| `npm.cmd test -- --reporter=line` with `COMPASS_BROWSER_CHANNEL=msedge` | 3 passed, 0 failed, 0 skipped |
| `npm.cmd run build` | TypeScript check and Vite production build passed |
| Ruff check and format check | Passed |

The browser tests covered the loading state, exact evidence and provenance, abstention and the redacted error state. The loading test delayed delivery of the actual backend response so the state could be observed. The rendering-specific test inserted inert markup into a real response’s evidence field and verified it displayed as literal text. The latter tests rendering safety independent of the database evidence test.

## Acceptance checklist

| # | Criterion | Result and evidence |
| --- | --- | --- |
| 1 | Actual database migration | Pass. `alembic_version` contains `0001_g0` on PostgreSQL 18.4. |
| 2 | Fixture ingestion | Pass. Five sources, ten chunks and evidence rows, one active release. |
| 3 | Idempotent repeat | Pass. Repeated CLI run and pytest kept the ID and row counts stable. |
| 4 | Supported query retrieves evidence | Pass. Two supported topics and two products exercised in pytest, with the Bramble balance case verified over HTTP. |
| 5 | Paraphrase | Pass. Direct HTTP requests returned the same evidence ID and version. |
| 6 | Material claim provenance | Pass. Pytest joined each supported response to its exact excerpt in the stored snapshot. |
| 7 | Unknown query abstains | Pass. Pytest verified absence of citations and claims. |
| 8 | Known product, unknown attribute abstains | Pass. Verified over HTTP and in pytest, including out-of-scope qualifiers. |
| 9 | Controlled invalid requests | Pass. Pytest checked payload length, invalid schema, oversized bodies, CORS and generic exception handling. |
| 10 | Sensitive input excluded from persistence and logs | Pass. Pytest checked rejection before retrieval, checked structured logs and database text, and verified the value was not echoed. |
| 11 | Explicit live failure | Pass. Real-database integration tests returned HTTP 503 and no citations with `live` selected. |
| 12 | Browser uses the backend | Pass. Playwright reached FastAPI through the Vite proxy and checked the release returned by PostgreSQL. |
| 13 | UI states and safe rendering | Pass. Playwright verified loading, answer, evidence, abstention, validation error, and literal source markup. |
| 14 | References and credentials excluded | Pass. Git ignore checks covered `references/`, `.env`, and the ignored local password file. The candidate-file review found no credential signatures. |

## Files and Git status

- Updated `.gitignore`, `README.md` and the ownership paragraph in `MASTER_SPEC.md`.
- Added `.env.example`, `compose.yaml`, Python application modules and tests under `backend/`, Alembic configuration and migration, and `backend/uv.lock`.
- Added the React/TypeScript/Tailwind client, Vite and Playwright configuration, browser tests, and `frontend/package-lock.json`.
- Added container build definitions, five labelled fixture documents, the four requested engineering documents, and this report.
- Final `git diff --stat` for tracked files showed 3 files changed, 56 insertions and 4 deletions. The 39 untracked project files include the G0 application, tests, fixtures, container setup and documentation. All remain in the local `main` working tree, with an empty index and `HEAD` at `0527f8efb42f04ba1871b3e45602ab9e32049083`.
- The final file review and credential-signature scan covered 43 Git-visible files. Ignore checks excluded organiser references, `.env`, the generated Compose environment, the native test cluster and its logs, and browser test artifacts.

## G0 closure verification

The Linux Docker Desktop engine was reachable as version 29.6.2 through `desktop-linux` in the normal Windows session. Compose started the existing services under the isolated project name `au-compass-g0-closure`. A local ignored override mapped PostgreSQL, FastAPI and React to loopback ports `55433`, `58000` and `55173` respectively while the native services remained on their original ports. The generated Compose password and port override are under ignored `tmp/` files. The native PostgreSQL service, unrelated containers and existing volumes were preserved.

The full `up -d --build --wait --wait-timeout 120` run exited zero. The database was healthy, the one-shot initializer exited zero, and both app services were running. This was the command from the repository root.

```powershell
docker --context desktop-linux compose -p au-compass-g0-closure `
  --env-file tmp/g0-closure-compose/closure.env `
  -f compose.yaml -f tmp/g0-closure-compose/ports.yaml --profile app `
  up -d --build --wait --wait-timeout 120
```

| Closure check | Execution evidence |
| --- | --- |
| PostgreSQL and pgvector | The container ran PostgreSQL 18.7. The `vector` extension was available at 0.8.7 before migration. `pg_extension` confirmed 0.8.7 installed after migration, and distance between identical SQL `vector` values was zero. Application retrieval still uses native FTS. |
| Migrations and repeat ingestion | The Compose initializer exited successfully and activated the same release hash as native. `alembic_version` read `0001_g0`. Re-running the container initializer reported `Already active` and kept 5 sources, 5 versions, 10 chunks, 10 evidence rows, 1 active release and 5 members. |
| Real retrieval and provenance | Reviewed the retrieval SQL and response construction. Product names come from release-member chunks and the response quotes the database row. Fixed English topic rules define the G0 scope. A direct SQL join independently resolved citation `5` to the active release, the exact excerpt in the immutable JSON snapshot, the canonical fixture URL, locator and source hash. |
| Docker HTTP | `/healthz` and `/readyz` returned HTTP 200. The minimum-balance request `06ef92dfb7c64cbd8191754d1636a0c4` and its paraphrase returned the same citation `5` in the active release. Overdraft interest, opening balance, opening fee, and an unrelated query each abstained without claims or citations. The UI returned HTTP 200, and its proxy returned the same citation as the direct API. |
| Sensitive-input HTTP probe | Synthetic account-number input returned HTTP 422. Request `354df9a07c1f4fafa8558087d3ef57a4` logged the request ID, status, route and timing. The synthetic marker was absent from the response and both API and PostgreSQL container logs. The backend test verified that this class of input is rejected before retrieval and absent from stored content. |
| Live-mode isolation | A separate process using the backend container image ran with explicit `live` mode and no model setup. `/readyz` and `/api/v1/query` each returned HTTP 503, `mode=live`, and no fixture release or citations. |
| Regression and safety tests | The backend suite passed on both native and container PostgreSQL. Each run had 16 passed, 0 failed and 0 skipped. The tests covered early sensitive-input rejection, omission from database content and application logs, and controlled API errors. Ruff and the format check passed. |
| Browser and frontend build | All 3 Edge Playwright tests passed against the Compose frontend with 0 failures and 0 skips. The TypeScript and Vite build passed inside the frontend container. |

### Corrected scope defect

The original API answered unsupported opening-balance and opening-fee questions with the monthly minimum and monthly service charge because `opening` was treated as a generic question word. Removed it from generic matching and added those two cases to the existing abstention test. Both now abstain without citations. The explicit opening-requirements pattern still returns the documented eligibility excerpt, and ordinary monthly balance questions still return their cited excerpt.

## Remaining blockers and G1 readiness

There are no open G0 acceptance blockers. The native PostgreSQL installation still lacks pgvector, which is verified on the supported Compose path. G0 answers a narrow set of English queries about explicitly named fictional products. The scope excludes conversational memory, embeddings, live generation, multilingual and voice operation, authorised bank ingestion and refresh, and production-grade security. These runs establish local fixture behavior.

G0 provides the engineering baseline for G1. Approved-source ingestion and live-provider verification remain gated on organiser confirmation of URL scope, source precedence and model access. G1 work has not started.
