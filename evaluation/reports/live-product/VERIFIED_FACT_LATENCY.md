# Verified structured answer latency

**The synthetic structured-answer gate passed.** The Hindi question “Willow Savings का मासिक न्यूनतम बैलेंस कितना है?” ran in the live-mode application against the active synthetic release. Edge rendered **“मासिक न्यूनतम बैलेंस INR 1500 है।”** with citation **25** in **424 ms** from the automated Enter action through visible claims and two animation frames. The handler reported **190 ms** and the request-completion log reported **203 ms**. Correlation ID `91ffe2ff34724028abf1d28999488d5b`. Citation 25 matched the active Willow Savings product, exact source excerpt and locator, and source hash `1b31a6893ba6ce824cfbe52374bf6cc17aa8b63c6d30a6927c9fc700479a486f`. The source is synthetic.

One browser POST was sent. The live-mode harness blocked all outbound provider dispatch and recorded zero SDK requests, so the attempt count, retries, and additional spend were all **zero**. Before and after, the isolated model ledger had identical settled spend and zero outstanding reservations. The scoped live browser server stopped after the run.

## Request profile

| Stage | Observed on the browser request |
| --- | ---: |
| Request admission queue | 0 ms recorded. The isolated request acquired admission immediately. |
| Initial stage including DB checkout, fence, active release, session, product resolution, planning and verified fact lookup | 150.96 ms |
| Local interpretation | 14.05 ms within the initial stage |
| Typed fact lookup and material-claim verification | 28.82 ms within the initial stage |
| SQL cursor operations | 15 statements, 92.64 ms total, overlapping the other backend intervals |
| OpenAI query interpretation and query embedding | Skipped for the covered structured question |
| Keyword retrieval, pgvector query ranking and model evidence selection | Skipped. The live readiness index existence check did run and took 19.75 ms of the SQL total. |
| Final citation verification | 8.63 ms after the initial stage |
| Model explanation | Skipped for the verified structured answer |
| ASGI response start and final body | 193.80 ms and 194.17 ms from the instrumented request boundary |
| Browser resource timing | 197 ms from HTTP request to response headers, 0.7 ms to read the body |
| Browser automation and rendering | 239 ms to headers, 340 ms to parsed response, 424 ms to visible claim and two animation frames, all from the start of the Enter action |

Cursor operations included locks (9.92 ms), release/freshness/evidence checks (38.81 ms), live index existence (19.75 ms), typed facts/approval checks (12.14 ms), session persistence (3.52 ms), feedback-token insertion (4.34 ms), and other SQL (4.16 ms). These timings include client-side cursor round trips. They do not measure PostgreSQL execution in isolation. Backend intervals overlap where marked. The single-request measurement does not establish a percentile or performance under contention.

The earlier live Maple request took **14.226 s** through visible rendering. Its three provider intervals were **3.797 s** for interpretation, **2.141 s** for embedding and **4.797 s** before the selector read timeout. Deterministic verification recovered the correct answer. The old and new live browser runs used different products, and their browser timers have different endpoints. A separate same-query control exercised the Willow Hindi question eight times per route against the same PostgreSQL release with the SDK attached to a local response fixture. For the seven subsequent requests after each first request, median server latency was **219 ms** on the hybrid fixture route and **50 ms** on the verified fact route. The respective first requests took **2,149 ms** and **111 ms**. The hybrid control traversed planning, embedding, evidence selection and generation on every turn. It verifies routing and local overhead and has no live provider timing significance.

## Routing and publication scope

- The structured fast path matches the whole original question in English, Hindi or Hinglish against the active exact product name and a supported unqualified monthly-minimum or annual-interest request. It looks up the product and attribute in PostgreSQL. A single valid, approved, unconditional fact must pass existing material-claim and final citation verification behind the serving fence. Conflicting, revoked, stale or unverifiable typed facts cannot fall through to a textual answer. A missing typed fact is eligible for the existing retrieval path. Compound requests and conditions stay on the general path.
- The structured answer keeps one checked database connection and fence through fact verification and response preparation. It skips repeated release acquisition around provider waits because it has no provider stages. Keyword/vector retrieval and model-based evidence selection remain available for unstructured questions. Typed comparison, discovery, fee and eligibility results do not need an additional model explanation after deterministic verification. The dependent unstructured stages were kept in order: the validated query drives retrieval, retrieved candidates constrain evidence selection, and verified evidence constrains rendering. Parallel speculative embedding would add spend and may target the wrong query. No database-read cache or safety-check bypass was introduced.
- New synthetic product tests exercise English, Hindi and Hinglish without lexical search, plus withdrawal of a previously approved fact. Tests cover the unstructured provider path with timeout and unsafe generated content. The remaining live limitation is the externally timed-out evidence selector on the complex path. The latest browser check deliberately used the optimised path and exercised no provider. Public configuration defaults to fixtures with paid provider calls, voice calls and live crawling disabled. Approved AU Bank data, a live complex-path acceptance result, and a measured P95 remain separate deliverables. See the [previous live recheck](DEC18_LIVE_TEXT_CLOSURE.md), [authorised intake plan](REAL_DATA_CANARY.md) and [AWS console rehearsal](../../../deployment/aws/CONSOLE_REHEARSAL.md).

**Regression** All 88 backend tests passed across fresh isolated PostgreSQL cohorts, including recovery with a historical backup. All six G4 Edge Playwright tests passed on a separate fixture preview. TypeScript and the production build passed. The public-repository review covered the incoming history, candidate tree, credential patterns, private file paths and evidence exports. Raw profile files, local environment files, synthetic speech test audio and organiser material stayed outside the publication tree.
