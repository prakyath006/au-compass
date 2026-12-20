# AU Compass

**A verifiable banking knowledge assistant.** AUreka Hackathon · Theme 1, Knowledge Assistant · Team Prompt Pirates.

[Open the live demo](https://hold-examples-focus-harvard.trycloudflare.com) · [Open the embedded widget](https://hold-examples-focus-harvard.trycloudflare.com/?embed=1) · [View the widget loader](https://hold-examples-focus-harvard.trycloudflare.com/widget/v1.js) · [Browse the exact application release](https://github.com/prakyath006/au-compass/tree/1a23a3369544ab769f2e015557412e5d6aa4dba1)

Banking information is spread across product pages, FAQs, and schedules. The right answer can depend on branch category, product rules, or details the customer has yet to provide. AU Compass uses approved, versioned evidence to answer selected questions, show what supports the answer, and ask for details or abstain when the evidence is insufficient.

The temporary competition demo covers selected questions about **AU Value Savings Account**, **AU Fixed Deposits**, and **AU LIT Credit Card**. Its serving configuration uses deterministic answers and approved evidence with paid inference disabled.

## Try the demo

- “What is the annual fee for AU LIT credit card?” Open the source panel to see the excerpt, source link, and check date.
- “What is the minimum monthly balance for AU Value Savings Account?” Compare the urban and core branch conditions.
- “Am I eligible for AU Value Savings Account? I am 25 years old, an Indian citizen, at a core branch. My monthly balance is INR 6000 and my fixed deposit is INR 0.” The assessment is indicative. AU Bank makes the account-opening decision.
- “What are AU Bank’s cryptocurrency custody fees?” The demo abstains when it lacks approved evidence.

| Customer landing page | Cited annual-fee answer |
| --- | --- |
| ![Public demo landing page with the scoped product starters](docs/screenshots/demo-landing.png) | ![Public demo conversation with the AU LIT annual-fee answer and Sources control](docs/screenshots/demo-chat.png) |

Screenshots show the deployed customer interface. The versioned widget loader and a [local embedding example](frontend/integration/demo.html) are included in the repository. A deployment must allowlist the embedding origin for iframe use.

## How it works

```mermaid
flowchart LR
    Browser["Customer browser<br/>React + Vite or embedded widget"] --> Edge["Public HTTPS tunnel<br/>Nginx reverse proxy"]
    Edge --> API["FastAPI<br/>Input safety and query planning"]
    API --> Resolve["Approved-evidence retrieval<br/>and deterministic rules"]
    Resolve --> Verify["Evidence verification<br/>Cite, clarify, or abstain"]
    Resolve <--> Release[("PostgreSQL + pgvector<br/>Active knowledge release")]
    Sources["Approved source captures"] --> Worker["Knowledge worker<br/>Extract, compile, and stage"]
    Worker --> Review["Private Knowledge Operations<br/>Review, then authorize publication"]
    Review --> Release
```

The demo uses a single AWS EC2 host in Mumbai. The public entry point serves the customer interface and permitted customer API routes. The database, worker, and administration are private.

1. **Compile.** Capture approved sources, retain exact excerpts and document locators, and compile validated financial conditions into typed rule candidates. Savings eligibility and card fee checks can execute reviewed rules.
2. **Verify.** Plan the query, look up applicable evidence within the active release, and check financial claims against the source and rule scope. Show citations or request missing details. Withhold requested information when evidence is inapplicable, stale, or unavailable.
3. **Evolve.** Stage updated knowledge for review and atomically activate an eligible release after a separate publish action. Quarantine affected evidence when freshness or integrity checks fail. Rollback is gated on release eligibility.

| Layer | Technology |
| --- | --- |
| Customer interface and widget | React, TypeScript, Vite, versioned iframe loader, browser Web Speech API |
| API and knowledge processing | Python, FastAPI, Pydantic, Alembic, Docker Compose |
| Data and retrieval | PostgreSQL full-text search, pgvector, versioned evidence and rules |
| Competition deployment | Nginx, public HTTPS tunnel, private services on AWS EC2 Mumbai |

Text supports English, Hindi, and Hinglish options. Voice offers English and Hindi in supporting browsers. It prefers on-device recognition and requests consent before browser-managed speech that may process audio externally. Users can edit the transcript before sending it. Physical microphone transcription remains independently unverified.

## Run locally with synthetic data

Install Docker with Compose v2. Clone this repository and copy [`.env.example`](.env.example) to `.env` (`Copy-Item .env.example .env` in PowerShell). Replace the database password placeholder in both settings with the same disposable URL-safe value. Keep `.env` out of Git.

```sh
git clone https://github.com/prakyath006/au-compass.git
cd au-compass
cp .env.example .env
# Edit the two database password placeholders before starting.
docker compose --profile app up --build -d --wait
```

Open `http://127.0.0.1:5173` and ask “What is the minimum balance for Bramble Savings?” The local fixture uses fictional products and `example.invalid` citations. Stop it with `docker compose --profile app down`. See the [integration guide](docs/g4-integration.md) for the local release and widget setup and the [offline ingestion guide](data/README.md) for the reviewed knowledge workflow.

| Setting | Safe local value or guidance |
| --- | --- |
| `POSTGRES_PASSWORD` | Generate a disposable URL-safe local password. |
| `COMPASS_DATABASE_URL` | `postgresql+psycopg://compass:LOCAL_PASSWORD@127.0.0.1:5432/compass` for host-mode commands. Replace `LOCAL_PASSWORD`. Compose configures its internal connection separately. |
| `COMPASS_RETRIEVAL_PROFILE` | `g0` for the default fixture setup. |
| `COMPASS_PROVIDER_MODE` | `fixture` for local development. Provider credentials are unnecessary. |
| `COMPASS_DB_PORT` | Optional host port override, such as `55433`. Match the port in the host-mode database URL. |

### Tests

Use a disposable fixture database. For host-side backend checks, install Python 3.12 and `uv`, load the local database URL into the shell if necessary, and run:

```sh
cd backend
uv sync --locked --python 3.12
uv run --locked alembic upgrade head
uv run --locked python -m app.ingestion ../fixtures/synthetic
uv run --locked pytest -q
```

With the application running, use Node.js 22.12+ or 24 LTS for the frontend checks:

```sh
cd frontend
npm ci
npm run build
npx playwright install chromium
npm test
```

## Evaluation

The original locked held-out comparison used checkpoint `ad308884e9309d9447f9bbde81a7e92a55c1742a`, with 30 cases per system and team-reviewed, AI-assisted scoring locked before unblinding.

| System | Semantic correctness | Supported-answer accuracy |
| --- | ---: | ---: |
| Conventional vector RAG | 23/30 | 15/20 |
| Compass deterministic | 4/30 | 0/20 |
| Compass live hybrid RAG | 4/30 | 0/20 |

The comparison showed significant answer coverage and retrieval gaps, including unnecessary abstentions. These are the original benchmark results. The separately dated [normalization comparison](evaluation/reports/p0-2/FINAL_COMPARATIVE.md) used a different protocol and reports its own results.

The final targeted demo regression recorded **26/26 deterministic unit checks** and **14/14 targeted public HTTPS checks**. The demo release uses **4 approved sources, 175 indexed evidence chunks, and 4 approved financial rules**. These checks cover selected demo flows only.

## Security, privacy, and scope

- The customer API rejects sensitive input and constrains responses to approved evidence. The demo has no account access, transactions, or official AU Bank API integration.
- Review and publication use separate roles. Public demo traffic reaches a restricted customer edge through HTTPS, with zero inbound AWS security group ports in the recorded competition deployment. Knowledge Operations is private.
- AU Compass receives text rather than microphone audio in the browser-native voice flow. Browser-managed recognition may use the browser provider’s service after consent.
- The limited approved release requires manual recapture and review. Broader authorized source intake, improved retrieval ranking, a permanent HTTPS endpoint, production speech if approved, and official AU API integration if authorized are future work. See the [threat model](docs/threat-model.md) and [architecture notes](docs/architecture.md).

## Licence and team

AU Compass team-owned source is available under [GNU AGPLv3 only](LICENSE). See [third-party notices](THIRD_PARTY_NOTICES.md) for dependency licences. Local fixtures are synthetic. AU Bank marks and source content retain their respective ownership.

**Prompt Pirates** · Rahul Bind · Chandramuhilan M · Prakyath Nandigam
