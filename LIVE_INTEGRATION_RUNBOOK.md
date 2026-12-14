# G4B live integration runbook

OpenAI is the organiser’s intended provider. Bedrock access will not be supplied. Execute this runbook only after receiving the exact authorised sitemap, hosts, document scope, crawl rate and handling terms, plus the OpenAI project credential, permitted model IDs, embedding dimensions and call budget. The commands use PowerShell 7 from the repository root and a separate Compose project. Keep manifests, real evidence and evaluation outputs in the ignored `evaluation/private/` directory. Keep credentials in ignored environment files or the approved secret store.

## 1. Configure and discover the approved sitemap

Create `.env.g4b` with the following settings. Replace placeholder secrets with separate random values. Use a URL-safe disposable PostgreSQL password because Compose interpolates it into a connection URL. Give each operations role its own token of at least 32 characters. Load the role tokens into `COMPASS_MONITOR_TOKEN`, `COMPASS_REFRESH_TOKEN`, `COMPASS_REVIEW_TOKEN` and `COMPASS_PUBLISH_TOKEN` in your shell through the approved secret workflow.

```dotenv
POSTGRES_PASSWORD=<local-database-password>
COMPASS_RETRIEVAL_PROFILE=g4-approved
COMPASS_PROVIDER_MODE=deterministic-only
COMPASS_RUNTIME_ENV_FILE=./.env.g4b.runtime
COMPASS_ADMIN_ROLE_TOKENS='{"monitor":"<monitor-token>","refresh":"<refresh-token>","review":"<review-token>","publish":"<publish-token>"}'
```

Create `.env.g4b.runtime`. Enable the crawl only once the organiser has confirmed the scope. The application uses OpenAI’s embedding and Responses APIs. Confirm model support for the configured embedding `dimensions` and structured Responses output in the canary. [Embeddings API](https://developers.openai.com/api/reference/resources/embeddings/methods/create) · [Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create)

```dotenv
COMPASS_ALLOW_LIVE_CRAWL=1
COMPASS_PROVIDER=openai
COMPASS_ALLOW_PROVIDER_CALLS=false
COMPASS_OPENAI_API_KEY=<organiser-project-key>
COMPASS_EMBEDDING_MODEL=<approved-embedding-model-id>
COMPASS_EMBEDDING_DIMENSIONS=<approved-integer-dimensions>
COMPASS_GENERATION_MODEL=<approved-responses-model-id>
COMPASS_PROVIDER_RETRIES=0
```

Create `evaluation/private/sample-manifest.json` using this shape. Replace the reserved example host and paths with the confirmed values. Use exact `document_rules` for the initial sample, covering an authorised HTML product page, a financial table and a PDF where available. Use confirmed sitemap rules for nested sitemaps and explicit exclusions as needed. Set `max_urls` and `max_sitemaps` for sitemap entries examined before document filtering. Set `requests_per_second` and `workers` to the approved bounds. Set product, category and authority from verified metadata on documents intended for compilation.

```json
{
  "corpus": "approved",
  "approval_reference": "organiser scope reference",
  "domains": ["authorised.example.invalid"],
  "sitemap_seeds": ["https://authorised.example.invalid/sitemap.xml"],
  "sitemap_rules": [{"url": "https://authorised.example.invalid/sitemap.xml"}],
  "document_rules": [{"url": "https://authorised.example.invalid/confirmed-product-page", "product": "confirmed product", "category": "savings", "authority": "product-page"}],
  "exclusions": [],
  "workers": 1,
  "requests_per_second": 0.5
}
```

```powershell
$env:COMPASS_APPROVED_MANIFEST = (Resolve-Path evaluation/private/sample-manifest.json).Path
$dc = @('--env-file','.env.g4b','-p','au-compass-g4b','-f','compose.yaml',
        '-f','deployment/compose.release.yaml','-f','deployment/compose.approved.yaml',
        '--profile','app','--profile','evolve')
docker compose @dc config --quiet
docker compose @dc up -d --build --wait db backend frontend
@'
import json, os
from collections import Counter
from pathlib import Path
from app.crawl import CrawlError, Crawler, Manifest, NetworkTransport, canonical_url

manifest = Manifest.model_validate_json(Path('/runtime/manifest.json').read_bytes())
assert manifest.corpus == 'approved'
crawler = Crawler(manifest, NetworkTransport(manifest, enabled=os.getenv('COMPASS_ALLOW_LIVE_CRAWL') == '1'))
attempts, found = crawler.discover()
allowed = []
for raw in found:
    try:
        url = canonical_url(raw)
        manifest.permit(url, 'document')
    except CrawlError:
        continue
    allowed.append(url)
print(json.dumps({'sitemap_status': dict(Counter(a.status for a in attempts if a.kind == 'sitemap')),
                  'discovered': len(found), 'in_scope': allowed}, indent=2))
'@ | docker compose @dc run --rm --no-deps -T worker python - > evaluation/private/discovery.json
```

Discovery fetches robots policies and authorised sitemap XML. Inspect sitemap failures and the in-scope list before fetching documents. Compose applies database migrations during `initialise`. Use a free loopback port for the frontend, or an existing approved private access route if deployed.

## 2. Ingest the sample and inspect the candidate

```powershell
$base = 'http://127.0.0.1:5173'
$monitor = @{Authorization = "Bearer $env:COMPASS_MONITOR_TOKEN"}
$refresh = @{Authorization = "Bearer $env:COMPASS_REFRESH_TOKEN"}
$job = Invoke-RestMethod "$base/api/v1/admin/refresh" -Method Post -Headers $refresh `
    -ContentType 'application/json' -Body '{"scenario":"inventory"}'
docker compose @dc run --rm --no-deps -T worker python -m app.evolve --manifest /runtime/manifest.json --once
$status = Invoke-RestMethod "$base/api/v1/admin/status" -Headers $monitor
$run = $status.jobs | Where-Object id -eq $job.job_id | Select-Object -First 1
if ($run.state -ne 'complete' -or -not $run.candidate) { throw 'Review the private job and crawl results before proceeding.' }
$candidate = $run.candidate
```

In `/?admin=1`, inspect fetched and indexed counts, exclusions, failed or pending sources, the candidate’s regression checks, and exact HTML/PDF locators. Compare the extracted tables and policy wording with the originals. Resolve ambiguous extraction and scope before widening ingestion. An approved pending candidate is separate from the active release.

## 3. Verify OpenAI access, run the canary and compile

With permission for the metadata calls, run the following against the organiser credential. This checks the exact model IDs through `GET /models/{model}` without sending source data or requesting inference. Record the HTTP status if access fails. [Retrieve model](https://developers.openai.com/api/reference/resources/models/methods/retrieve)

```powershell
@'
from openai import APIConnectionError, APIStatusError, OpenAI
from app.config import Settings

s = Settings()
if s.provider != 'openai' or not s.openai_api_key or not s.embedding_model or not s.generation_model:
    raise SystemExit('Configure OpenAI and the two approved model IDs.')
with OpenAI(api_key=s.openai_api_key.get_secret_value(), base_url='https://api.openai.com/v1', max_retries=0) as client:
    for model_id in (s.embedding_model, s.generation_model):
        try:
            print(client.models.retrieve(model_id).id)
        except APIStatusError as error:
            raise SystemExit(f'Model metadata request failed with HTTP {error.status_code}.') from None
        except APIConnectionError:
            raise SystemExit('Model metadata connection failed.') from None
'@ | docker compose @dc exec -T backend python -
```

After approval for billable inference and approved-source processing, change `.env.g4b` to `COMPASS_PROVIDER_MODE=live` and `.env.g4b.runtime` to `COMPASS_ALLOW_PROVIDER_CALLS=true`. Remove any unintended `OPENAI_BASE_URL` override. Recreate `backend` to pick up env file settings. Allow one inert embedding and one evidence-selection request for the canary. Then compile a small evidence page and index a single approved embedding batch. Continue intake with `--after <next_after>` and repeat indexing only within the budget. Indexing skips already stored vectors at the same model and dimensions. Inspect the candidate again before publication.

```powershell
docker compose @dc up -d --wait backend frontend
docker compose @dc exec -T backend python -m app.model_adapters --canary
docker compose @dc exec -T backend python -m app.intake $candidate --limit 5 --model
docker compose @dc exec -T backend python -m app.search --release $candidate --max-batches 1
```

## 4. Review the rules and verify the first real answer

Use the review credential for each pending rule after a human checks its exact excerpt and source version, conditions, units, effective date and exceptions. Record a review rationale without customer data. Choose `rejected` for a rule that fails review. A different operator with the publish credential activates only after required reviews and regressions pass and the candidate is indexed. Replace `$item` and `$reason` with reviewed values and repeat the review request per item.

```powershell
$review = @{Authorization = "Bearer $env:COMPASS_REVIEW_TOKEN"}
$publish = @{Authorization = "Bearer $env:COMPASS_PUBLISH_TOKEN"}
$item = '<exact reviewed item ID>'
$reason = '<specific human review rationale>'
Invoke-RestMethod "$base/api/v1/admin/releases/$candidate/review" -Method Post -Headers $review `
    -ContentType 'application/json' -Body (@{item_id=$item;decision='approved';rationale=$reason} | ConvertTo-Json)
Invoke-RestMethod "$base/api/v1/admin/releases/$candidate/activate" -Method Post -Headers $publish
Invoke-RestMethod "$base/readyz"
$question = '<independently checked factual question about an indexed approved product>'
Invoke-RestMethod "$base/api/v1/query" -Method Post -ContentType 'application/json' `
    -Body (@{query=$question;language='en';intent='information'} | ConvertTo-Json)
```

Confirm readiness in `live` mode on the approved release. Match the answer’s amount, scope, source locator and version to the original. Then use one reviewed eligibility or fee request with the corresponding API `intent` and `assessment` to check deterministic execution. Keep outputs private.

## 5. Expand the inventory and run the fair comparison

Only after the sample passes, create `evaluation/private/full-manifest.json` with the complete authorised scope. Explicitly enqueue the full refresh so it runs even if the sample started less than 20 hours ago. Inspect coverage and repeat compilation, indexing and human review for each changed release. Start the approved worker for the configured 20-hour schedule only after confirming the crawl window and operational monitoring.

```powershell
$env:COMPASS_APPROVED_MANIFEST = (Resolve-Path evaluation/private/full-manifest.json).Path
Invoke-RestMethod "$base/api/v1/admin/refresh" -Method Post -Headers $refresh `
    -ContentType 'application/json' -Body '{"scenario":"inventory"}'
docker compose @dc up -d --force-recreate worker
```

For the comparative run, use the same approved release, sources and configured provider for all three approaches. Run reviewed development cases first. The held-out commands are for the later authorised evaluation, with the custodian present, the existing locked backend environment and explicit spend approval. Record the Git commit alongside the JSONL outputs. Apply independent human judgements to the recorded outputs before reporting correctness.

```powershell
docker compose @dc exec -T backend mkdir -p /evaluation/datasets
docker compose @dc cp evaluation/datasets/. backend:/evaluation/datasets/
docker compose @dc cp evaluation/private/reviewed-development.json backend:/tmp/development.json
docker compose @dc exec -T backend python -m app.g5_benchmark /tmp/development.json --live --limit 20 `
    > evaluation/private/development-results.jsonl

Push-Location backend
try {
    .\.venv\Scripts\python.exe -m app.eval_dataset freeze ../evaluation/private/final.json `
        > ../evaluation/private/seal.json
    if ($LASTEXITCODE -ne 0) { throw 'Holdout integrity checks failed.' }
} finally { Pop-Location }
docker compose @dc cp evaluation/private/final.json backend:/tmp/final.json
docker compose @dc cp evaluation/private/seal.json backend:/tmp/seal.json
$caseCount = (Get-Content -Raw evaluation/private/final.json | ConvertFrom-Json).cases.Count
docker compose @dc exec -T backend python -m app.g5_benchmark /tmp/final.json --split held-out `
    --seal /tmp/seal.json --live --limit $caseCount > evaluation/private/final-results.jsonl
```
