# G4B Phase 1 live OpenAI canary

The live synthetic workflow completed from compilation through a verified cited answer. All **10 authorized attempts** returned HTTP 200 with zero retries and an estimated total of **$0.00132636**. Spending reconciliation in Package B/C remains incomplete.

The focused checkpoint corrected attribution and verified that all ten saved usage records reconcile in an **offline SDK replay**. The final retrieval verification made **one separately approved embedding request** for the same natural-language query. Python and PostgreSQL agreed on the complete vector-only ranking, with the expected evidence first. The new request cost an estimated **$0.00000020**, bringing the combined estimate to **$0.00132656**.

The test uses fictional Blue Orchard terms under `g4b-synthetic.example.invalid`, loaded with in-process fixture transport. The published baseline was `5130173184df13bd7e333cc930b3a84cd9629e7b` on `feature/g4b-openai-integration`. All API calls went directly to `https://api.openai.com/v1` using OpenAI Python SDK 2.54.0.

## Live attempts

Latency is measured at the HTTP transport, through reading the response body. Token counts and speech duration in the table came from OpenAI. Monetary values use published Standard rates. [Luna pricing](https://developers.openai.com/api/docs/models/gpt-6-luna) · [Embedding pricing](https://developers.openai.com/api/docs/models/text-embedding-3-small) · [Transcription pricing](https://developers.openai.com/api/docs/models/gpt-transcribe)

| Attempt | Operation | Requested model | Input tokens | Output tokens | Other provider usage | HTTP | Latency (ms) | Estimated USD |
| ---: | --- | --- | ---: | ---: | --- | ---: | ---: | ---: |
| 1 | Structured fee extraction | `gpt-6-luna` | 1,214 | 271 | | 200 | 6,656 | 0.00025690 |
| 2 | Index three chunks | `text-embedding-3-small` | | | 98 embedding tokens | 200 | 3,031 | 0.00000196 |
| 3 | Interpret English | `gpt-6-luna` | 66 | 67 | | 200 | 1,063 | 0.00004010 |
| 4 | Interpret Hindi | `gpt-6-luna` | 72 | 63 | | 200 | 4,500 | 0.00003870 |
| 5 | Interpret Hinglish | `gpt-6-luna` | 72 | 47 | | 200 | 1,062 | 0.00003070 |
| 6 | Select evidence for an unsupported question | `gpt-6-luna` | 139 | 26 | | 200 | 937 | 0.00002690 |
| 7 | English voice | `gpt-transcribe` | | | 6 seconds | 200 | 2,954 | 0.00045000 |
| 8 | Hinglish voice | `gpt-transcribe` | | | 6 seconds | 200 | 2,656 | 0.00045000 |
| 9 | Embed the live query | `text-embedding-3-small` | | | 10 embedding tokens | 200 | 750 | 0.00000020 |
| 10 | Select documentation evidence | `gpt-6-luna` | 139 | 34 | | 200 | 1,234 | 0.00003090 |

The ten attempts used **1,702 input tokens, 508 output tokens, 108 embedding tokens, and 12 provider-reported audio seconds**. This is a rate-based cost estimate. The project invoice was outside the canary. The text and embedding responses returned their requested model IDs. Transcription responses reported duration and omitted the model ID. The speech IDs in the table came from the validated outgoing requests. The English and Hinglish WAV files measured 5.654 and 5.869 seconds on disk.

The transport enforced model-specific request counts, the official host, zero retries and redirects, and a 20-second wall-clock deadline per request atop the SDK's 10-second timeout. The Responses cap was 1,024 output tokens. For the 2,048 input-token preflight the installed tokenizer had no direct Luna mapping, so the runner used the larger of the two local counts with 256 tokens of headroom and checked provider-reported counts after each response. Every observed input count was below 2,048. The embedding requests used the model's local tokenizer and a 1,024 input-token cap. Audio was limited to 15 seconds per clip. The two segments used 29.7 seconds of the 240-second active-run deadline, excluding the human review interval. The estimate fits the approved $0.02 ceiling.

## Capability and safety results

- **Structured outputs and compilation.** Luna completed both strict Responses schema requests. It selected the documentation evidence for the supported question, and the application returned an empty selection for a wire-transfer question backed only by paper-statement evidence. Structured rule extraction used the existing prompted JSON and Pydantic validation. It yielded a valid pending fee rule for the rural branch channel, charging 2% of the shortfall below INR 7,500 up to INR 80 and exempting salary customers. The deterministic table also compiled a pending eligibility rule. Activation returned `Required approvals are missing` before the workspace user reviewed both exact items. The existing review and recovery activation paths recorded the approval and moved the matching checkpoint to `ready`.
- **Multilingual interpretation.** All three variants preserved Blue Orchard, INR 80, the salary customer category, and the fee waiver. The English response preserved the question verbatim. The Hindi and Hinglish responses rendered the same question in English.
- **Embeddings and cited serving.** The indexer wrote three checked 1,536-dimensional vectors to pgvector 0.8.7. The live query used the same `openai:text-embedding-3-small` identifier. The existing retrieval, selection, and citation paths answered “Blue Orchard supports paper statements on request from the servicing branch” in **3,993 ms**, citing evidence 3 from the activated release. An offline recheck verified the exact citation and rejected a tampered excerpt. A vector-only self-match using the stored paper-statement vector ranked it first among three chunks and excluded a mismatched model ID. The raw transport captured the query vector before SDK base64 decoding. The post-response rank audit then failed dimensional validation, and the live query vector was unavailable after process exit. The observed live ranking evidence is the successful hybrid retrieval result. The runner now captures the SDK-validated vector for an independent ranking check on future approved runs.
- **Transcription.** Both requests went through `/api/v1/voice` and returned 200. English matched the synthetic prompt. Hinglish preserved the meaning with “Kia” for “Kya” and omitted terminal question punctuation. Both clips used the local English Windows speech voice, which limits what this sample establishes about natural Hinglish speech.
- **Offline safety.** The canary rejected a proposed numeric operand absent from its evidence and a missing credential. The matching independent recovery checkpoint blocked approved queries while recovering. After review and activation, the same synthetic release deterministically accepted an eligible age-21 case and rejected the age-20 counterpart. The monthly fee was INR 10.00 on a shortfall of INR 500, capped at INR 80.00 on a full shortfall, and waived for a salary customer. An unsupported transfer claim and an unspecified fee request abstained without citations. Twelve targeted existing tests passed across the offline runs, covering deterministic eligibility and fees, approval/revocation, freshness, quarantine, spoofed citations, recovery, and provider timeout or failure. The initial combined run had two failures caused by shared fixture database state. Each passed when rerun in its own fresh database.

## Historical Package B/C reconciliation

Package B/C recorded seven of the ten calls, including both ingestion requests and both requests in the final customer interaction. The input, output, and embedding counts matched for the recorded text operations. It recorded the two successful speech calls with usage marked unavailable. Package B/C reported an estimated $0.000317 for its priced groups, two calls with unavailable usage, zero dropped buffered usage events, and incomplete spending. Its totals round monetary values to six decimal places. The application ledger omitted $0.00010950 in interpretation estimates and $0.00090000 in speech estimates before rounding. The provider counts for each attempt are the basis for the total above.

- The canary gave the three interpretation calls unsupported workload labels. The database constraint rejected the rows and the synchronous writer suppressed the error.
- The speech adapter discarded the six seconds in each provider response.
- The customer-interaction row used the generation model ID for both the evidence-selection request and the embedding request.

## Corrected telemetry and offline verification

Migration `0009_provider_usage` separates workload operation from provider call type and preserves historical rows as `legacy`. Provider telemetry now records generation, interpretation, evidence selection, embedding, and transcription against their own configured model IDs. Transcription preserves provider-reported duration and uses `COMPASS_COST_SPEECH_PER_MINUTE_USD` for duration pricing. Speech responses that supply token usage are recorded with their counts and remain explicitly unpriced when only a duration rate is configured. Missing usage returns an unknown estimate for that call. The summary can still display the total for priced calls and expose incompleteness.

| Workload | Call type | Model | Calls | Provider usage replayed | Estimated USD |
| --- | --- | --- | ---: | --- | ---: |
| Initial ingestion | Generation | `gpt-6-luna` | 1 | 1,214 input / 271 output tokens | 0.00025690 |
| Initial ingestion | Embedding | `text-embedding-3-small` | 1 | 98 embedding tokens | 0.00000196 |
| Canary | Interpretation | `gpt-6-luna` | 3 | 210 input / 177 output tokens | 0.00010950 |
| Canary | Evidence selection | `gpt-6-luna` | 1 | 139 input / 26 output tokens | 0.00002690 |
| Voice transcription | Transcription | `gpt-transcribe` | 2 | 12 audio seconds | 0.00090000 |
| Customer interaction | Embedding | `text-embedding-3-small` | 1 | 10 embedding tokens | 0.00000020 |
| Customer interaction | Evidence selection | `gpt-6-luna` | 1 | 139 input / 34 output tokens | 0.00003090 |

The replay wrote **10 calls and $0.00132636** in estimated cost with spending completeness true. It used original counts from the sanitized ledger as fixture data. Replay latencies are local test timings. The live latency table still reflects the original provider responses. The original database history retained its seven recorded calls. Normal API, voice, ingestion, canary, and evaluation paths now use the same call-level measurement. Reports count logical SDK calls. The original canary and replay both disabled SDK retries.

An offline regression separately injected an HTTP 503, a successful response with missing usage, and a speech response with token counts but no duration price. The summary retained known spend and marked usage incomplete. Draining a provider object's usage twice and replaying the same buffered event IDs left counts unchanged. Credential and input markers were absent from stored rows and captured logs. Unsupported workload labels now produce either a rejected-write warning for synchronous callers or a dropped-usage count for buffered callers.

The checkpoint passed 28 focused offline tests covering provider and Package B/C accounting, retention, model-isolated retrieval, financial review and deterministic execution, verified citations, freshness, quarantine, and the Recovery Safety Fence.

## Independent vector-only ranking

The three retained `openai:text-embedding-3-small` index vectors were replayed as base64 fixture responses through the installed OpenAI SDK. The SDK returned 1,536 numeric values per vector, preserving the stored representation within float precision. For each captured vector used as an exact-source probe, the Python cosine calculation matched PostgreSQL's `<=>` distances within `2e-6` and predicted the same full ordering. The query used the same index model ID and dimension, and a mismatched model ID returned no results.

| Exact-source query probe | Vector-only evidence order |
| --- | --- |
| Evidence 1, monthly fee | 1, 2, 3 |
| Evidence 2, eligibility | 2, 1, 3 |
| Evidence 3, paper statements | 3, 1, 2 |

These rankings use captured index vectors as exact-source probes. The original natural-language query's hybrid answer and source are recorded above. Its historical query vector remains unavailable.

### New verification of the original natural-language query

The final run embedded “Tell me about paper statements for Blue Orchard.” after applying the application's original normalization. It reused the same active synthetic release and three indexed vectors. The SDK decoded the **new** query vector into 1,536 numeric values, which were retained in the ignored workspace. This measurement uses a fresh response from the approved model. The original canary vector was lost.

| Evidence | Python cosine distance | PostgreSQL `<=>` cosine distance | Rank in both |
| --- | ---: | ---: | ---: |
| 3, paper statements | 0.283495916 | 0.283495900 | 1 |
| 2, eligibility | 0.645734889 | 0.645734799 | 2 |
| 1, monthly fee | 0.659689941 | 0.659689938 | 3 |

The maximum difference between the independently calculated distances was **9.02 × 10⁻⁸**. The application's vector-only helper returned the same order, and the existing citation verifier matched evidence 3 to the active release. This covers one natural-language question and three synthetic chunks.

OpenAI returned HTTP 200 in **2,156 ms** and reported **10 embedding input tokens**. The one-attempt guard allowed only the official endpoint, with zero retries or fallbacks, a 10-second SDK timeout, and a 20-second wall-clock request deadline. The 128-token preflight ceiling was **$0.00000256** at the published Standard rate, within the separately approved **$0.00001** limit. Package B/C recorded exactly one successful `canary` / `embedding` request under `text-embedding-3-small`, 10 tokens, a **$0.00000020** estimate, and zero failures, retries, or unpriced calls. The event and cumulative totals matched. [Embedding pricing](https://developers.openai.com/api/docs/models/text-embedding-3-small)

## Recommended configuration and reproduction

Retain `gpt-6-luna` for compilation, rule proposals, interpretation and evidence selection, `text-embedding-3-small` at 1,536 dimensions for embeddings, and `gpt-transcribe` for voice for further reviewed synthetic acceptance. This sample has one fee rule, three paraphrases, one document, and two short voice clips. It cannot establish broad accuracy or production readiness.

The isolated Compose project `au-compass-g4b-openai` uses PostgreSQL at `127.0.0.1:55432`, Alembic head `0009_provider_usage`, and the independent SQLite recovery checkpoint. The working replay script and captured data are in Git-ignored `evaluation/private/`. These PowerShell commands inspect configuration and run offline checks. Run them from the canary worktree.

```powershell
git status --short --branch
git check-ignore -v -- .env.g4b-openai
docker compose --env-file .env.g4b-openai -p au-compass-g4b-openai -f compose.yaml -f evaluation/private/g4b-openai.compose.yaml --profile app config --quiet
Push-Location backend
try {
    & '../../../backend/.venv/Scripts/python.exe' -c "import runpy; runpy.run_path('../evaluation/private/openai_canary.py', run_name='__main__')" usage
    & '../../../backend/.venv/Scripts/python.exe' -c "import runpy; runpy.run_path('../evaluation/private/openai_canary.py', run_name='__main__')" postcheck
    & '../../../backend/.venv/Scripts/python.exe' -c "import runpy; runpy.run_path('../evaluation/private/checkpoint_replay.py', run_name='__main__')"
    & '../../../backend/.venv/Scripts/python.exe' -c "import runpy; runpy.run_path('../evaluation/private/final_query_verification.py', run_name='__main__')" verify
} finally { Pop-Location }
```

The credential and captured vector remain ignored, and provider calls and speech remain disabled in the saved configuration. The published change set covers the focused telemetry corrections, their tests, and this report. An authorized AU Bank crawl scope, content handling approval, and an authorized AWS sandbox remain separate dependencies.
