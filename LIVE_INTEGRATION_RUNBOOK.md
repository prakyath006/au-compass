# G4B live integration runbook

OpenAI is the organiser’s intended provider. Begin the source-only steps after written confirmation of the exact sitemap, hosts, linked documents, crawl limits and data-handling rights. Obtain the OpenAI project credential, model IDs, dimensions and approval for paid calls before enabling provider traffic. AWS access is a separate dependency for cloud rehearsal. The commands use PowerShell 7 from the G4B checkout and a separate Compose project. Keep source manifests, evidence, and evaluation outputs in the ignored `evaluation/private/` directory. Use ignored environment files or the approved secret store for credentials.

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
COMPASS_ALLOW_LIVE_CRAWL=0
COMPASS_PROVIDER=openai
COMPASS_ALLOW_PROVIDER_CALLS=false
COMPASS_ALLOW_SPEECH_CALLS=false
COMPASS_PROVIDER_RETRIES=0
COMPASS_PROVIDER_TIMEOUT=10
```

Add the OpenAI key, exact `COMPASS_EMBEDDING_MODEL`, `COMPASS_EMBEDDING_DIMENSIONS`, and `COMPASS_GENERATION_MODEL` when the organiser supplies them. Set `COMPASS_ALLOW_LIVE_CRAWL=1` only for the approved crawl and stop the scheduled worker if permission is withdrawn or access is persistently denied. Start with one worker, `retries: 0`, and the lower of the approved rate and the sample rate. A different authorised crawl window or a new manifest needs explicit confirmation.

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
  "requests_per_second": 0.5,
  "retries": 0
}
```

```powershell
New-Item -ItemType Directory -Force evaluation/private | Out-Null
@'
services:
  frontend:
    ports: !override ["127.0.0.1:55210:80"]
'@ | Set-Content -Encoding utf8 evaluation/private/loopback.yaml
$env:COMPASS_APPROVED_MANIFEST = (Resolve-Path evaluation/private/sample-manifest.json).Path
# Set this to a provisioned private directory on storage independent of PostgreSQL backups.
$env:COMPASS_RECOVERY_STATE_DIR = '<absolute path to protected independent directory>'
$dc = @('--env-file','.env.g4b','-p','au-compass-g4b','-f','compose.yaml',
        '-f','deployment/compose.release.yaml','-f','deployment/compose.approved.yaml',
        '-f','evaluation/private/loopback.yaml',
        '--profile','app','--profile','evolve')
docker compose @dc config --quiet
if ($LASTEXITCODE -ne 0) { throw 'Compose configuration failed.' }
docker compose @dc up -d --build --wait db backend frontend
if ($LASTEXITCODE -ne 0) { throw 'Local stack or migration failed.' }
# Run only for a pristine approved corpus, before the first inventory job.
docker compose @dc exec -T backend python -m app.recovery initialise
if ($LASTEXITCODE -ne 0) { throw 'Safety store initialisation failed. Use the recovery procedure for an existing corpus.' }
docker compose @dc build worker
if ($LASTEXITCODE -ne 0) { throw 'Worker build failed.' }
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
                  'sitemap_issues': [{'url': a.canonical, 'status': a.status, 'reason': a.reason}
                                     for a in attempts if a.kind == 'sitemap' and a.status != 'discovered'],
                  'discovered': len(found), 'in_scope': allowed}, indent=2))
'@ | docker compose @dc run --rm --no-deps -T worker python - > evaluation/private/discovery.json
if ($LASTEXITCODE -ne 0) { throw 'Discovery failed. Check the approved configuration and private output.' }
```

Discovery fetches robots policies and authorised sitemap XML. Proceed when the authorised sample URLs are reconciled, all expected sitemaps succeeded, and observed exclusions match the written scope. On HTTP 403, preserve the private failure details and ask the organiser for an approved feed, snapshot or supported access method. Keep robots restrictions in force. On 429 or transient 5xx, pause and agree when to resume. The optional bounded retry policy honours short numeric `Retry-After` delays and returns longer or date-form directives to the operator as failures. The worker applies migrations through the `initialise` dependency. If `55210` is occupied, choose another free loopback port and update `$base` below.

### Optional single-run Chromium intake

For a separately permitted browser canary, run the existing Python CLI from a checkout with the locked frontend dependencies and Playwright Chromium installed. Use `npm ci` and `npx playwright install chromium` from `frontend`. Set `COMPASS_CHROMIUM_CHANNEL=chrome` only when using an already installed Google Chrome. The default worker image uses HTTP transport and does not include Node or Chromium. Leave the scheduled HTTP worker stopped while the isolated browser operator runs a canary.

Set an exact single-host manifest with one worker, zero retries and at most 0.5 requests/second, or the lower allowed limit. Exclude transaction and application paths. The browser uses ordinary navigation in a fresh context per top-level URL and a maximum of ten outbound requests per transport instance. It permits explicitly approved same-origin `.js` and `.mjs` subresources as exact document rules. Do not add those scripts as document seeds. If a page depends on other resources and extraction is incomplete, record the gap and seek an approved source export. Redirect targets go through the existing crawler allowlist and robots checks. A challenge or denial closes further browser dispatch for that run. A Chromium canary does not automatically fall back to another transport.

Run the approved inventory against its isolated database and existing independent Recovery Safety Fence. After confirming access, enable the scoped crawl flag in that operator process and keep provider calls, speech and synthetic simulation disabled. From `backend` use the locked environment and run `python -m app.evolve --manifest ../evaluation/private/approved-sample.json --chromium --once`. Set `COMPASS_RETRIEVAL_PROFILE=g4-approved` and `COMPASS_PROVIDER_MODE=deterministic-only`. Alternatively, `python -m app.content ../evaluation/private/approved-sample.json --chromium` stages raw evidence only. The browser path requires a fresh capture and disallows `--resume`. Follow the normal review and activation steps before an approved release can serve. See the [December 19 accessibility result](evaluation/reports/live-product/AU_SOURCE_ACCESSIBILITY.md#december-19-chromium-recheck).

### Exact URL inventories and authorised supplied snapshots

For a new offline release, use the [CSV inventory and offline Compose procedure](data/README.md). This profile supports first publication and administrator-triggered refresh from permitted local captures, with an independent offline Recovery Safety Fence. The following JSON-bundle procedure remains available for legacy staging in the network recovery profile.

Discovery can use `document_seeds` alone. Keep `sitemap_seeds` and `sitemap_rules` empty, set `max_urls` to the expected inventory, and provide one exact `document_rules` entry per seed. Network intake still checks robots before fetching each seed and validates each redirect. A scheduled network worker can recheck a continuously accessible approved seed inventory. Stop the access attempt if challenged. See the [direct-seed assessment](evaluation/reports/live-product/AU_SOURCE_ACCESSIBILITY.md#december-19-exact-url-assessment).

For a permitted manual transfer, save only the official standalone HTML or original PDF from ordinary browsing, or obtain the organiser's export. Keep captures and metadata in ignored `evaluation/private/`; keep browser cookies, credentials, user-specific content and request archives out of the bundle. Record the actual capture time in UTC. The private bundle JSON has `approval_reference` identical to the approved manifest and an `entries` list with `url`, `file` (relative to the bundle JSON), `media_type`, `captured_at`, and lowercase file `sha256`. An optional `effective_date` in `YYYY-MM-DD` must match a date recognised in the document itself. Leave it absent if unknown. Capture hashes can be computed locally with `Get-FileHash -Algorithm SHA256` or `sha256sum`. Include one entry for each exact seed in the manifest. Only include materials whose transfer and use are permitted.

Use a separate, unactivated `g4-approved` database and its own independent recovery record. Initialise the fence before compilation. Set `COMPASS_PROVIDER_MODE=deterministic-only`, `COMPASS_ALLOW_LIVE_CRAWL=0`, `COMPASS_ALLOW_PROVIDER_CALLS=false` and `COMPASS_ALLOW_SPEECH_CALLS=false`. From `backend`, run `python -m app.evolve --manifest ../evaluation/private/approved-sample.json --snapshots ../evaluation/private/approved-snapshots/bundle.json --once` using the locked Python environment. This runs the existing extraction, compilation and review gates. To inspect raw staging alone, run `python -m app.content ../evaluation/private/approved-sample.json --snapshots ../evaluation/private/approved-snapshots/bundle.json` against a separate disposable database reserved for extraction inspection. Start Evolve with a pristine database if you have only run the raw staging command. Never initialise a replacement fence for an existing approved corpus.

The importer records supplied captures with their original timestamps and zero outbound requests. Reimporting a snapshot does not extend freshness. An initial or restored approved corpus still requires a complete fresh authorised network inventory for recovery activation, even when reviewers have approved every typed rule. A supplied bundle can prove parsing, evidence binding and review readiness; it does not establish automatic 24-hour refresh or approved customer serving.

## 2. Ingest the sample and inspect the candidate

```powershell
$base = 'http://127.0.0.1:55210'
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

In `/?admin=1`, reconcile the authorised URL inventory with discovered, fetched, extracted, indexed, excluded, failed, pending-review and duplicate records. Compare financial values, units, row headers, footnotes, conditions, and exact page/section/table locators with the authorised originals. A failed or incomplete required source blocks the canary; its response does not supply evidence. Stop on a blocked source, ambiguous table or unsupported PDF and seek an authorised, reviewable source. No OCR is built in. The read-only monitor can inspect the bounded view. A pending candidate remains separate from the active release.

For synthetic-free recovery, the raw intake CLI can reuse eligible documents from a recorded failed crawl with the same manifest hash, parser version, and a successful fetch less than an hour old. Run it from the stopped-worker maintenance window using the same authorised manifest and populate `$failedRun` from `crawl_run` on the failed job. The raw CLI stages source evidence and does not create the lifecycle candidate needed for review/activation. Use the normal queued worker for that workflow, which currently re-crawls. A hard interruption before a crawl checkpoint also requires a restart.

```powershell
docker compose @dc stop worker
docker compose @dc run --rm --no-deps -T worker python -m app.content /runtime/manifest.json --resume $failedRun
```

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
    for model_id in filter(None, (s.embedding_model, s.generation_model, s.speech_model)):
        try:
            print(client.models.retrieve(model_id).id)
        except APIStatusError as error:
            raise SystemExit(f'Model metadata request failed with HTTP {error.status_code}.') from None
        except APIConnectionError:
            raise SystemExit('Model metadata connection failed.') from None
'@ | docker compose @dc exec -T backend python -
```

Model metadata confirms visibility, while endpoint canaries confirm capabilities. After approval for billable inference and approved-source processing, set `COMPASS_PROVIDER_MODE=live` in `.env.g4b` and `COMPASS_ALLOW_PROVIDER_CALLS=true` in `.env.g4b.runtime`. Remove any unintended `OPENAI_BASE_URL` override from runtime configuration. Keep retries at zero for canaries. Recreate the backend. The existing `--canary` runs one inert embedding and one structured evidence-selection call. Use the capability-specific commands below if the organiser authorises individual requests or optional endpoints separately.

```powershell
docker compose @dc up -d --wait backend frontend
docker compose @dc exec -T backend python -m app.model_adapters --canary
```

Select exactly one approved text capability per execution using `$capability`. This calls the existing adapter on inert input and reports only usage and outcome. The proposal canary validates type and amount through the same parser used by the real intake. The interpretation canary checks preservation of the product and numeric operand. Check the actual path end to end on separately reviewed source questions after activation. Interpretation helps retrieve evidence and does not turn model-translated operands into executable financial instructions.

```powershell
$capability = 'embed'  # Choose: embed, evidence, proposal, interpret
@'
import json, sys
from decimal import Decimal
from app.config import Settings
from app.intake import proposes
from app.model_adapters import ModelAdapter, ProviderUnavailable

settings = Settings()
if settings.provider != 'openai' or settings.provider_retries != 0:
    raise SystemExit('Use the approved OpenAI configuration with retries disabled.')
capability = sys.argv[1]
model = ModelAdapter(settings)
try:
    if capability == 'embed':
        [vector] = model.embed(['Canary record. The label is blue.'])
        ok = len(vector) == settings.embedding_dimensions
    elif capability == 'evidence':
        ok = model.select_evidence('What is the label?', [{'id': 'canary', 'excerpt': 'The label is blue.'}]) == ['canary']
    elif capability == 'proposal':
        items = proposes({'snapshot': {'category': 'savings', 'sections': []}, 'product': 'demo savings',
                          'body': 'The monthly minimum balance is INR 1200.', 'corpus': 'approved',
                          'effective_date': None, 'canonical_url': 'https://canary.example.invalid/demo',
                          'locator': 'Canary paragraph'}, model)
        ok = any(i.definition.kind == 'balance' and i.definition.value.unit == 'INR'
                 and i.definition.value.amount == Decimal('1200') for i in items)
    elif capability == 'interpret':
        result = model.interpret('क्या Demo Savings पर INR 1200 लागू है?', 'hi')
        ok = 'demo savings' in result.casefold() and '1200' in result
    else:
        raise SystemExit('Choose an approved capability.')
except (ProviderUnavailable, ValueError) as failure:
    raise SystemExit(f'{capability} failed ({type(failure).__name__}).') from None
finally:
    print(json.dumps({'capability': capability, 'usage': vars(model.usage),
                      'estimated_text_cost_usd': model.estimated_text_cost()}))
if not ok:
    raise SystemExit(f'{capability} returned an unexpected result.')
'@ | docker compose @dc exec -T backend python - $capability
if ($LASTEXITCODE -ne 0) { throw 'Stop and confirm endpoint capability, quota, and configuration.' }
```

For speech, get separate approval for the exact transcription model, test audio, retention, and budget. Set `COMPASS_SPEECH_MODEL` and `COMPASS_ALLOW_SPEECH_CALLS=true` in the private runtime file only for the canary. For a duration-priced speech model, set `COMPASS_COST_SPEECH_PER_MINUTE_USD` to its approved rate. Use a small, consented or generated WAV containing an inert phrase with no personal data. Confirm the expected transcript locally. Disable speech again unless authorised to leave it enabled. Usage reports distinguish provider-reported audio duration, missing usage, and unpriced calls. [Transcription API](https://developers.openai.com/api/reference/resources/audio/subresources/transcriptions/methods/create) · [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data)

```powershell
docker compose @dc up -d --wait backend frontend
$audioResult = Invoke-RestMethod "$base/api/v1/voice" -Method Post -ContentType 'audio/wav' `
    -InFile evaluation/private/inert-canary.wav
if ($audioResult.status -ne 'transcribed') { throw 'Speech canary failed.' }
```

Keyword chunks are indexed during ingestion. Start semantic indexing with one embedding batch and compile a small evidence page. Continue intake with `--after <next_after>` until no cursor is returned. Use no `--model` flag for deterministic-only intake. Continue paid indexing by explicit one-batch invocations within quota until `Indexed 0` confirms no current eligible chunks remain. The command skips stored vectors at the same provider/model and dimensions. A failed multi-batch transaction can discard earlier batches, so prefer one batch during the rehearsal. On provider unavailability, bad output, or exhausted quota, stop paid work and keep the candidate unpublished. Supply the three `COMPASS_COST_*_PER_MILLION_USD` rates from the approved price basis for text estimates. Reconcile actual spend in the provider project separately. The serving request limiter is per client and process, and it does not cap CLI provider traffic.

```powershell
docker compose @dc exec -T backend python -m app.search --release $candidate --max-batches 1
docker compose @dc exec -T backend python -m app.intake $candidate --limit 5 --model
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
$candidateStatus = (Invoke-RestMethod "$base/api/v1/admin/status" -Headers $monitor).releases |
    Where-Object release_id -eq $candidate | Select-Object -First 1
if (-not $candidateStatus -or $candidateStatus.state -ne 'pending_approval' -or
    @($candidateStatus.checks | Where-Object { -not $_.passed }).Count -gt 0) {
    throw 'Candidate is ineligible for activation. Review source and validation evidence.'
}
# First publication after initialisation or restore requires explicit recovery completion.
docker compose @dc exec -T backend python -m app.recovery complete $candidate
if ($LASTEXITCODE -ne 0) { throw 'Recovery activation failed.' }
Invoke-RestMethod "$base/readyz"
$question = '<independently checked factual question about an indexed approved product>'
Invoke-RestMethod "$base/api/v1/query" -Method Post -ContentType 'application/json' `
    -Body (@{query=$question;language='en';intent='information'} | ConvertTo-Json)
```

Activate only after all required approvals and the applicable index checks. Use the publish-role HTTP activation endpoint for later routine releases after the fence is ready. HTTP 409 means the transition was blocked. Inspect the candidate before retrying. Confirm `/readyz` in live mode and match the first answer’s release ID, amount, scope, source locator and source version to the original. Next test a reviewed eligibility or fee calculation with the corresponding `intent` and `assessment`, a multi-turn question, Hindi or Hinglish retrieval if approved, and an unsupported attribute that must clarify or abstain. Keep these results private. If the provider is not yet authorised, the separately designated `deterministic-only` profile can prove cited keyword retrieval over the approved sample. Record that evidence separately from live acceptance.

## 5. Expand the inventory and run the fair comparison

Only after the sample passes, create `evaluation/private/full-manifest.json` with the complete authorised scope. Explicitly enqueue the full refresh so it runs even if the sample started less than 20 hours ago. Inspect coverage and repeat compilation, indexing and human review for each changed release. Start the approved worker for the configured 20-hour schedule only after confirming the crawl window and operational monitoring.

```powershell
$env:COMPASS_APPROVED_MANIFEST = (Resolve-Path evaluation/private/full-manifest.json).Path
Invoke-RestMethod "$base/api/v1/admin/refresh" -Method Post -Headers $refresh `
    -ContentType 'application/json' -Body '{"scenario":"inventory"}'
docker compose @dc run --rm --no-deps -T worker python -m app.evolve --manifest /runtime/manifest.json --once
```

Before starting the schedule, validate the full-inventory candidate using the same review and indexing gates as the sample. Measure actual run duration and the age of each source’s latest successful version check, including any outside the bounded operations view. Repeat through at least one scheduled refresh cycle and retain private per-run totals. The full authorised inventory must be checked within 24 hours. The configured 20-hour start interval leaves a nominal four hours of headroom. If duration, repeated failures or permitted rate limits consume that margin, record the shortfall and agree an authorised schedule or supplied feed before claiming freshness. Failed attempts do not renew freshness. Do not publish another release if an affected rule or source is unresolved.

```powershell
docker compose @dc up -d --force-recreate worker
@'
COPY (
  SELECT s.canonical_url, v.content_hash,
         GREATEST(v.fetched_at, successful.fetched_at) AS last_verified,
         EXISTS (SELECT 1 FROM source_quarantine q WHERE q.version_id = v.id) AS quarantined
  FROM releases r JOIN release_members rm ON rm.release_id = r.id
  JOIN source_versions v ON v.id = rm.source_version_id JOIN sources s ON s.id = v.source_id
  LEFT JOIN LATERAL (
      SELECT max(COALESCE(a.fetched_at, a.checked_at)) AS fetched_at
      FROM crawl_attempts a WHERE a.source_version_id = v.id AND a.kind = 'document' AND a.status = 'indexed'
  ) successful ON true
  WHERE r.active AND r.corpus = 'approved' ORDER BY s.canonical_url
) TO STDOUT WITH (FORMAT CSV, HEADER);
'@ | docker compose @dc exec -T db psql -X -q -U compass -d compass -v ON_ERROR_STOP=1 > evaluation/private/active-freshness.csv
```

Compare that active-member export and the latest refresh job’s `impact.coverage` to the independent authorised inventory. An active-member CSV excludes authorised URLs that were never indexed. List those explicitly as missing or excluded in the coverage ledger. Keep attempts with HTTP 403, 429, timeout, incomplete extraction, or stale evidence separate from successfully rechecked content.

## 6. Run the fair comparison

Use the same active approved release, source versions, questions, language settings, model IDs, retrieval depth, and output budget for Vector RAG, Hybrid RAG and AU Compass. Run reviewed development cases first. The held-out commands are for the custodian’s later authorised evaluation after a distinct final set is independently reviewed and sealed. Keep expected answers and adjudication out of prompts, ingestion and tuning. Record the exact Git commit, dirty status, rate card, container image, dataset hash and release. Pause scheduled refresh during the pinned run if needed and ensure the active source evidence remains fresh. Approve a call cap per selected set and stop on unavailability or quota failure. Run in a quiet provider project window to reconcile observed usage. Per-approach estimates include shared translation and embedding and must not be summed as billed spend. Keep harness latency separate from end-to-end browser or public API latency.

```powershell
docker compose @dc exec -T backend mkdir -p /evaluation/datasets
docker compose @dc cp evaluation/datasets/. backend:/evaluation/datasets/
git rev-parse HEAD > evaluation/private/benchmark-commit.txt
git status --short > evaluation/private/benchmark-git-status.txt
docker compose @dc cp evaluation/private/reviewed-development.json backend:/tmp/development.json
docker compose @dc exec -T backend python -m app.g5_benchmark /tmp/development.json --live --limit 20 `
    > evaluation/private/development-results.jsonl

Push-Location backend
try {
    uv run --locked python -m app.eval_dataset freeze ../evaluation/private/final.json `
        > ../evaluation/private/seal.json
    if ($LASTEXITCODE -ne 0) { throw 'Holdout integrity checks failed.' }
} finally { Pop-Location }
docker compose @dc cp evaluation/private/final.json backend:/tmp/final.json
docker compose @dc cp evaluation/private/seal.json backend:/tmp/seal.json
$caseCount = (Get-Content -Raw evaluation/private/final.json | ConvertFrom-Json).cases.Count
docker compose @dc exec -T backend python -m app.g5_benchmark /tmp/final.json --split held-out `
    --seal /tmp/seal.json --live --limit $caseCount > evaluation/private/final-results.jsonl
```

Score the captured run offline using one adjudicated record per case and approach. Keep unjudged, blocked, failed and timed-out rows visible with their denominators. Passing `--judges` to the live runner would run the requests again. Use the existing scorer instead, after independently reviewing the captured results in the private workspace.

```powershell
Push-Location backend
try {
@'
import json
from pathlib import Path
from pydantic import TypeAdapter
from app.g5_benchmark import Judge, review_metrics

private = Path('../evaluation/private')
records = [json.loads(line) for line in (private / 'final-results.jsonl').read_text(encoding='utf-8').splitlines()]
rows = [record for record in records if 'case' in record and 'approach' in record]
if not rows or len({(row['case'], row['approach']) for row in rows}) != len(rows):
    raise SystemExit('Use one complete result capture from a single run.')
reviews = TypeAdapter(list[Judge]).validate_json((private / 'judgements.json').read_bytes())
print(json.dumps(review_metrics(rows, reviews), indent=2))
'@ | uv run --locked python - > ../evaluation/private/final-adjudication.json
} finally { Pop-Location }
```

## 7. AWS rehearsal after separate approval

Follow the [Mumbai rehearsal plan](deployment/aws/README.md) with the supplied Identity Center profile, MFA, existing SSM instance profile, approved x86_64 AMI, subnet, IAM permissions and approved spend. Review a change set before any execution. The existing template is a single host with encrypted EBS, Docker/pgvector persistence, and no inbound security group rules. Nginx serves loopback HTTP through an authorised SSM tunnel. Public HTTPS termination, a domain and certificate, public ingress controls, managed secret delivery, CloudWatch routing, and an independently tested restore are separate deployment gates. Use the organiser’s existing budget and confirm actual spend twice daily. Billing notifications lag, so keep a manual spend and teardown plan. [AWS budget guidance](https://docs.aws.amazon.com/cost-management/latest/userguide/bcm-lite-use-budget.html) · [SSM port forwarding](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-sessions-start.html#sessions-start-port-forwarding)

## 8. Post-consolidation operational gates (G4B / live activation checklist)

On the consolidated `feature/conversational-intelligence` release candidate, execute these operational checks during G4B live cutover:

1. Confirm PostgreSQL migrates cleanly to `0010_conversational_context` (including `0008_recovery_fence` and `0009_provider_usage`). Verify the `approved_safety_checkpoint`, `answer_feedback_tokens`, `answer_feedback_events`, and `customer_sessions` conversational columns (`active_products`, `release_id`, `last_attribute`, `last_intent`).
2. **Operation-typed model usage & spend accounting**: Tag live compilation/embedding runs explicitly (`--operation initial_ingestion` during initial corpus build and `--operation incremental_refresh` for scheduled delta runs). Monitor cumulative cost and completeness via `GET /api/v1/admin/status` (`model_usage` -> `spending_completeness`, `unavailable_usage_calls`, `dropped_usage_events`, `unpriced_provider_groups`).
3. **Operational health & alerts**: Verify `GET /api/v1/admin/alerts` alongside `GET /api/v1/admin/status` (`corpus_health`, `worker_health`, `crawl_failures` broken down by HTTP `403`/`429`, and bounded-buffer `telemetry_incomplete` alerts).
4. **Approved-corpus gap and feedback separation**: Inspect customer feedback and genuine knowledge gaps isolated from fixture tests using `GET /api/v1/admin/gaps?corpus=approved` and `GET /api/v1/admin/feedback?corpus=approved`.
5. Follow the [historical database recovery procedure](#9-historical-database-recovery) after a restore. Retained quarantines are expected. The recovered release must exclude the affected evidence.

## 9. Historical database recovery

1. Isolate the restored PostgreSQL database. Stop the approved refresh worker and other approved writers before cutover. Mount the existing independent safety directory in the recovery deployment and apply migrations. Never restore the SQLite record from the PostgreSQL backup or create a replacement record for an existing approved corpus.
2. Check the independent phase and PostgreSQL match. Approved query and readiness return 503 when the checkpoint is missing, mismatched or pending. Stop recovery if the independent record is lost, damaged, or older than the database. Recover its authoritative state before trying again.

   ```powershell
   docker compose @dc exec -T backend python -m app.recovery status
   Invoke-RestMethod "$base/readyz" -SkipHttpErrorCheck
   docker compose @dc exec -T backend python -m app.recovery begin
   if ($LASTEXITCODE -ne 0) { throw 'Recovery remains blocked.' }
   ```

3. The `begin` operation reapplies independently recorded evidence quarantines and retains release rejections. Inspect the restored inventory against current authorised withdrawals and invalidations. Queue a new authorised `inventory` refresh and run the worker as in section 2. Do not use raw staged ingestion or resume a crawl to satisfy recovery. If a worker dies with a pending transition, stop the writers and repeat `begin` and the full authorised refresh.
4. Review exact financial evidence and approve the candidate as in section 4. If the current release was freshly verified without changes, use its ID. Run `python -m app.recovery complete <release>` inside the approved backend with an authorised deployment operator. Completion requires the latest approved inventory to have fetched every release member after reconciliation, and checks freshness, quarantine and required approvals. The dashboard activation and rollback paths remain disabled during recovery.
5. Check that `status` reports `phase: ready` and `database_matches: true`, then check `/readyz` and sample citations. Resume ingress and scheduled refresh only after the approved checks pass.

The local adapter uses a protected SQLite directory shared by the backend replicas and worker on one host. Keep it on a filesystem with reliable SQLite locks and durable writes, independent of PostgreSQL snapshots. The checksum detects corruption. Protect the directory from replacement, deletion and rollback through filesystem and deployment permissions. The fence detects a missed safety transition. A byte-for-byte copy at the current checkpoint can look identical to the current database, so use the isolated restore procedure for every restore. A file, bind mount or local volume does not cover loss of the host. Multi-host AWS deployment requires a durable independent storage implementation with strongly consistent reads, conditional writes and equivalent serving coordination, and a rehearsal across a host failure. [SQLite durability settings](https://www2.sqlite.org/pragma.html#pragma_synchronous) · [SQLite network filesystem caveats](https://www.sqlite.org/useovernet.html)
