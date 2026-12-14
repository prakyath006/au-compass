# Implementation status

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

The synthetic Compose profile compiles candidates, applies explicit fixture reviews, traverses a bounded PostgreSQL graph, evaluates approved rules and verifies claims against the active release. It returns documented eligibility conditions, decimal fees, product comparisons and applicable clarification. Live structured extraction and authorised banking accuracy remain blocked. See the [G2 report](../evaluation/reports/g2/REPORT.md). Evolve's full release workflow and G3 work have not started.
