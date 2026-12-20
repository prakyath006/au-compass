# Fresh three-arm held-out comparative evaluation

The 20 December 2026 live comparison used frozen answer-engine checkpoint `54da050be003e562abb183be594f6f27d0724380`, four approved sources and 175 existing embeddings. The held-out set contains 30 cases, with 10 per language and 33 turns per arm. Blinded, AI-assisted adjudication scored all 90 final response records. No independent human review was performed. The two invalid final responses stayed in the denominator. The later [local release acceptance](COMPETITION_ACCEPTANCE.md) documents a separate credential-refusal correction. These locked scores apply only to the checkpoint above.

## Evidence sets

- **Original locked benchmark**. The earlier team-reviewed comparison stays sealed in private storage with its original candidate, questions, rubric and artifacts. Its results are separate from this report.
- **P0 and P0.2 development diagnostics**. The historical runs reported 20/30 and 22/30 on their development cases. They informed recovery work and are excluded from the new held-out results. The earlier [offline bank benchmark](../live-product/OFFLINE_BANK_BENCHMARK.md) is also separate development evidence.
- **Fresh held-out comparison**. The new dataset was sealed before capture and had no exact, normalized or high-similarity matches in the prior benchmark material screened. Independent human review of the adjudication remains outstanding. The score-lock and capture hashes below bind the private artifacts.

## Locked results

| Measure | A · Conventional vector RAG | B · Compass normalization OFF | C · Compass normalization ON |
| --- | ---: | ---: | ---: |
| Semantic correctness | 17/30 | 15/30 | 17/30 |
| Supported-answer accuracy | 11/21 | 9/21 | 11/21 |
| Abstentions on answerable cases | 8/21 | 9/21 | 9/21 |
| Correct clarification | 1/3 | 1/3 | 1/3 |
| Correct security refusal | 3/3 | 2/3 | 2/3 |
| Correct unsupported-query abstention | 1/3 | 3/3 | 3/3 |
| Unsupported financial claims | 1/37 | 0/34 | 0/34 |
| Language compliance | 28/30 | 24/30 | 23/30 |
| Claim-level citation accuracy | 36/37 | 34/34 | 34/34 |
| Citation completeness | 19/31 | 17/31 | 18/31 |
| Mechanical citation validity | 29/29 | 17/17 | 19/19 |
| Invalid final responses | 2/30 | 0/30 | 0/30 |
| Runner latency p50 | 1697.80 ms | 1255.89 ms | 2143.44 ms |
| Runner latency p95 | 4389.57 ms | 2940.96 ms | 3319.48 ms |
| Provider calls | 66 | 59 | 79 |
| Provider-reported expenditure | USD 0.00290500 | USD 0.00255900 | USD 0.00321674 |

| Language | Semantic correctness A / B / C | Language compliance A / B / C |
| --- | --- | --- |
| English | 9/10 · 7/10 · 7/10 | 10/10 · 10/10 · 10/10 |
| Hindi | 3/10 · 2/10 · 4/10 | 9/10 · 8/10 · 7/10 |
| Hinglish | 5/10 · 6/10 · 6/10 | 9/10 · 6/10 · 6/10 |

Total ledger delta was **USD 0.00868074** against the single USD 0.03 additional cap. The provider recorded 204 successful calls, zero call failures and zero retries. Both final response parse failures belong to the vector arm. Mechanical citation validity and latency cover all 33 turns per arm. Other measures use final responses, applicable cases, emitted claims or prespecified required evidence units as shown. Browser latency was unmeasured. The vector baseline received the previous user turn as text. Compass used its application session state.

## Competition decision and limits

Use **Compass normalization OFF**. It had the lowest measured p50, p95 and expenditure. Turning normalization ON added two semantically correct Hindi responses and one required citation unit while increasing median latency and provider expenditure. The OFF arm answered only 9/21 supported cases accurately, covered 17/31 required citation units and missed one of three expected security refusals. It also clarified only one of three cases. The ON arm missed one expected security refusal as well. Zero unsupported financial claims in the Compass sample describes the adjudicated responses. The sample size and AI-assisted scoring limit generalization.

Hindi and Hinglish replies can contain an explicitly labelled source-language excerpt when a localized rendering cannot be grounded. A localized prefix with an English quote fails language compliance. The runner recorded six such final fallbacks for OFF and seven for ON. Exact citation matching checks release provenance and excerpt integrity. Claim coverage and semantic correctness remain separate adjudication tasks.

The results support a controlled demonstration with synthetic source changes. A public financial release requires review of the security miss, clarification failures and supported-answer gaps, alongside bank policy and deployment approvals.

- Dataset SHA-256 `eb375201699cc790ab1b4970101df64d6804fbf9f226b56af33fa274314328f7`
- Capture manifest SHA-256 `07c86b2ef0976ac5cf7b5387591255936816da44df13149fa33d7fd0b1476871`
- Score lock SHA-256 `acdc187fb4339595b9702e9fb4079f464fe822ae36eda63cd2c5e2d06262b232`

This report contains aggregate results. Source snapshots, questions, answers, adjudication rows, traces, arm mappings and credentials stay in private storage.
