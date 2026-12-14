# AU Compass G1 execution report

**Verdict · Local acceptance passed. Approved-content and live-model acceptance remain blocked.** The synthetic G1 baseline ran over actual PostgreSQL and HTTP, then through the existing React client. No authorised AU Bank dataset or live model was evaluated.

## Checkpoint and scope

G0 was independently rerun before checkpoint `d7ea364cd175adf9032c7679a597d016da0300ad`, `feat: establish verified G0 application foundation`. That checkpoint passed 16 backend and 3 browser tests. G1 work is local on `feature/g1-ingestion-retrieval`. The isolated Compose database uses its own project and volume on loopback port `55434`. G1 FastAPI ran on `8001` and Vite on `5174`. The native and G0 databases were preserved.

The official brief §3B and Idea Phase slides 5, 7 and 14 anchor the sitemap, evidence retrieval and evaluation work. The participant manual governs scope, permissions and spend. Compile's proposed typed rules and reviewer approval remain unchanged. Verify gains a retrieval and cited-excerpt baseline, with claim- and rule-level verification still planned. Evolve gains immutable version storage and release membership, with scheduled refresh, administrative controls, revocation and staged publication review still planned. The slide commitments and G0–G6 roadmap are unchanged.

## Ingestion and storage

The checked-in [local manifest](../../../fixtures/g1/manifest.json) only names `banking.example.invalid`. It allows explicitly scoped HTTPS documents or directory prefixes, names sitemap paths separately, excludes an internal fixture path, and honours fixture robots rules. Production defaults are four workers, two requests per second, two retries, three redirects, ten-second HTTP timeouts, four million bytes per response, at most 100 sitemaps and 10,000 document entries. The local file transport used ten requests per second. The guarded network transport requires an approved manifest and explicit activation, validates each redirect, rejects non-public DNS results, and pins HTTPS to the resolved IP while retaining the approved hostname for TLS. It was not used against the bank. The request count below excludes robots policy checks.

| Check | Observed execution |
| --- | --- |
| Database and migration | PostgreSQL 18.7, pgvector 0.8.7, Alembic `0002_g1` after applying G1 to a seeded `0001_g0` database |
| Synthetic inventory execution | Two sitemaps discovered, five documents indexed, two duplicates and two exclusions. Nine sitemap/document transport requests. |
| Indexed evidence | Four HTML documents, one text PDF, ten chunks. HTML table rows retain branch category, minimum and exception as separate named cells. |
| Active G1 release | `local-c6412a2f60199727cf62a9360c24b5690ed83d9dc12563a766f8998896c1577c` |
| Repeat ingestion | Run `91689948-0f42-4431-8e0e-c0b55e281de6` returned the same release, five sources and ten chunks. A separate attempt ledger was retained. |
| Changed and incomplete ingestion | The integration test changed a synthetic amount, verified the new version and unchanged old citation, and confirmed that a later incomplete crawl did not replace the active release. The original corpus was reactivated after the test. |
| Actual vector storage and ranking | Stored four deliberately artificial vectors. A three-dimensional search in the integration namespace ranked the identical vector ahead of the orthogonal one. Different dimensions, another model, an absent release and test-only vectors in a normal search were excluded. RRF ordering was tested independently. |

HTML extraction preserves headings, FAQ pairs, list text, footnotes and HTTP(S) links. Evidence retains source URLs, locators, exact normalized excerpts, stable keys, hashes and retrieval times. The charge notice and PDF have explicit effective dates. The crawl timestamp is never substituted for an effective date. Merged or ambiguous tables, oversized sections, scanned PDFs, detected PDF tables, and unsupported media are incomplete. Automated extraction does not guarantee detection of all visually positioned PDF tables or date formats. The local dataset does not establish coverage or throughput for the authorised corpus.

## Retrieval evaluation

[Development cases](../../datasets/g1/development.json) cover Cedar product terms, table rows, general FAQs, a PDF, unsupported opening terms and multi-document retrieval. Cedar balance and charge paraphrases stayed together in development. The [held-out file](../../datasets/g1/held_out.json) was frozen before execution, with SHA-256 `8a06680b244e4a5bdd6c3815ac7697eda2ee02d842acdee2d5a63a4a36a3f072`. Locators were reviewed against the synthetic fixtures when authoring the cases. Independent teammate adjudication remains pending.

Recall@5 is mean per-question recall over cases with expected evidence. MRR@5 uses the rank of the first expected locator on those cases. Coverage is the share of evidence-bearing cases with all assigned locators retrieved. Retrieval timing is the median of one localhost run per case and excludes API response generation, network crawling and the browser. The abstention column covers cases explicitly expected to abstain, including a multi-document case where retrieval succeeds but the extractive answer cannot cover the complete question.

| Split | Cases / evidence-bearing | Recall@5 | MRR@5 | Complete evidence coverage | Median retrieval | Expected abstentions |
| --- | --- | --- | --- | --- | --- | --- |
| Synthetic development | 9 / 7 | 1.00 | 1.00 | 7/7 | 5.06 ms | 3/3 |
| Synthetic held-out | 7 / 3 | 1.00 | 1.00 | 3/3 | 4.67 ms | 4/4 |

The first development run cited a generic dispute page on a statement definition. Requiring the requested definition phrase corrected that development case before the held-out run. The held-out joint-application question `h03` retrieved the correct eligibility excerpt at rank 1 but abstained because the lexical answer gate did not treat the excerpt's wording as sufficient. This is an answer-coverage failure, with two of three expected held-out answers produced. The held-out result was retained without follow-up tuning. These measurements do not establish model accuracy, semantic quality, hybrid benefit or production latency.

## API, browser and providers

- `/readyz` reported the active `local-` release in fixture mode. The rural balance question returned `INR 1,800` and the salary-credit exception under the Rural row locator, evidence `12`, request `a3e6ca7d97a44bd5bf971f9006199283`. The dispute question returned evidence `20`, locator `PDF page 1`, request `c36cda2fdcb74377a9cce0791624b1d1`. Both opening-balance and opening-fee HTTP checks abstained without citations.
- Backend pytest passed 24 tests on actual PostgreSQL, including the 16 G0 regressions. Edge passed 1 G1 scenario against the new API and 3 G0 scenarios against the preserved instance. The frontend TypeScript and Vite build passed.
- OpenAI Responses and embeddings, Bedrock Converse and Titan V2-format embeddings are implemented behind explicit environment configuration and bounded SDK timeouts/retries. The cache keys include immutable chunk, model and dimension. Usage totals track logical calls and reported tokens. SDK internal retries are not separately counted.
- In configured live mode the service checks that the selected model has indexed the approved release. It submits only candidate approved excerpts to the answer adapter, validates returned IDs against those candidates and renders stored excerpts. Missing live credentials returned HTTP 503 without switching to fixtures. Invalid evidence IDs were rejected in a local test. No paid calls, live canary, real embeddings, or AWS provisioning occurred. [Bedrock Converse SDK](https://docs.aws.amazon.com/boto3/latest/reference/services/bedrock-runtime/client/converse.html) · [Titan V2 embedding parameters](https://docs.aws.amazon.com/bedrock/latest/userguide/model-parameters-titan-embed-text.html)

## Acceptance and handoff

| Status | G1 scope |
| --- | --- |
| VERIFIED_LOCAL | Sitemap and index parsing, URL and redirect enforcement, robots exclusions, HTML/table/PDF extraction, duplicate handling, unchanged and changed version behavior, exact citation provenance, PostgreSQL FTS, pgvector isolation and similarity, RRF, explicit provider failure, G0 regression, API and browser execution. |
| BLOCKED | Authorised URL inventory and exclusions, network crawl against approved AU Bank sources, live provider canaries, approved-data evaluation and comparative keyword/semantic/hybrid quality. |
| Subsequent gates | Scoped banking rule compilation, claim-level verification, scheduled full-corpus refresh, protected admin refresh, change review/revocation, graph retrieval and hosted operations. |

The implementation adds crawler, extraction, versioned ingestion, provider, search, evaluation and G1 API modules under `backend/app/`; Alembic `0002_g1`; backend and browser acceptance tests; five synthetic source documents with crawl manifests under `fixtures/g1/`; and the separate evaluation files under `evaluation/datasets/g1/`. It updates dependency locks, mode configuration, the existing request and G0 corpus selectors, the synthetic UI and the traceability documents. G1 changes remain in the local feature working tree, unstaged and unpushed.

The next G1 action is to obtain organiser-approved source scope, crawl policy and model access. With explicit permission, run `python -m app.model_adapters --canary` for one embedding and one evidence-selection request on inert text. Follow with a small approved-document ingestion run and separately reviewed real-data retrieval cases. No G2 work began.
