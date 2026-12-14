# Engineering decisions and specification audit

Reviewed the official challenge brief, participant guide, design submission, and `MASTER_SPEC.md` on 13 December 2026. Source files remain local under the ignored `references/` directory. The official brief governs functional obligations and the guide governs sandbox operations. The deck records design commitments and illustrative choices.

| Finding | Resolution |
| --- | --- |
| The deck’s appendix calls cloud operations optional. The brief §§3C and 7 expects a deployable, secure system and evidence for scale, reliability, operations, and cost. | Treat cloud architecture and demonstrations as submission requirements. G0 uses local execution. |
| The deck proposes ECS, Redis, and `/v1/search`. The engineering specification proposes modular Postgres-first services, defers Redis, and establishes `/api/v1/query`. | Use `/api/v1/query` and one PostgreSQL database in G0. Select deployment infrastructure after organiser access, regional constraints, service permissions, and budget are verified. |
| The design’s selected products define structured-rule coverage. The brief §3B requires automatic crawling and refresh of all authorised content within 24 hours plus monitored admin-triggered refresh. | Keep full authorised inventory and refresh as a separate acceptance measure. Organiser-approved host scope, failures, exclusions, and timestamps must be auditable. |
| The design commits to English, Hindi, Hinglish and speech input. The brief describes these as experience options or bonuses, while requiring contextual follow-ups as part of the minimum. | Carry the language and voice commitments forward. Track follow-ups separately from optional UI features. G0 handles narrowly scoped English questions only. |
| The Master Spec and deck do not pin the same final portal timing. The guide also asks for cleanup by the presentation or organiser instruction. | Use 20 December 2026 for project planning. Confirm portal cutoff, demonstration availability, and cleanup sequence with organisers before deploying. |
| The organiser's Phase 4, the deck's Foundation/Differentiation/Integration stages (slide 15), and internal G0–G6 gates use different labels. | Keep the organiser's round separate. Map Foundation to G0–G1, Differentiation to G2–G3, and Integration to G3–G6, with G3 as the bridge. The deck's capabilities and the internal exit criteria remain in force. |
| The deck allocates tentative workstreams to named teammates. | Prakyath Nandigam proposes primary implementation ownership. Teammate workstreams, independent reviewers, and the cloud cost owner await team confirmation. |
| The brief §10 expressly requires third-party licensing and separation of general information from personalised advice. | Track models, data, APIs, frameworks and licences for the submission. G0 provides only fictional, informational excerpts and never makes a personal eligibility decision. |

## G0 implementation decisions

- Use a generated English `tsvector` and GIN index for PostgreSQL full-text search. The migration enables the `vector` extension when the database offers it. An embedding adapter and vector search require approved model access and later evaluation. [PostgreSQL 18 text search documentation](https://www.postgresql.org/docs/18/textsearch-tables.html)
- Seed only local JSON sources labelled synthetic and scoped to `https://example.invalid`. Hash canonicalised source content and seal the initial release transactionally. Repeating the same corpus is a no-op. A changed corpus requires a fresh G0 database while staging, review, revocation and release replacement are deferred.
- Constrain retrieval to an explicitly named fictional product and one supported attribute. Scope and typed fixture metadata must agree with an independent FTS match in the evidence text. Unrecognised qualifiers, unsupported requests, multiple scopes and conflicting rows yield abstention. The answer is the exact evidence excerpt.
- Store a canonical snapshot in PostgreSQL. An evidence row points to an immutable chunk, so the exact excerpt, locator and source version can be joined to the snapshot without redundant copies. API timestamps use UTC.
- Require explicit provider mode. The `fixture` path performs deterministic retrieval without model calls. The `live` path reports unavailable. Provider protocols define generation, embeddings and transcription without registering implementations.
- The initial run used an isolated native PostgreSQL cluster because the Docker daemon was unavailable. Closure later verified Compose in a separate project and volume, with pgvector 0.8.7 installed by Alembic. The native cluster lacks the extension and remains usable for the keyword baseline. [Closure evidence](../evaluation/reports/g0/REPORT.md#g0-closure-verification)

## Delivery risks

The authoritative source inventory, source precedence policy, approved service permissions, available model quotas, production traffic expectations and exact portal requirements remain open. Test refresh coverage against the authorised URL denominator. Validate rule applicability and exceptions with independent evidence and report gaps explicitly. Keep the cloud spend under team control and confirm authorised AWS region and any documented exceptions before deployment.

## G1 implementation decisions

- Keep G0, synthetic G1, and approved G1 in separate release namespaces. G1 reuses source, chunk, evidence, and release storage with additional crawl-attempt metadata and stable chunk hashes. Treat an incomplete crawl as ineligible for activation. Scheduling, reviews and rule revocation remain later work.
- Prefer structure-preserving extraction and explicit limitations. HTML table rows retain headers and cell positions. Merged or ambiguous tables, PDFs needing OCR or table extraction, and overlong sections are recorded as incomplete. Effective dates come only from explicit ISO metadata or date labels.
- Use exact PostgreSQL vector distance over the selected model and dimension for the initial baseline. Test vectors have their own cache namespace and are excluded from application queries. RRF defaults to constant 60 and eight candidates per channel. Approximate indexing and any quality comparison require measured corpus evidence. [pgvector retrieval reference](https://github.com/pgvector/pgvector#querying)
- Keep the approved corpus and outbound models explicitly gated. A live answer selects evidence IDs and returns exact excerpts. Full claim verification and bank rule execution remain later work. The synthetic browser only accepts fixture-mode responses.

## G2 implementation decisions

- Use a bounded data-only rule language and decimal INR amounts. Check controlled fixture sentences in full before approval. An excerpt match or model confidence alone cannot approve a rule. The structured extraction interface does not invoke a model.
- Preserve prior operating modes and use `g2-local` for the compiled synthetic release. Queries without applicable approved rules use an exact supported excerpt, clarification or abstention. The readiness and query modes fail closed when live access is requested through the G2 fixture profile.
- Keep opening fees and balances separate from monthly calculations. For permission questions, retrieve the policy subject independently of the question's modal verb and require a matching subject plus an explicit policy decision in the same evidence sentence. Keep the inspected joint-application case in development.
- Serialize the current review view while answering and keep scoped graph budgets per product. This G2 decision gate is local. Automated refresh, change impact, staged publication and revocation orchestration remain assigned to the Evolve milestones.
