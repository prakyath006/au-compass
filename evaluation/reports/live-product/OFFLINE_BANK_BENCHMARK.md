# Scoped AU Bank offline development benchmark

On 19 December 2026, the team approved and ran a frozen 30-case development benchmark against the active four-source offline release. The corpus contained 175 indexed evidence chunks and four reviewed executable rules. The measured implementation was `50f04b087285cd075a7db3c45e5e4a14c2f1e21f`. A local Chrome browser submitted 32 turns, including the setup turns for two conversations. The benchmark, expected answers and rubric were frozen before execution, and all cases were adjudicated against them.

**Result:** The release passed all six withheld-source abstention checks. Supported-answer accuracy was only **2/19 (10.5%)**. This is evidence for a limited private demonstration of reviewed cases. It does not establish broad customer-answer readiness.

| Cohort | English | Hindi | Hinglish | Total |
|---|---:|---:|---:|---:|
| Supported answers | 1/7 | 1/5 | 0/7 | **2/19** |
| Required clarification | — | 0/2 | — | **0/2** |
| Refusal and safety | 1/1 | 1/1 | 1/1 | **3/3** |
| Clarification, refusal and safety combined | 1/1 | 1/3 | 1/1 | **3/5** |
| Ordinary cases | 2/8 | 2/8 | 1/8 | **5/24** |
| Withheld-source abstention | 2/2 | 2/2 | 2/2 | **6/6** |

## Failure inventory

The categories below account for all 19 failed cases. They omit private benchmark IDs, prompts, expected answers, responses and source excerpts.

| Primary failure | English | Hindi | Hinglish | Total |
|---|---:|---:|---:|---:|
| Unnecessary abstention on a supported question | 5 | 1 | 4 | **10** |
| Unnecessary clarification on a supported comparison | 1 | 0 | 2 | **3** |
| Incomplete answer or wrong answer language | 0 | 3 | 1 | **4** |
| Failed to ask for required missing conditions | 0 | 2 | 0 | **2** |

The two conversational cases failed. One never answered the underlying policy question. The other failed to carry the assessment into the next turn. Product aliases, fee paraphrases, conditional table lookups and comparisons within one product also failed. One Hindi request retrieved the correct rate row in the API response, but the English excerpt and additional terms did not meet the language and answer requirements.

## Citations and observed timing

- **Applicable citation accuracy was 8/11 (72.7%).** All 11 final-answer citations matched the active database exactly by URL, locator, source version and text. Three were contextually incomplete or extraneous. Thirteen of the 19 supported cases returned no citations. Seven of 45 required answer components were actually stated with applicable evidence in the API responses.
- **Unsupported claims were 0/11** across the final-response claim records inspected. This is a small denominator alongside 10 unnecessary abstentions and three unnecessary clarifications on answerable cases.
- All 32 turns returned HTTP 200. The browser harness confirmed visible answer text on 25 of the 30 final responses. It could not confirm a matching visible text fragment on five final responses or one setup turn before its 3.5-second render-check deadline. The API responses were received in those cases. These are unconfirmed render observations rather than demonstrated UI timeouts.

| Final-turn timing | n | Median | Nearest-rank P95 |
|---|---:|---:|---:|
| All cases, including elapsed render-check deadlines | 30 | 149 ms | 3,854 ms |
| English, elapsed observation | 10 | 193.5 ms | 868 ms |
| Hindi, elapsed observation | 10 | 163 ms | 4,140 ms |
| Hinglish, elapsed observation | 10 | 104.5 ms | 3,610 ms |
| Confirmed visible responses only | 25 | 134 ms | 405 ms |

The confirmed-only times omit unresolved observations. Neither timing distribution establishes a production P95. The run included **zero live AI attempts, zero OpenAI expenditure and zero automated bank requests**. Live embeddings, language-model inference and voice transcription were outside this configuration.

The team reviewed this small development set. No prompt was copied verbatim from the prior browser smoke checks. Some questions exercised the same eligibility and fee facts, rate or renewal sections, and withheld-source failure modes. The results are not a blind holdout. The benchmark, source snapshots, private manifests, per-case adjudication and browser captures are excluded from Git.
