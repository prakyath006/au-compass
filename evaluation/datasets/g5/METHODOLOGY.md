# Comparative measurement protocol

The G5 runner pins a common snapshot, uses the same question and bounded context, and uses one approved embedding and generation model. Vector uses vector ranking only. Hybrid uses the same vectors plus lexical ranking and rank fusion. Both baseline paths use the same model evidence selection and exact persisted-excerpt verification as the Compass textual path. Compass additionally uses typed reviewed rules, bounded graph retrieval and claim verification for selected requests. Common guardrails filter sensitive input and disputed, stale or unsafe evidence. Model selection is grounded in persisted evidence. The released system does not admit free-form generated financial claims.

Translation and the query embedding are shared experimentally to reduce spend. Per-approach logical latency and usage include the shared work that an isolated approach would require, while actual model billing must count it only once. The runner reports transport/model timeouts separately from other provider failures and does not silently substitute embeddings or fixture answers. Protected intent refusals occur before provider use. A baseline that could not run is outside outcome denominators. Rule-only paths are not assigned an invented textual rank.

| Metric | Denominator and interpretation |
| --- | --- |
| Human answer correctness | Correct independently adjudicated responses divided by all adjudicated responses, including judged refusals and clarifications. Inspect adjudication coverage against all completed cases. |
| Material claim correctness | Human-rated correct material claims divided by assessed material claims. |
| Unsupported material claim rate | Human-rated unsupported material claims divided by assessed material claims. |
| Citation correctness | Applicable citations that support the judged claim divided by assessed citations. Matching a URL, locator and version is a separate automated retrieval check and does not prove support. |
| Supported-query coverage | Answered outcomes divided by completed questions expected to be answered. A response can contribute to coverage and still be incorrect. |
| False / correct abstention | Abstentions divided by completed answerable cases / abstentions divided by completed cases expected to abstain. |
| Clarification / escalation | Independently correct decisions divided by decisions adjudicated for each category. An official destination must match the reviewed source. |
| Deterministic rule accuracy | Matched expected outcome for the expected product divided by completed cases with an expected rule outcome. No executed rule is a miss for such cases. |
| Recall@K and MRR | Of cases with labelled versioned evidence and an observed ranking, average the fraction of expected evidence in the top K and the reciprocal first relevant rank. A miss contributes zero. |
| Response latency | Nearest-rank P50 and P95 over timed case/approach executions, with error/timeouts recorded separately. Load results also report client-side latency for the full admitted and rejected burst. |
| Provider usage and estimated cost | Report model request counts and token classes per approach. A cost estimate requires supplied rates for the configured models. Preserve observed bills separately. |
| Policy propagation and obsolete-answer prevention | Pin pre-change and post-change samples, record the interval from confirmation/activation to visible publication, and count older or mixed-version results after revocation. Require old and unaffected controls to establish attribution. |

## Controlled ablations

`app.g5_ablations` runs on the same fixture snapshot. The no-compilation variant uses only the raw evidence path. The no-graph variant reads the same scoped, approved typed records directly with the same evidence cap. The no-execution variant counts available graph excerpts without calculating an outcome. The claim-verification comparison records candidate IDs before and after verification. Keep intermediate unverified data inside the harness. For CI/CD, execute the G3 scenarios on a fresh isolated release and compare stale pre-change policy, the quarantined interval, and the newly reviewed release. The historical static response is a counterfactual from the pre-change release, never a production option. Compare unaffected policy and confirm safe rollback rejection. This measures a dynamic property independent of static answer accuracy.

No reviewer who writes a case may certify its expected outcome as independent. Freeze the private case file and release together. During G5B, use blinded human judgements to measure coverage, correctness, clarity, escalation and false refusal, and report every blocked run and unreviewed denominator.
