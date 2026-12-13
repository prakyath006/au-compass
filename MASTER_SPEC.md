# AU Compass — Master engineering specification

**Team:** Prompt Pirates (Prakyath Nandigam, Chandramuhilan M, Rahul Bind)  
**Challenge:** AUreka PS-01 — AI Discovery Challenge: AI-Powered Conversational Search Assistant  
**Version:** 0.1, 13 December 2026  
**Deadline:** 20 December 2026 (orientation schedule; reconfirm portal and upload requirements)  
**Status:** Proposed implementation contract, not evidence of a working prototype. Team assignments and technology choices require confirmation.

## 1. Source of truth and non-negotiables

Use the official `1_AI_Discovery.docx` as the functional and evaluation contract, `User manual2c81aab.pdf` as the infrastructure/security contract, and `AU_Compass_Prompt_Pirates_Submission.pdf` as the team's shortlisted design commitment. If conflicting, follow the latest official instruction and record the difference in `docs/decisions.md`. Phase 4 is the organiser's prototype round. The orientation schedule recorded for planning shows 11–20 December. Confirm the final portal cutoff separately. No actual API permissions or quota are assumed.

Official indicative scoring: answer quality/grounding/citations 30%; customer experience/accessibility/innovation 20%; security/privacy/responsible AI 15%; scalability/reliability/cloud 15%; integration 10%; evidence/evaluation 5%; cost/maintainability 5%. Qualification thresholds may override score. Sources: challenge sections 5, 7, 8, 10 and participant manual sections 2–11.

Only authorised public AU Bank content and synthetic test data. Do not crawl authenticated areas, bypass access restrictions, load-test the bank, collect customer secrets, or perform transactions. Confirm approved hosts and crawling rules before live ingestion. Keep source coverage honest: report authorised inventory, successfully parsed/indexed documents, exclusions, failures, and last successful check. All authorised content must be checked/refreshed within 24h; this is a requirement to measure, not an assumed achievement.

## 2. Architecture decisions

- Python 3.11/3.12 + FastAPI, Pydantic, PostgreSQL + pgvector, React + TypeScript; Docker Compose locally. Pin actual tested dependencies in lockfiles. One shared database and modular application; separate query and ingestion worker processes. Avoid graph DB, Redis, Kubernetes, and agent framework until a demonstrated need.
- Data paths: authorised sitemap/manifest → crawler → structured parser → immutable source versions and chunks → hybrid index; selected product families additionally → candidate facts/rules → evidence + scope validation → human approval of new/materially changed executable rules → active release. Original approved text remains indexed even if no rule exists.
- Query path: input redaction and safety classification → session context (sanitised) → intent/entity extraction → keyword + vector retrieval (when embeddings available), bounded graph expansion and validated rules where applicable → claim construction → evidence/scope/numeric verification → verified answer or clarification/abstention/escalation.
- Evolve: scheduled/manual refresh → hash then field-level diff → reverse dependency traversal → revoke affected stale critical facts/caches → candidate build → regression tests and approval → atomic release activation. Audit all transitions. Keep old snapshots for reproducibility, never serve a known-obsolete rule just because rollback occurred.
- Provider adapters for language generation, embedding and transcription; offline fixtures, live OpenAI, live Bedrock. Explicit configuration; no silent fallback. Treat provider failures as degraded operation/abstention, not fabricated success. Select real models after a small measured bake-off using available approved access. No model choice or rate limit is assumed.
- Proposed compute: choose one permitted deployment path after sandbox validation (small EC2 or suitable serverless/container service). S3 private snapshots, SQS/EventBridge where available, CloudWatch short retention, roles and secure parameters. Prefer local processing before paid inference; no external paid resources without team approval. Deploy only in authorised region(s); Mumbai by default, confirm Bedrock exceptions. No persistent credentials, no public databases or buckets.

## 3. Repository contract and ownership

```
au-compass/
  backend/app/{api,core,db,ingestion,compiler,retrieval,rules,verification,knowledge_cicd,providers,security}/
  backend/migrations/
  frontend/{src,widget}/
  evaluation/{datasets,baselines,metrics,reports}/
  tests/{unit,integration,adversarial,load}/
  fixtures/synthetic/
  infrastructure/
  scripts/
  docs/{decisions.md,requirements.md,api.md,threat-model.md,runbook.md}
  compose.yaml
  .env.example
  .gitignore
  README.md
```

Prakyath Nandigam proposes primary implementation ownership. Chandramuhilan M and Rahul Bind’s workstreams, contract ownership, review assignments and the cloud cost owner require team confirmation. Keep short-lived branches and small PRs, avoid force pushes, and integrate at least daily. Review changes to OpenAPI, migrations and fixture contracts with teammates. Arrange independent review of high-risk rules before executable rule releases.

## 4. Storage contract (logical schema)

IDs are UUIDs or stable text identifiers; use UTC timestamps. Store monetary values as decimal + currency, not float. Store source excerpt in original language and a location reference (section, page, or table cell). Persist approved text snapshots privately; no raw customer queries containing sensitive information.

| Entity | Key fields / invariants |
|---|---|
| sources | id, canonical_url unique, approved_scope, type, last_checked_at, last_success_at, fetch_status, etag, last_modified |
| source_versions | id, source_id, content_hash, snapshot_uri, fetched_at, effective_from/to nullable, parser_version; immutable |
| chunks | id, source_version_id, text, locator, language, embedding nullable, search vector; preserve table headers/footnotes |
| products | id, canonical_name, family, aliases |
| facts | id, product_id, attribute, typed_value, units, scope, evidence_id, effective dates, candidate/approved/disputed/revoked state |
| evidence | id, source_version_id, chunk_id, exact_excerpt, locator; excerpt must match source snapshot |
| rules | id, product_id, rule_kind, scope, expression JSON, validation state, version, review_id, effective dates |
| rule_evidence | rule_id, evidence_id; each material predicate needs evidence |
| edges | source_entity_id, target_entity_id, relation, evidence_id, release membership; constrained relation vocabulary |
| releases | id, parent_id, status, created_at, activated_at; one active pointer, atomic transaction |
| release_members | release_id, artifact_type, artifact_id/version; immutable once published |
| dependencies | upstream artifact/version → downstream artifact/version; indexed for reverse traversal |
| revocations | artifact/version, reason, detected_at; checked even against pinned releases |
| reviews | id, artifact/version, reviewer, decision, rationale, time |
| refresh_jobs | id, scope, state, started/finished, counts, failures, last_success |
| cache_entries | key, release_id, dependency_ids, expires_at, sanitized response; no cross-session leakage |
| sessions | opaque id, sanitized bounded context, expiry; do not persist real PII |
| eval_cases/results | id, source/version, expected facts/evidence/refusal, language, category, split, run metadata, scores |

For initial milestone implement only sources, source_versions, chunks, releases/membership and minimal evidence. Remaining migrations follow actual feature work. Embeddings must record model/dimension; never mix incompatible embeddings. Use database-native full-text search; do not assume BM25 when PostgreSQL FTS is used.

### Rule DSL

Allow a typed, finite grammar: `all`, `any`, `not`, leaf `field`, `op` (eq, in, gte, gt, lte, lt), typed `value`, `evidence_ids`; scope includes product, branch category, application channel, customer category and effective interval where known. Unknown attributes are UNKNOWN. AND: false dominates, otherwise unknown dominates; OR: true dominates, otherwise unknown dominates; NOT unknown is unknown. Missing or unverified evidence cannot result in a positive eligibility claim. Separate product eligibility, balance maintenance, charges and benefits; do not conflate them. Numerical fees use Decimal and approved formula/cap/tax scope; if missing, refuse the calculation. Do not execute model-produced code or SQL.

## 5. API contract v1 (team agreement before independent implementation)

JSON over HTTPS in deployment, localhost during development. OpenAPI generated from typed FastAPI schemas. Error envelope: `{error:{code,message,request_id}}`; no stack traces or secrets. Customer endpoints unauthenticated only as intended, with abuse/rate limits and origin policy (not a substitute for authorization). Admin endpoints require authentication and authorization, with no default public admin credentials. Dev auth never enabled in deployed mode.

| Method and path | Request / response |
|---|---|
| GET /healthz | process status, no secrets |
| GET /readyz | dependency state; distinguish fixture vs live readiness |
| POST /api/v1/query | `{query,session_id?,language?:auto|en|hi|hinglish}` → response below |
| POST /api/v1/transcribe | bounded audio upload → `{text,language}`; no raw audio retention by default; return explicit unavailable if no provider |
| GET /api/v1/admin/refresh-jobs | job status, coverage and failures |
| POST /api/v1/admin/refresh-jobs | authorised bounded refresh; return 202/job id |
| GET /api/v1/admin/reviews | candidate rules and evidence |
| POST /api/v1/admin/reviews/{id}/decision | approve/reject with rationale and audit |
| GET /api/v1/admin/releases | active/staged versions and change summaries |
| POST /api/v1/admin/releases/{id}/activate | require gates, transaction, audit; no activation if invalid |

Proposed query response:

```json
{
  "request_id": "req_example",
  "session_id": "opaque_session",
  "status": "answered",
  "answer": "Example answer [1].",
  "language": "en",
  "citations": [{"id":"1","url":"https://example.invalid/source","title":"Synthetic source","excerpt":"Example evidence.","source_version":"v1","locator":"section 1","checked_at":"2026-12-13T00:00:00Z"}],
  "claims": [{"text":"Example answer","citation_ids":["1"],"kind":"informational"}],
  "clarification": null,
  "escalation": null,
  "product_matches": [],
  "knowledge_release": "r1",
  "mode": "fixture",
  "latency_ms": 0
}
```

Statuses: answered, clarification, partial, abstained, escalated, unavailable. `mode` must distinguish fixture, live and deterministic-only operation. Fixture mode is visibly labelled on UI and must be disabled for scored live demonstrations. Use a structured product match with satisfied/unsatisfied/unknown conditions and citations, never a guaranteed eligibility decision. Return no financial fact that lacks valid evidence. A citation must resolve to approved evidence; never invent URLs or cite a source merely because it was retrieved. Check revocations before serving any claim, including cached responses. When a high-risk fact is revoked, withdraw affected information until a validated replacement is active.

## 6. Ingestion, Compile, Verify, Evolve acceptance gates

**Ingestion:** allowlist approved hosts and paths; check redirects at every hop, reject private/link-local targets, cap downloads, parse only supported media, rate-limit to approved constraints, handle 429/503 with bounded retry, record exclusions/failures. Preserve headings, tables, footnotes and FAQ associations. Hash normalized content without dropping meaningful numeric changes; conditional fetch if supported. Record coverage/last success. Offline fixtures must use synthetic labels, not impersonate live bank data.

**Compile:** extract typed JSON using model when live access is available. Validate schema, evidence existence, semantic entailment (not just string match), units, scope, conflicting facts and effective dates. Scores are review signals, not proof. Candidate rules are non-executable until approval; independently review expected boundary/exception cases. Defer full automatic rule coverage; prioritise savings account examples, then FDs/cards/charges based on validated coverage. Outside compiled coverage, provide cited general information or abstain, not an eligibility verdict.

**Verify:** keyword and vector candidates fused by RRF; tune on development split. Graph expansion bounded by edge type, hop and candidate budget, with version/scope checks. Prefer deterministic facts/calculations for supported intents. Verify all material generated claims, numbers and scope before delivery; if not supported, remove/regenerate once or abstain. Never stream unverified text. Use progress indicator while verifying. Clarify missing necessary conditions. Source precedence follows bank-approved policy and overlapping applicability; date alone is insufficient. No automatic resolution when authoritative precedence is uncertain.

**Evolve:** source change detection must invalidate critical affected answers immediately upon discovery (not just after publishing). Use hash + field diff, dependencies, staged release, regression gates and approval, atomic activation, cache invalidation; queue failed updates for review. A rollback must not bypass revocations. Demonstrate a simulated change on clearly marked synthetic/test snapshots, not modifying the bank website.

**Security:** redact/detect sensitive input before model calls and logging; do not ask for OTP/PIN/card/account details, do not store real personal data, use synthetic test patterns only. Treat retrieved text as untrusted data; ignore instructions in documents; HTML escaping and safe rendering, no arbitrary URL/tool access by model. Use bounded contexts, max tokens/timeouts/retries, protected admin routes and per-session isolation. Audit data, no raw secret logging. Do not claim jailbreak-proof. Threat model covers direct/indirect injection, source poisoning, SSRF, auth bypass, cross-session leakage, XSS and resource abuse.

**Experience:** responsive keyboard-accessible widget, citations and clarification, source details, comparison cards and official escalation links; English/Hindi/Hinglish including misspellings; voice-to-text via approved provider. Preserve factual values across translation. One script or npm integration with config, no browser secrets, versioned API and rollback. Test actual embedding into a separate sample page.

## 7. Evaluation contract and release evidence

Maintain development and held-out question sets, independently verified expected answers, required evidence and acceptable abstentions. Group variants and closely related source questions into the same split to avoid leakage. Freeze held-out set before tuning; do not claim hidden judge accuracy. Dataset goal from proposal: 300 base questions + 100 translated variants (50 matched questions in three languages including originals). Include multi-source, ambiguous, multi-turn, comparisons, typos, adversarial, out-of-scope, change and numerical cases. Track actual case counts; report shortfalls honestly. A human reviewer verifies a meaningful sample and adjudicates disagreements, with rubric and sample size recorded.

| Measure | Definition / target from proposal where applicable |
|---|---|
| Answer correctness | independently adjudicated correct / evaluated; target ≥95%; report coverage and abstentions separately |
| Citation correctness | supporting applicable citations / assessed citations; target ≥98% |
| Citation completeness | material claims with valid support / material claims |
| Retrieval relevance | Recall@k and evidence-level precision@k; report k |
| Completeness | required answer elements delivered / expected |
| Unsupported claim rate | unsupported material claims / material claims, target ≤2% |
| Rule accuracy | correct evaluated outcomes / reviewed rule cases; target 100% on validated rules |
| Refusal/escalation | correct decisions / labelled cases, target ≥95%; report false refusals on answerable queries |
| Language | same 50-question subset en/hi/hinglish, side-by-side scores |
| Latency | end-to-end p50/p95, timeouts included/reported, target p95 ≤5s text |
| Concurrency | own deployment only: ramp 1/10/25/50/100 users; errors, throughput, p95, duration |
| Cost | actual tokens, provider charges and infrastructure estimate/observed bill; cost per interaction |
| Freshness | coverage, last success, maximum age, failed refresh count, change propagation time |

Compare A vector RAG, B hybrid RAG, C full AU Compass with the same approved corpus, held-out cases, model and comparable token budgets; document differences. Run ablations on structured-rule/graph/verification paths if time. Report actual live model runs and errors, never substitute fixture responses or generated synthetic judge labels as proof. Save run ID, git SHA, model/config, corpus release, dataset hash, timestamps, raw sanitized outputs and scoring script. Do a small live canary immediately after access; do not postpone live testing until final day.

## 8. Budget and deployment gate

$100 AWS team budget. Internal $70 operating ceiling and $30 reserve; confirm actual remaining balance and separately available OpenAI quota. Budget alerts lag. Track usage twice daily; cap agent/tool loops, input/output tokens, retries and concurrent model calls; collect per-call token counts. No personal API spend without agreement. Prefer pay-per-use, avoid NAT, always-on expensive services, provisioned throughput or cross-region resources without permission. Tag resources Owner and Project, short log retention, SSO/MFA, no long-lived keys, no public DB/S3. Test health, authorization, rate limits, monitoring and cleanup. Production readiness claims distinguish deployed prototype from documented HA/DR plans; do not claim multi-AZ if not implemented. Confirm with organisers when demo environment must remain available relative to cleanup requirement; retain reproducible deployment and export evidence.

## 9. Delivery milestones (proposed, subject to actual team progress)

G0–G6 are internal gates within the organiser's Phase 4. The Idea Phase deck's slide 15 describes three delivery stages. Foundation maps to G0–G1, Differentiation to G2–G3, and Integration to G3–G6. G3 bridges knowledge lifecycle work and the first integration features. The dates below are the current internal plan. Slides 4–9 retain the original Compile, Verify and Evolve commitments.

| Gate | Date | Exit condition |
|---|---|---|
| G0 | 13–14 Dec | Repo, contracts, local database, synthetic end-to-end request through actual HTTP and UI; explicit fixture mode, citations/abstention tested |
| G1 | 14–15 Dec | Approved source sample ingested, live model canary if credentials arrive; baseline retrieval + citations; real corpus coverage report begins |
| G2 | 15–16 Dec | Validated typed extraction, three-valued rule engine, evidence checks, bounded graph retrieval; real-data regression cases |
| G3 | 16–17 Dec | Change lifecycle + revocation + review, widget, multi-turn and multilingual, voice when available |
| G4 | 17–18 Dec | Demonstrated automatic refresh within 24 hours across the authorised inventory, monitored admin-triggered refresh, deployable prototype, admin auth, security checks, integration demo |
| G5 | 18–19 Dec | Frozen held-out evaluation, live baseline/full runs, human review, load and cost report, defect fixes |
| G6 | 20 Dec | Reproducible setup, recorded demo, final report/slides, submission verification; target before evening |

If provider access is late, keep implementation/test work local and raise blockers via organisers. Do not present mock mode as completed. If scope is tight, cut graph sophistication and broad structured compilation before sacrificing citations, safety, refresh, integration or evidence. Keep mandatory gaps explicit.

## 10. Official requirement and deliverables traceability

See the [requirements matrix](docs/requirements.md) for gate assignments and verified status. The [G0 execution report](evaluation/reports/g0/REPORT.md) records the synthetic foundation evidence.

| Official requirement / deliverable | Proof to collect |
|---|---|
| Approved-source QA, citations, contextual follow-ups, unknown handling, official escalation (sections 2, 3B, 5) | live API/UI runs, traceable evidence, multi-turn test set, refusal matrix |
| All authorised content checked/refreshed ≤24h, on-demand admin refresh and monitoring (3B) | inventory/coverage, job timestamps, failure/retry report, staged release demo |
| Accessible UX, language, voice (3A, bonus 9; committed in team proposal) | widget screenshots/demo, keyboard/mobile test, matched language results, speech samples |
| Security/privacy, known limitations (3C, 10) | threat model, adversarial report, sanitized logs, auth and secret checks |
| Cloud/scaling/cost/HA/DR and dev/test/prod considerations (3C) | deployment diagram, measured load results, actual spend, recovery plan, environment separation |
| Plug-and-play integration (4, 5) | script/SDK, sample host page, API version docs, rollback notes |
| Working demo, source/setup, diagrams/stack, ingestion and API docs (7) | accessible demo URL if approved, repo commit, README, architecture and data-flow docs |
| Evaluation dataset/methodology and detailed metrics, load/security results (3B, 7) | versioned cases, scoring script, baseline outputs, human review, cost/latency/load/security reports |
| Monitoring, limitations and improvements, recorded demo, final presentation/live demo (7) | runbook, metrics, limitations list, video, final slides |
| Third-party disclosure and general-information boundary (10) | inventory of models, datasets, APIs, frameworks and licences, plus evidence of bounded advice and transaction routing |

Do not mark an item complete solely because code exists. Acceptance requires execution evidence. Final portal-specific file/URL formats are not yet confirmed; obtain them separately.
