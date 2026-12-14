# AU Compass G2 execution report

**G2 local acceptance · PASS. Live acceptance · BLOCKED.** The complete synthetic pipeline ran through Docker Compose, PostgreSQL, FastAPI and React. Approved AU Bank sources, live structured extraction, semantic quality and real banking accuracy remain unverified.

## Checkpoint and traceability

G1 checkpoint `51fedbc81d319643f943b1ce09e5a632c16f7164` records `feat: implement locally verified ingestion and hybrid retrieval foundation`. The checkpoint was created on `feature/g1-ingestion-retrieval` after the 24 backend tests and four browser tests passed. The only checkpoint adjustment marked PDFs as binary so Git preserves the exact fixture bytes. G1's approved-content and live acceptance remained blocked.

The official brief §§3B and 5 requires evidence and applicability for comparison and eligibility, honest withholding, and measured evaluation. The shortlisted proposal slides 4–8 place structured compilation, reviewer approval, rule execution and evidence checking in Compile and Verify. Slide 9 assigns change detection, revocation and staged release orchestration to Evolve. G2 implements the local compiler and reasoning slice and preserves the original G0–G6 roadmap in `MASTER_SPEC.md`. The participant manual's access, cost and data restrictions apply. No paid call, live crawl or AWS provisioning occurred.

## Schema, compiler and review boundary

Alembic `0003_g2` added release-scoped `knowledge_products`, typed JSONB `knowledge_items`, `knowledge_reviews`, and `knowledge_edges`. Items retain a stable content-derived identifier, product and type, typed operands and units, applicability, explicit effective date, extraction method, and a versioned evidence reference. The source URL, locator, excerpt and immutable source hash join back to the G1 snapshot. Unknown or inapplicable values remain distinct from zero and false. The synthetic product catalogue exercises savings balances, rates, channel and benefit facts, eligibility, fees and exceptions. The schema supports other enumerated product categories and a policy fact type. No corpus-wide rule coverage is claimed.

The compiler accepts Pydantic-validated candidates through an explicit structured-extraction interface. It checks the whole supported synthetic sentence pattern independently of the proposed candidate. This validates numeric values, currency and units, source date, product provenance, branch and channel scope, existing-customer requirements, both alternative-balance paths, and the salary exception. Unknown formats stay invalid. Overlapping divergent definitions become conflicts. In particular, the two Ash balance notices are blocked. A real model was never called, and the structured interface is preparation for future approved extraction.

The DSL permits bounded `and`, `or`, `not`, `unknown`, equality, inequality, numeric comparisons and enumerated membership across age, monthly balance, fixed deposit, existing-customer status, branch, channel and customer category. Validation caps depth at five and total nodes at 24. INR calculations use `Decimal`, a minimum-balance shortfall, the reviewed percentage and cap, and two-decimal half-up rounding. Three-valued logic retains missing fields only when they can affect the result.

Compile starts each record pending. The local database-backed reviewer CLI can approve or reject a pending item and revoke an approved one, with a recorded reviewer and rationale. It revalidates before approving. Compilation and review changes are serialized against the query's decision snapshot. `fixtures/g2/reviews.json` deliberately designates 16 synthetic fixture items with exact release and item IDs. This is fixture approval only. The two Willow rules remain pending, and the two conflicting Ash notices remain blocked. There is no public approval endpoint.

## Graph, routing and claim verification

PostgreSQL edges link approved product facts and rules to evidence, supported exceptions and matching fee-threshold dependencies. Traversal filters by release, review state, product, applicability and effect date, with a visited set and fixed budgets. The default depth is two. A comparison or discovery has at most four roots, with a 13-node and five-evidence budget per product. Rule replies use one named product. Product discovery labels satisfied, unsatisfied and unknown criteria among indexed products without suitability ranking.

General questions retain G1 text retrieval and verified excerpts. A narrow router selects comparison, discovery, eligibility or monthly fee workflows. It abstains on unrelated charge attributes and avoids substituting a monthly fee or balance for an opening one. The verifier re-reads the approved item and exact source snapshot, rejects evidence outside the active release or query's available set, checks requested type and scope, and recomputes the proposed execution trace. Clarification cites the applicable rule text without asserting eligibility. A permission answer quotes the supporting sentence. Retrieved text acts as data, and assertions beyond the deterministic grammar remain deferred to authorised semantic verification.

### G1 joint-application regression

G1 retrieved the Alder eligibility excerpt but required the question token `allow` in its answer gate. The evidence expressed the decision as `unavailable`. G2 separates a permission question's modal wording from its subject and requires the matching subject and an explicit policy decision in the same retrieved sentence. Both `Does Alder Savings allow joint applications?` and `Are joint applications permitted for Alder Savings?` return “Joint applications are unavailable.” A joint-overdraft variant abstains. The inspected question and its paraphrase are development regressions. The original held-out file remains historical evidence of the G1 failure.

## Runtime and HTTP evidence

The separate `au-compass-g2-verification` project used PostgreSQL 18.7 and pgvector 0.8.7 on loopback `55435`, API `58002`, and UI `55174`. The Compose initializer applied the schema, ingested the sources and applied the pinned fixture approvals. It exited zero. The DB, backend and frontend ran, and `/readyz` reported `ready` in fixture mode. The native databases and unrelated Docker projects were preserved.

SQL confirmed `0003_g2`, 16 approved valid items, two valid pending items, two pending conflicts and 16 review audit records. The local release contained nine indexed synthetic sources and 30 chunks. The graph held nine relationship types, including 20 supporting-evidence edges, six exception edges and three fact-dependency edges. Release `local-777fd39b5b976db21f03ddeb124578ac67cd9fc7d0e8dc846042182372fbe12b` was shared by the executed HTTP and comparative checks.

| Actual HTTP case | Result | Evidence IDs | Request ID |
| --- | --- | --- | --- |
| Bank-statement definition | Answered | 38 | `9417862fca0141de8a3b16ba7d83029b` |
| Juniper at the age and monthly-balance thresholds | TRUE | 11 | `0bf00a4e58834b158b0508564fefd92a` |
| Juniper below minimum age | FALSE | 11 | `81c532f818be4f73863fe69c53f31cde` |
| Juniper with age missing | UNKNOWN and targeted clarification | 11 | `c5800b2c32d24e209af47cf9b170c6a4` |
| Juniper with qualifying alternative fixed deposit | TRUE | 11 | `c3f64d8dd7f145af88375f07e9318dd9` |
| Juniper and Maple balance comparison | Two distinct product facts | 13, 19 | `a0b883ad8e734eef917b440bb5e23683` |
| Juniper zero-balance fee case | INR 80.00 after applying the cap | 12 | `047c149d163444b6b69255710aed914e` |
| Unsupported overdraft interest | Abstained | — | `c712da3e3edd4c67997dca4776faa3c5` |
| Pending Willow eligibility | Abstained | — | `bd5e1b66349f4242bb2f0a3a7c737ac8` |
| Conflicted Ash balance | Abstained | — | `42e27606ddea47d6ac064af33453a2f6` |
| Corrected Alder joint applications | Answered with exact policy sentence | 35 | `06f2b5fe8cd54c03b53dbe284337fa6b` |

A synthetic sensitive-input request returned HTTP 422, and the marker was absent from the backend and PostgreSQL container logs. The integration tests also rejected extra sensitive fields through the request schema, improper citations, and an attempted live selection of the synthetic profile. During the initial checkpoint run, pytest printed the disposable G1 database password in a connection traceback while its container was stopped. I rotated it, updated the ignored configuration, and ran subsequent tests with restricted traceback output. The credential was excluded from Git.

## Comparative synthetic evaluation

`python -m app.g2_eval ../evaluation/datasets/g2/development.json` and the corresponding `held_out.json` invocation sent identical JSON requests to both ASGI profiles on actual PostgreSQL and confirmed that both used the same release. G1 used its existing keyword evidence baseline. G2 used keyword evidence or the bounded graph according to the routed request. Outcomes and locators were authored from the independent fixture expectations before scoring. Joint-application regressions appear only in development. Held-out SHA-256 is `0d84f9d2e2131db0f2b0b250e50b9a8eb3d3785299d1213fc0e93110fe5769ad`.

Correctness requires the expected status, exact locator set and any specified trace or answer assertion. Supported coverage and false abstention use expected answered cases. Refusal uses expected abstentions. Citation correctness uses supplied locators, and retrieval recall averages expected-locator coverage over evidence-bearing cases before the answer decision. Timing is the median emitted API time on these local requests.

| Measure | Development G1 | Development G2 | Held-out G1 | Held-out G2 |
| --- | --- | --- | --- | --- |
| Correct responses | 5/14 | 14/14 | 2/9 | 9/9 |
| Supported coverage | 1/8 | 8/8 | 1/7 | 7/7 |
| False abstention | 7/8 | 0/8 | 6/7 | 0/7 |
| Unsupported refusal | 4/5 | 5/5 | 1/1 | 1/1 |
| Correct expected rule traces delivered | 0/5 | 5/5 | 0/5 | 5/5 |
| Citation locators correct | 1/3 | 10/10 | 1/1 | 10/10 |
| Expected evidence recall | 55.6% across 9 | 100% across 9 | 62.5% across 8 | 100% across 8 |
| Median API time | 18.5 ms | 31.5 ms | 16 ms | 33 ms |

The verifier test accepted the valid claim and rejected seven independently specified mutations across wrong attributes, products, release, availability, channel, trace and excerpt. A checkpoint audit found nine held-out request records across seven distinct normalized question strings, with no exact question reused from G1 or G2 development. The two profiles share the same synthetic sources and related policy families. This is a request-level split with no independent assessor or source-level hold-out. Results cover the supported grammar and do not establish accuracy on real banking content.

## Final checks, limitations and readiness

| Check | Final result |
| --- | --- |
| G0/G1 backend regressions under the G2 working code | 24 passed, 0 failed, 0 skipped |
| G2 backend suite against isolated PostgreSQL | 9 passed, 0 failed, 0 skipped |
| Checkpoint browser suite | 4 passed, 0 failed, 0 skipped |
| G2 Edge browser on the Compose stack | 1 passed, 0 failed, 0 skipped |
| Ruff lint, formatting and frontend production build | Passed |

An initial integration run found overbroad clarification and uneven multi-product evidence allocation. The final code carries only outcome-relevant missing fields and applies a per-product graph budget. A finite evidence grammar and constrained English routing intentionally limit coverage. General semantic entailment, alternative fee structures, broad product coverage, live extraction and real bank accuracy remain open. Release approval is local, with a synthetic catalogue and no admin dashboard or automated lifecycle orchestration.

G2 is ready for local review. G3 work remains pending. Approved URL scope, model access, policy precedence and real rule sign-off are external blockers for live acceptance. No G2 commit, merge to `main`, or push was made. The working tree is on `feature/g2-compile-verify` at the G1 checkpoint, with G2 code, fixtures, tests and documentation left for review.

Before the G2 checkpoint, the database connection boundary was hardened to discard the driver's secret-bearing error and traceback before raising a sanitized error that preserves the failure category. A regression test injects a secret-bearing driver failure and verifies the resulting traceback and engine identity. Git history, candidate files and the available Docker logs were checked without printing configuration values.
