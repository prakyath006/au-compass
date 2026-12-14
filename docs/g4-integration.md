# G4 integration dependencies and runbook

For G4B execution, use the [live integration runbook](../LIVE_INTEGRATION_RUNBOOK.md). The organiser update supersedes the earlier provider plan. OpenAI access is intended, and Bedrock support will not be supplied. The dependencies below reflect the G4 record.

The challenge brief §3B allows AU Bank’s sitemap as the starting point for discovering and crawling authorised public pages. It also requires a full authorised inventory refresh within 24 hours and monitored admin refresh. The supplied brief does not identify a sitemap URL, an exact hostname allowlist, or the document scope on other hosts. A scoped manifest translating those permissions is the missing artifact. The approved crawl supports sitemap prefixes, explicit URLs, exclusions, robots checks and domain-checked redirects. Keep the crawler off until the manifest records the authorising reference and team-approved rate. Start with HTML terms, one financial table and one PDF from that scope.

| Dependency | Observed availability | Human action |
| --- | --- | --- |
| Source scope | Permission mechanism documented. Exact hostnames, sitemap entries, linked document hosts and redistribution rights remain unconfirmed. | Confirm the inventory boundary and the smallest approved sample. Agree how to handle source authority conflicts and retention. |
| OpenAI or Bedrock generation and embeddings | Brief describes sandbox access. No approved model IDs, configured provider credentials or spend approval were available for execution. | Supply approved model IDs, dimensions, role or managed API secret, permitted data processing terms and a call cap. Approve billable canary separately. |
| Speech | Browser capture and an OpenAI transcription adapter exist. Model permission, audio consent and approved test audio remain open. | Confirm provider, model, retention conditions and explicit spend approval. |
| AWS | Participant manual specifies Mumbai, temporary Identity Center/MFA access and a USD 100 combined budget. AWS CLI is present. Account identity, allowed roles, approved subnet and credits remain unverified. | Sign in with the supplied SSO profile, check allowed resources and remaining spend, and approve the requested stack. |
| Financial sign-off | Synthetic review gates are executable. No bank terms were reviewed. | An identified human reviewer must verify exact excerpt, scope, effective date, units, exceptions and alternative routes before publishing each changed rule. |

## Private approved inventory

Keep the manifest, source captures, pricing inputs and secrets outside the release tree. For each document rule, set `product` and `category` only when the scope is known. `authority` can distinguish product pages, published terms, fee schedules and policies. Leave unsupported categories and ambiguous product ranges available for raw retrieval when within the approved scope. A source category is metadata from the manifest. It does not instruct precedence between contradictory documents.

From `backend/`, after approval, set `COMPASS_RETRIEVAL_PROFILE=g4-approved`, choose `COMPASS_PROVIDER_MODE=deterministic-only` for the source-only rehearsal, and set `COMPASS_ALLOW_LIVE_CRAWL=1` for the approved process. Run migrations and the inventory refresh. The first complete crawl creates a candidate. The same worker runs repeatedly without `--once`. Run `app.content` with `--resume RUN_ID` to reuse exact versions from a recent failed run of the same manifest. Resume re-discovers the inventory and preserves the original fetch timestamp. A worker interrupted before recording a crawl starts that crawl again.

```text
alembic upgrade head
python -m app.evolve --manifest /secure/approved-manifest.json --once
python -m app.intake APPROVED_CANDIDATE_RELEASE --limit 10
```

Inspect each source’s status and extracted evidence before broadening scope. Separate the discovered, fetched, reused, extracted, indexed, excluded, failed and pending-review counts. Complex PDF tables, OCR and ambiguous merged headers require reviewed extraction. The release withholds unavailable or disputed evidence. The 24-hour freshness window is measured from successful verification of the exact bytes. A timeout or rate limit leaves existing evidence available only within that window. A confirmed removal or material change quarantines dependants immediately after detection. A conflicting authority or date requires review, including explicit effective dates for time-sensitive policy. The approved Compose overlay starts runs on a 20-hour interval to leave headroom for processing and recovery. Full-corpus performance must be measured against the authorised inventory.

## Approved provider canary

After approval, set `COMPASS_PROVIDER_MODE=live`, `COMPASS_ALLOW_PROVIDER_CALLS=true`, `COMPASS_PROVIDER`, `COMPASS_EMBEDDING_MODEL`, `COMPASS_EMBEDDING_DIMENSIONS` and `COMPASS_GENERATION_MODEL`. Use the approved OpenAI credential or the Bedrock identity and region. For speech, separately configure `COMPASS_ALLOW_SPEECH_CALLS` and `COMPASS_SPEECH_MODEL`. Optional model rate variables are `COMPASS_COST_INPUT_PER_MILLION_USD`, `COMPASS_COST_OUTPUT_PER_MILLION_USD` and `COMPASS_COST_EMBEDDING_PER_MILLION_USD`. Fill those from approved rates for the configured models and keep speech costs separate if applicable.

```text
python -m app.model_adapters --canary
python -m app.intake APPROVED_CANDIDATE_RELEASE --limit 5 --model
python -m app.search --release APPROVED_CANDIDATE_RELEASE --max-batches 1
```

Complete candidate indexing before live evaluation. Supply exact item reviews with the review role, then activate with the publish role. First try a known factual question and verify genuine pgvector results and citations against the original evidence. Assess an independently reviewed condition with the deterministic engine. Exercise a Hindi or Hinglish query, and verify any approved audio separately. Capture per-call usage, elapsed time and the approved price basis. Keep original policy excerpts as authoritative text. General translated banking answers remain an evaluation gap.

Use `python -m app.benchmark PRIVATE_DEVELOPMENT_SET --live` for the bounded comparable runner, with a maximum of 20 unique cases. Its records include a release pin, vector and hybrid relevance and first relevant rank, answer and citation checks, supported coverage, unsupported answers, rule outcomes, latency and shared embedding usage. Treat null metrics as unevaluated and independently score nuance, correctness and escalation. Reserve the untouched final set for G5.
