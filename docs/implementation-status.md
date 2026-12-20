# Implementation status

## Submission checkpoint · 20 December 2026

- The private bank corpus has four approved sources, 175 evidence chunks and four reviewed executable rules. The December 20 recaptures passed source and financial evidence comparison and were activated on both the isolated local deployment and the Mumbai private AWS rehearsal (`6543cf195b287ebb00c6f78452cd8a3b74b9c035`, active knowledge release `approved-4faf94ce3138fda588c16308dedc43428987edb4382af84e9510857347ca7c85`, Recovery Safety Fence `phase=ready`, `database_matches=true`). Coverage excludes the unapproved charges documents and unsupported FAQ tables. The public HTTPS demo runs through a dedicated loopback-only customer allowlist proxy with `deterministic-only` mode, paid inference disabled, live crawling disabled, backend speech disabled, and Knowledge Operations restricted to private SSM access.
- Final public-demo refinement branch `feature/public-demo-p0-fix` (frozen at `1a23a3369544ab769f2e015557412e5d6aa4dba1`) updates the UI copy to explicitly scope the three verified AU Bank product categories, restricts approved-corpus starter and follow-up suggestions to the four verified passing questions, completes deterministic conversational intent handling (`greeting`/`capabilities`), adds narrow `indian_citizen` parsing, and restores browser-native Web Speech API voice input with local-first privacy consent and zero backend audio uploads.
- The offline recapture command prepares timestamped, hash-pinned batches and emits an evidence diff for review. The worker can reuse existing reviews and vectors when the persisted evidence is identical. Material changes require review before the publish role can activate a new release.
- The private Mumbai rehearsal exercised the customer assistant, Knowledge Operations and widget. The rehearsal uses SSM access and a single host. Public HTTPS remains subject to organiser permission.
- The competition candidate branches directly from frozen answer-engine checkpoint `54da050be003e562abb183be594f6f27d0724380`. The candidate retains the frontend, deployment and recovery history already merged through `main`. The competition overlay pins normalization OFF and provider retries to zero.
- The fresh 30-case held-out comparison captured 90 final responses with blinded, AI-assisted adjudication and no independent human review. Compass OFF scored 15/30 on semantic correctness, 9/21 on answerable cases, and 17/31 on citation completeness. It correctly abstained on 3/3 unsupported cases and refused 2/3 security cases. The conventional vector baseline and Compass ON each scored 17/30 on semantic correctness. See the [locked comparative results and limitations](../evaluation/reports/p0-2/FINAL_COMPARATIVE.md).
- The controlled release includes a narrowly scoped post-benchmark credential refusal change in `5b90d996e10de90f3c879115d7ed3bf6baa93e1a`. The frozen metrics still describe `54da050`. See the [official compliance matrix and submission checklist](competition-compliance.md) for release-specific evidence and remaining gates.

## G0 verified locally

- PostgreSQL 18.4 initialised with Alembic revision `0001_g0`. Five fixture sources across two fictional products produced five immutable source versions, ten chunks and evidence records, and one active release. Re-running ingestion kept the same counts and release ID.
- FastAPI served `/healthz`, `/readyz`, and `/api/v1/query` over HTTP. The deterministic baseline returned one traceable excerpt for supported scope and abstained for unsupported scope. Live-mode readiness and query calls returned HTTP 503 in integration tests.
- React and TypeScript built successfully. Playwright exercised the UI against the real backend, including loading, citations, abstention, safe error messaging and literal text rendering.
- Backend integration tests exercised the migrated PostgreSQL database, checked citation provenance, rejected sensitive input, verified request limits and checked controlled exception responses.
- Closure verified the full Compose stack on PostgreSQL 18.7 with pgvector 0.8.7. The initializer migrated and seeded the container database, the backend returned the persisted citation through the Vite proxy, and the browser tests passed against Compose.

## G0 environment limits

The isolated native PostgreSQL installation lacks pgvector. Compose provides the verified pgvector path. The G0 application uses PostgreSQL full-text retrieval and intentionally leaves model-backed similarity retrieval to a later gate. See the [closure evidence](../evaluation/reports/g0/REPORT.md#g0-closure-verification).

## Later milestones

Authorised content ingestion, provider integration, compiled rules, hybrid search, release changes and revocations, contextual follow-ups, multilingual and voice UX, the embeddable widget, deployment and final evaluation are tracked in the [official requirements matrix](requirements.md). Prakyath Nandigam proposes primary implementation ownership. Teammate responsibilities remain subject to confirmation.

## G1 locally verified and externally blocked

The synthetic path uses sitemap discovery, scoped crawling, structural extraction, immutable versioned evidence and PostgreSQL keyword retrieval. Similarity storage and fusion are exercised locally with integration-only vectors. The approved corpus, provider canary, semantic-quality comparison and live evidence remain blocked pending organiser authorisation. See the [G1 report](../evaluation/reports/g1/REPORT.md) for execution details.

## G2 locally verified and externally blocked

The synthetic Compose profile compiles candidates, applies explicit fixture reviews, traverses a bounded PostgreSQL graph, evaluates approved rules and verifies claims against the active release. It returns documented eligibility conditions, decimal fees, product comparisons and applicable clarification. Live structured extraction and authorised banking accuracy remain blocked. See the [G2 report](../evaluation/reports/g2/REPORT.md).

## G3 synthetic release operations and customer experience

The G3 Compose profile runs a PostgreSQL-backed refresh worker and an authenticated operations dashboard. Confirmed changes suspend obsolete source versions across retrieval and structured execution until an evidence-specific candidate passes deterministic checks, review and atomic activation. The customer interface adds bounded product context, localized controls, explicit voice capture and a versioned embeddable widget.

The approved full-corpus inventory, production refresh service, approved interpretation and transcription providers, bank escalation destinations, financial sign-off and live evaluation remain dependencies. See the [G3 report](../evaluation/reports/g3/REPORT.md) for execution evidence, scope limits and the readiness decision.

## G4 deployment rehearsal and live integration blockers

The G4 approved-inventory path reuses the scoped crawler and separates raw indexing from typed proposals. Simple HTML and PDF tables preserve exact locators. New categories within the typed schema come from the manifest, and review gates apply to proposals from both deterministic extraction and configured models. Transitive invalidation and a 24-hour freshness limit protect stale evidence across retrieval and execution. PostgreSQL shares bounded session context, and the operations API enforces separate monitoring, refresh, review and publication roles.

The hardened release Compose configuration was exercised on loopback with PostgreSQL and pgvector. The Mumbai deployment plan and infrastructure template are prepared. The G4 milestone preceded the private AWS rehearsal, approved source intake and later paid evaluation. Bank policy sign-off for customer deployment remains pending. See the [G4 report](../evaluation/reports/g4/REPORT.md) and [integration dependencies](g4-integration.md).

## G5A evaluation preparation

The pinned comparative runner, reviewer template and split audit are ready for local rehearsal and later authorised evaluation. Development cases, adversarial evidence tests, isolated load and the knowledge lifecycle replay ran against the local stack. This preparation milestone preceded the [fresh three-arm evaluation](../evaluation/reports/p0-2/FINAL_COMPARATIVE.md). See the [G5A preparation report](../evaluation/reports/g5/PREPARATION_REPORT.md).

## Consolidated release candidate (`feature/final-integration`)

All verified local engineering packages are consolidated on `feature/final-integration`, combining:

- **Scalability and reliability (Package A)**: Configurable bounded admission queuing and deadlines (`RequestBoundary`), minimised DB checkout duration across model waits, explicit multi-worker/replica pool sizing, decoupled session expiration cleanup, response-finalisation `ServingFence` safety re-validation, and trusted-proxy client IP extraction.
- **Observability and operational resilience (Package B)**: Multi-worker PostgreSQL-backed telemetry buckets (`0006_observability`), non-sensitive request correlation IDs, corpus health/refresh vs poll distinction, operation-typed model usage and pricing accounting (`model_usage_events` + persistent `model_usage_totals`), lightweight operational alerts, and backup/restore verification.
- **Knowledge gap intelligence and safe feedback (Package C)**: Privacy-preserving structured gap categorisation (`knowledge_gap_buckets`), scoped opaque feedback tokens with bounded retention (`answer_feedback_tokens`, `answer_feedback_events`), approved vs fixture corpus separation, and read-only advisory improvement insights (`GET /api/v1/admin/gaps`, `GET /api/v1/admin/feedback`).
- **AU-inspired UI refinement & G4B crawler fixes**: Brand-led light/navy UI across customer discovery, Knowledge Operations dashboard (including operational alerts and gap/feedback analytics), and embeddable widget (`frontend/src/main.tsx`, `frontend/src/admin.tsx`), alongside G4B sitemap/crawler enhancements (`backend/app/crawl.py`).

See the [final integration report](../evaluation/reports/final-integration/REPORT.md).

Approved readiness and answer finalisation compare the PostgreSQL checkpoint from `0008_recovery_fence` (current Alembic head: `0011_live_budget`) with a separate safety record. The record preserves source invalidations and rejected releases. Restored or interrupted deployments require reconciliation, a fresh authorised inventory and explicit activation. See the [independent acceptance report](../evaluation/reports/independent-acceptance/REPORT.md) and [recovery procedure](../LIVE_INTEGRATION_RUNBOOK.md#9-historical-database-recovery). The local SQLite adapter supports same-host replicas. Independent storage across host failures and the AWS restore workflow remain deployment requirements.

## G4C Conversational Intelligence Layer (`feature/conversational-intelligence`)

Builds on `5edc2176` with a database-driven conversational planning, resolution, and verification pipeline while preserving every deterministic financial, citation, quarantine, and recovery boundary:

- **Schema-constrained `QueryPlan` & DB entity/alias resolution ([planner.py](../backend/app/planner.py))**: Dynamic resolution of full names, unique short aliases, ambiguous-alias clarifications, and spelling variations against the active release catalog, plus English/Hindi/Hinglish routing, threshold operand extraction, social/capability intents, and strict untrusted model-plan validation.
- **Release-bound multi-product session context (`0010_conversational_context`, [conversation.py](../backend/app/conversation.py))**: Stores ordered `active_products`, `last_attribute`, and bound `release_id` so multi-turn follow-ups work across single and compared products and automatically invalidate across release switches or quarantines.
- **Unified reasoning & concise comparative calculations ([g2_query.py](../backend/app/g2_query.py), [search.py](../backend/app/search.py), [answer.tsx](../frontend/src/answer.tsx))**: Prevents non-English requests from bypassing deterministic comparison/discovery/fee/eligibility execution, computes evidence-verified decimal differences, and omits unrelated eligibility/fee clutter on simple balance questions.
- **End-to-end deadline coordination & SDK client reuse ([model_adapters.py](../backend/app/model_adapters.py), [main.py](../backend/app/main.py))**: Shared `RequestDeadline`, warm SDK client reuse/startup pre-warm, configurable `reasoning_effort`, fine-grained stage timing telemetry, and graceful optional evidence-selection skipping near timeout.

See the [G4C conversational verification report](../evaluation/reports/g4c-conversational/REPORT.md).

## Live AI Product Experience (`feature/live-product-experience`)

Extends `e2b53d6` into a complete interactive conversational banking product backed by configured OpenAI credentials (`gpt-6-luna`, `text-embedding-3-small`, `gpt-transcribe`) over clearly labelled synthetic banking data (`http://127.0.0.1:55280/`):

- **Atomic $5.00 live budget guard (`0011_live_budget`, [observability.py](../backend/app/observability.py), [model_adapters.py](../backend/app/model_adapters.py))**: PostgreSQL-backed pre-dispatch spend reservations (`model_budget_ledger`), per-request attempt cap, WAV duration cap, zero uncontrolled retries, and fail-closed HTTP `503` if budget is reached.
- **Verified grounded response generation ([planner.py](../backend/app/planner.py), [main.py](../backend/app/main.py))**: Strict OpenAI JSON Schema normalization (`_strict_openai_schema`), `explain_answer`, and server-side numeric/citation verification (`verify_generated_explanation`) with automatic deterministic fallback.
- **Modern multi-turn UI & dedicated widget ([main.tsx](../frontend/src/main.tsx), [answer.tsx](../frontend/src/answer.tsx), [styles.css](../frontend/src/styles.css))**: Persistent `localStorage` threads, compact bottom Enter-to-send composer with microphone controls, context-aware follow-up chips, turn-scoped source drawers, dedicated `?embed=1` widget, and preserved `?admin=1` operations dashboard.

See the [live product readiness report](../evaluation/reports/live-product/REPORT.md).

Full-bank inventory approval, independent human review, bank policy sign-off and approval to restart or update the private AWS rehearsal remain pending. See the [live integration runbook](../LIVE_INTEGRATION_RUNBOOK.md).
