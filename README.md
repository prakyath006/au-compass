# AU Compass

**An Evidence-Driven, Self-Updating Banking Knowledge Engine**

*Compile. Verify. Evolve.*

| | |
| --- | --- |
| Hackathon | AUreka 2026 by AU Small Finance Bank |
| Problem statement | PS-01 – AI Discovery Challenge |
| Team | Prompt Pirates |
| Team members | Prakyath Nandigam, Rahul Bind and Chandramuhilan M |

## Overview

AU Compass answers banking product questions from versioned evidence. The customer assistant asks for missing details, cites the source of supported claims, and abstains when applicable evidence is unavailable. The same application provides an embeddable widget and a role-protected Knowledge Operations dashboard.

## Core innovations

- **Compile** converts selected product facts and rules into structured, versioned records tied to source excerpts. Executable rules require human approval.
- **Verify** checks material claims, numerical values, and applicability against approved evidence before presenting an answer.
- **Evolve** detects source changes, withdraws affected critical facts, and stages updated knowledge releases for regression testing and approval.

## Stack

| Area | Technologies |
| --- | --- |
| Backend and workers | Python 3.11 or 3.12, FastAPI, Pydantic |
| Storage and retrieval | PostgreSQL, native full-text search, pgvector |
| Frontend | React and TypeScript |
| Local development | Docker Compose and offline fixtures |
| Model providers | OpenAI and Amazon Bedrock adapters with runtime authorisation and persistent spend controls |
| Deployment | Docker Compose and Nginx, with a private single-host AWS Mumbai rehearsal |

## Development status

The public setup uses synthetic sources. The private AWS rehearsal verified a four-source offline AU Bank release with 175 evidence chunks and four reviewed executable rules. Approved evidence has a 24-hour capture freshness window. The bank release requires manual recapture and review. The [fresh three-arm held-out comparison](evaluation/reports/p0-2/FINAL_COMPARATIVE.md) used blinded, AI-assisted adjudication. The controlled competition demo selects normalization OFF. See the [implementation status](docs/implementation-status.md), [offline capture setup](data/README.md), and [development benchmark](evaluation/reports/live-product/OFFLINE_BANK_BENCHMARK.md).

## Run locally

Use Docker Compose, or use a local PostgreSQL server with Python 3.11 or 3.12, `uv`, and Node.js 22.12+ or 24 LTS. Copy `.env.example` to `.env` and replace the database password placeholder in both values with the same random URL-safe value. Set `COMPASS_DB_PORT=55433` in `.env` if a local service already uses `5432`. In that case, update the port in `COMPASS_DATABASE_URL` for host-mode commands.

Run the full development stack from the repository root.

```sh
docker compose --profile app up --build
```

Open `http://127.0.0.1:5173`. Try `What is the minimum balance for Bramble Savings?` and `What is the overdraft interest rate for Bramble Savings?`. The cited `example.invalid` URLs identify synthetic fixture documents.

For host-mode development, use `docker compose up -d db` or point `COMPASS_DATABASE_URL` at a dedicated local PostgreSQL database. Start the backend from `backend/`.

```sh
uv sync --locked --python 3.12
uv run --locked alembic upgrade head
uv run --locked python -m app.ingestion ../fixtures/synthetic
uv run --locked uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

In a second terminal, start the UI from `frontend/`.

```sh
npm ci
npm run dev
```

Use `curl` (`curl.exe` in Windows PowerShell) to check the backend.

```sh
curl http://127.0.0.1:8000/healthz
curl http://127.0.0.1:8000/readyz
```

`/healthz` reports process liveness. `/readyz` checks whether the fixture database has an active release. In the G0 profile, selecting `live` returns HTTP 503 for readiness and queries. OpenAPI is available at `http://127.0.0.1:8000/docs`.

### Checks

- After running migrations and ingestion on a dedicated test database, run `uv run --locked pytest -q` from `backend/`. The suite checks idempotent ingestion and exercises real PostgreSQL queries.
- From `frontend/`, run `npm run build` for TypeScript and bundling checks. With both application servers running, run `npm test`. Use `npx playwright install chromium` for a local Playwright browser, or set `COMPASS_BROWSER_CHANNEL=msedge` to reuse an installed Microsoft Edge.
- Stop the Compose stack with `docker compose --profile app down`.

See [requirements](docs/requirements.md), [architecture](docs/architecture.md), [decisions](docs/decisions.md), and [implementation status](docs/implementation-status.md).

## G1 local ingestion and retrieval

Point `COMPASS_DATABASE_URL` at a dedicated local PostgreSQL database with pgvector available. From `backend/`, run the migration and load the fictional sitemap corpus.

```sh
uv sync --locked --python 3.12
uv run --locked alembic upgrade head
uv run --locked python -m app.content ../fixtures/g1/manifest.json --fixtures ../fixtures/g1
uv run --locked python -m app.retrieval_eval ../evaluation/datasets/g1/development.json
```

Set `COMPASS_RETRIEVAL_PROFILE=g1-local` and `COMPASS_PROVIDER_MODE=fixture` before starting FastAPI to use this corpus. Try `What is the rural monthly balance for Cedar Current?` in the existing React client. Use `COMPASS_BROWSER_PROFILE=g1` to run its G1 Playwright scenario. The `g0` profile still uses the original fixture release and answer behavior.

Approved-source crawling requires a separate manifest with confirmed scope and an approval reference, plus `COMPASS_ALLOW_LIVE_CRAWL=1`. The repository includes no approved live scope. Provider calls require `g1-approved`, `live`, `COMPASS_ALLOW_PROVIDER_CALLS=true`, an explicit `COMPASS_PROVIDER`, both model IDs and the embedding dimensions. Use `COMPASS_OPENAI_API_KEY` for OpenAI or the organiser-approved AWS credential chain and `COMPASS_AWS_REGION` for Bedrock. Bedrock embedding requests use the Titan Text Embeddings V2 request format. Once calls are authorised, run `python -m app.model_adapters --canary` to test one embedding and one evidence selection on inert text. Then run `python -m app.search` to populate the approved release's cache before enabling live queries. The separate `g1-approved` and `deterministic-only` configuration uses excerpts without model calls. See the [G1 report](evaluation/reports/g1/REPORT.md) for scope and evidence.

## G2 local compiler and reasoning

Use an isolated Compose project with pgvector and set `COMPASS_RETRIEVAL_PROFILE=g2-local` and `COMPASS_PROVIDER_MODE=fixture`. Run `docker compose --profile app up --build`. The initializer migrates the database, ingests the synthetic sources, and applies only approvals pinned in `fixtures/g2/reviews.json`. The approved fixtures and the local reviewer command operate on the active synthetic release.

Try `Compare Juniper Savings and Maple Savings` or `Am I eligible for Juniper Savings for an urban branch and online application?`. The API also accepts an optional `intent` and an `assessment` object. The assessment can hold age, monthly balance, fixed deposit, existing-customer status, branch category, application channel, customer category, maximum minimum balance, and a requested benefit. Use decimal strings for money and JSON booleans for existing-customer status. Omitted inputs remain unknown. `execution_traces` is an additive response field for applicable assessments. Results describe the indexed fictional products and indicate published conditions only.

Run `python -m app.compiler compile <candidate-file>` or `python -m app.compiler review <item-id> <approved|rejected|revoked> --reviewer <name> --rationale <reason>` from `backend/` with local database credentials. See the [G2 report](evaluation/reports/g2/REPORT.md) for verification and comparison commands.

## G3 local knowledge operations

In your ignored `.env`, set `COMPASS_PROVIDER_MODE=fixture`, `COMPASS_RETRIEVAL_PROFILE=g3-local`, and `COMPASS_ADMIN_TOKEN` to a locally generated random secret of at least 32 characters. Set `COMPASS_WIDGET_HOSTS=http://127.0.0.1:55179` to permit the integration demo host. Start Compose with both profiles.

```sh
docker compose --profile app --profile evolve up --build -d --wait
```

Use a disposable Compose project and free ports for a clean rehearsal. The worker uses the synthetic URL inventory, records refresh attempts and schedules a run at startup and when the latest job reaches 24 hours. Open `http://127.0.0.1:5173/?admin=1` to enter the local administrator token, inspect changes, review exact candidate rules and activate an eligible release. The token stays in browser memory. This local shared credential gives one operations role. A deployed instance needs operator identity, scoped roles, TLS and managed secrets.

From the repository root, make the same secret available as the `COMPASS_ADMIN_TOKEN` environment variable and run `python evaluation/g3_demo.py --base http://127.0.0.1:8000` against a newly seeded database. The `--keep-updated` option pauses before the removal case for browser capture. Run again with `--removal-only` afterwards. The demonstration deliberately quarantines fixture versions as it progresses.

### Widget integration

Serve `frontend/integration` on a separate allowlisted origin with `python -m http.server 55179 --bind 127.0.0.1 --directory frontend/integration`. The example page references the verification frontend on port `55176`. Set the two script origins to `http://127.0.0.1:5173` when using the default Compose ports.

```html
<script defer src="http://127.0.0.1:5173/widget/v1.js"
        data-app="http://127.0.0.1:5173/"
        data-label="Open AU Compass"></script>
```

The iframe calls `/api/v1` through its own origin by default. For local testing with a separate backend, add `data-api` with the API origin, allow that exact origin in `VITE_COMPASS_WIDGET_API_ORIGINS`, and allow the widget frontend origin in backend CORS. Backend CORS currently accepts explicit loopback origins. In deployed settings, apply `Content-Security-Policy: frame-ancestors` on the widget frontend for the same exact host origins as `COMPASS_WIDGET_HOSTS`. The host CSP should allow the frontend origin in `script-src` and `frame-src`. Delegate microphone access to the frontend origin only when voice is enabled and the browser requires delegation. The widget requires no provider keys or customer login. Admin operations use a separate bearer token. The interface shows network errors, abstentions, and the unavailable transcription state. The host page and iframe communicate through the embed configuration only. Review the [G3 execution report](evaluation/reports/g3/REPORT.md).

## G4 release rehearsal

Use an ignored environment file with `COMPASS_RETRIEVAL_PROFILE=g4-local`, `COMPASS_PROVIDER_MODE=fixture` and a disposable `POSTGRES_PASSWORD`. Add `COMPASS_ADMIN_ROLE_TOKENS` as a JSON mapping only if using the local operations console. Each enabled role needs a unique random value of at least 32 characters.

```sh
docker compose --env-file .env -f compose.yaml -f deployment/compose.release.yaml --profile app --profile evolve up --build -d --wait
```

The release frontend serves the production bundle at `http://127.0.0.1:5173`. Use `/readyz` to check service readiness. Use a new Compose project or alternate frontend port when the development stack is running. The [integration runbook](docs/g4-integration.md), [AWS deployment plan](deployment/aws/README.md), and [G4 report](evaluation/reports/g4/REPORT.md) cover approved scope, providers and evidence.

G4B uses OpenAI for live integration when organiser access is available. Follow the [live integration runbook](LIVE_INTEGRATION_RUNBOOK.md) for scope confirmation, model checks, review and benchmarking.

## Licensing

The team-owned AU Compass source is licensed under the [GNU Affero General Public License v3.0 only](LICENSE) (`AGPL-3.0-only`). The team confirmed the publication rights for this release. The complete AUreka-specific intellectual property terms could not be independently verified.

PyMuPDF is available under AGPLv3 or a commercial Artifex licence. Psycopg and its binary package use LGPLv3. See the [third-party dependency notices](THIRD_PARTY_NOTICES.md) for upstream terms and distribution obligations. The tracked fixtures and rehearsal cases use synthetic banking content. Organiser materials, banking trademarks, and restricted data require separate permission for reuse.

## Collaborating

- Update your local `main` from `origin` before creating a short-lived `feature/...` branch.
- Keep commits focused and open a pull request into `main` for teammate review.
- Run the checks relevant to your change before merging. Keep credentials and the local `references/` directory out of Git.
- Follow [CONTRIBUTING.md](CONTRIBUTING.md) for the full workflow.
