# Offline knowledge intake

Use this workflow for public documents you are permitted to use for the hackathon. The importer works on local files. It does not visit the sources, follow sitemap links or send documents to an AI provider.

## Prepare the private inventory

1. Open the permitted source through ordinary browsing. For HTML, save the page as HTML and retain the article, product terms, headings and tables. For PDFs, save the original public PDF. Exclude authenticated pages, customer information, browser cookies, HAR files and browser profiles.
2. Put the saved HTML or PDF under `data/snapshots/`. If you already have permitted official sitemap XML, put individual XML files in `data/sitemaps/`. Sitemap index entries are counted but never followed. The CSV alone is sufficient.
3. Copy `data/manifest.example.csv` to `data/manifest.csv`. Replace every synthetic row with the exact official HTTPS URL, relative snapshot path such as `snapshots/savings.html`, actual capture timestamp including its time zone, document category, and MIME type. Use `savings`, `fixed_deposits`, `credit_cards`, `charges` or `faqs`. MIME types are `text/html` and `application/pdf`. URLs are exact after normal canonicalisation. The importer rejects conflicting rows and a page that declares a different canonical URL.
4. Copy `data/approved-sources.example.json` to `data/approved-sources.json`. Record the permission reference locally, list the approved official domains and exact URLs in `document_seeds` and `document_rules`, and assign each document the correct product and authority. The CSV category is for coverage reporting. Financial rules use the separately approved product and rule category (`savings` or `deposit`, where applicable). Match `max_urls` to the agreed inventory. The importer never grants approval based on a sitemap or CSV entry alone.
5. Keep your original capture timestamp and any effective date stated in the document. Retrieval time controls freshness. Effective date controls applicability where the extractor recognises it. Never substitute the import time for either. Keep populated manifests, sitemap copies, snapshots, exports, review notes and restricted data out of Git.

## Start a new isolated offline environment

Use a new Compose project, a new database volume and a protected recovery directory outside the database backup set. Keep the recovery directory on storage independent of PostgreSQL with durable SQLite writes and reliable locks. Keep these commands in the repository root. Set a URL-safe local database password and distinct `monitor`, `refresh`, `review`, and `publish` role tokens through the private environment. `COMPASS_ADMIN_ROLE_TOKENS` takes a JSON object mapping those roles to token strings. Avoid entering secrets in shared terminal transcripts.

```powershell
$env:COMPASS_OFFLINE_HOST_DATA_DIR = (Resolve-Path data).Path
$env:COMPASS_APPROVED_MANIFEST = (Resolve-Path data/approved-sources.json).Path
$env:COMPASS_RECOVERY_STATE_DIR = (Resolve-Path 'PATH_TO_NEW_PROTECTED_DIRECTORY').Path
$env:COMPASS_PROVIDER_MODE = 'deterministic-only'
$env:COMPASS_RETRIEVAL_PROFILE = 'g4-approved'
$offlineCompose = @('-p','au-compass-offline','-f','compose.yaml','-f','deployment/compose.release.yaml','-f','deployment/compose.approved.yaml','-f','deployment/compose.offline.yaml','--profile','app','--profile','evolve')
docker compose @offlineCompose config --quiet
docker compose @offlineCompose up -d --build frontend
docker compose @offlineCompose exec -T backend python -m app.recovery initialise-offline
docker compose @offlineCompose up -d --build worker
```

Run `initialise-offline` once against the pristine migrated database and a new independent fence. Never initialise a replacement fence for an existing database. The offline overlay keeps the backend, worker and database on an internal Docker network and disables crawler and provider calls. Only the frontend joins the preview bridge, with its published port bound to loopback. Override the default port `55191` with `COMPASS_OFFLINE_WEB_PORT` if needed. Prepared images are required for builds without registry or dependency access.

## Import, review and publish

1. Open `http://127.0.0.1:55191/?admin=1`. Sign in with the refresh role and choose **Queue refresh**. The worker reads the current local inventory for each job. The job impact reports local discoverability, accepted and failed sources, duplicates, indexed sources by category, and quarantine. A missing or stale source can block a release. Resolve missing or conflicting entries from the actual capture and submit a new job. The protected operations API exposes the full job impact in `GET /api/v1/admin/status`.
2. With the review role, inspect each proposed financial rule against its exact saved evidence, official URL, product, scope, conditions and effective date. Record explicit decisions and a rationale. Document types the compiler does not recognise can remain evidence for informational retrieval. Verify real customer answers and citations against the saved source before relying on them, and withhold unresolved facts.
3. With the publish role, activate the reviewed candidate. Activation is atomic and requires a complete, fresh, offline inventory. The initial publication leaves the customer endpoint unready until this succeeds. Citations point to approved official URLs with the serving evidence version.
4. For later refreshes, save the updated documents, update only the timestamps for sources actually recaptured, and queue another job. Changed source material can quarantine the previously serving evidence before the replacement is approved. Re-importing unchanged files with the same timestamp does not renew freshness. Files with different bytes at the same recorded capture time are rejected. Recapture often enough to stay within the existing 24-hour serving window.

## Prepare an incremental recapture

Use an incoming folder with only manually saved documents and a private capture record. Run from `backend/` with the locked dependencies. `discover` lists candidate local files, SHA-256 hashes, and recognised canonical links. It does not read file modification times as capture times.

```powershell
$incoming = "$env:USERPROFILE/Downloads/AU_Collection/2026-12-20"
$previous = '../evaluation/private/previous-approved-inventory'
$permit = "$previous/approved-sources.json"
uv run --locked python -m app.offline_refresh --manifest $permit discover $incoming
uv run --locked python -m app.offline_refresh --manifest $permit prepare $previous `
    "$incoming/captures.json" '../evaluation/private/new-approved-inventory'
```

Create `captures.json` in the incoming folder. Its `approval_reference` must match the approved manifest. In `entries`, record each exact `url`, local filename as `file`, actual offset-bearing `captured_at`, `media_type`, and the SHA-256 from discovery. Record a declared `effective_date` only if you verified it in the document. Capture records are human attestations. The command checks the exact source set, timestamps, file hashes, document type, canonical metadata where available, and extraction against the previous approved inventory. A missing file, blocked page, expired capture or hash mismatch stops staging.

The new directory includes the CSV, provenance, snapshots and a private `review-diff.json` with changed evidence and before/after locators. Point the offline worker at this complete staged directory and enqueue an inventory refresh using the refresh role. The worker checks the pinned bytes again. Exact bytes keep their existing source and evidence identities. Changed bytes get new citation identities. Link metadata differences are recorded separately from changes to extracted financial text, table structure or effective dates. The worker inherits review decisions only after revalidating the exact rule evidence and payload against an otherwise equivalent source. It reuses non-test vectors for exact matching chunk inputs under their original model and dimensions. A material change keeps the existing quarantine and review path. The publish role must activate a new candidate after the lifecycle checks and required reviews pass. Keep serving deterministic if the live release pin or required vectors are missing. Any new provider indexing requires separate authorisation.

This profile has no automatic recapture, OCR for image-only PDFs, or live semantic retrieval. Unsupported layouts and ambiguous financial provisions require a real-document review. A historical restore or attempted rollback remains fenced. The offline intake cannot reconcile a restored historical database or use it to bypass the existing Recovery Safety Fence. [Recovery and rollback runbook](../LIVE_INTEGRATION_RUNBOOK.md)
