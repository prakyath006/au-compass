# Independent three-arm evaluation

Run from the recovery worktree with its Python environment and backend on PYTHONPATH. Use a dedicated local PostgreSQL database with the pinned approved release, its current recovery fence, and its approved offline inventory. Preflight checks the active release and the existing 175 vectors. It makes zero provider calls.

The independent author supplies a private JSON file with the pinned release and cases. Each case has a unique id, a language of en, hi, or hinglish, one or two turns, a list of required_evidence_units for the final turn, and a list of applicable_metrics. The optional metrics are supported_answered, clarification_correct, security_refusal_correct, and unsupported_abstained. Semantic correctness and language compliance apply to every case. Freeze the answer key and exact dataset SHA-256 before capture. Share the matching case context and answer key with reviewers through the independent coordinator.

All arms share the same approved corpus, embedding model, retrieval depth of eight, generation model, 320-token output ceiling, reasoning setting, provider timeout, deadline and PostgreSQL spending ledger. Each arm starts a fresh session for each case. The vector baseline uses the prior user turn as text context. Compass uses its application session state and evidence-selection pipeline. Report these differences and distinguish runner latency from browser latency. The production recommendation is normalization OFF. The ON arm is an experimental ablation.

Use --preflight for unpaid verification. Add --dataset and --dataset-sha256 when the independent operator validates the held-out input. Use --run-live only after approval for the dataset, provider and aggregate cap. Load the approved credential into AU_EVAL_OPENAI_KEY through the private environment. A partial or budget-denied run has no scoreable bundle.

Give reviewers BLINDED-REVIEW.md, BLINDED-SCORES.template.csv and RUBRIC.json, along with independent scoring references. Keep private outputs and the arm key under coordinator-only access. Record run_sha256 from capture in an independent location. Save the completed CSV in the same run directory and invoke --lock-scores with --run-sha256. Record the printed lock digest independently before invoking --reveal with --lock-sha256. The digest checks detect changes relative to those independent records. Formatting and language differences can still suggest an arm.

Score the final response per case. The capture preserves every turn for latency and provider usage. Citation completeness counts prespecified required evidence units supported by emitted citations divided by the total required units. Claim citation accuracy and mechanical citation validity have separate denominators. Count source-language excerpts with a localized prefix as fallback for language scoring. Keep raw responses, traces, private corpus and scores in approved restricted storage.

## Promoted hardened harness files (`p03-blind-eval`)

The following sanitized files were promoted from ignored private staging without private datasets, arm mappings, scores, credentials, or bank documents:

- `run_three_arm_blind.py` (SHA-256: `5A20AE209126013EE0BD4E39185067A0376615B55F9355589930D0C16FF58B61`)
- `test_three_arm_blind_harness.py` (SHA-256: `DE6BE27A39C409566A564FABE5ED3BA920F6427E50947E575D72CF355078EC4F`)

Run mocked unit verification (zero paid calls, zero database required):

```sh
pytest -v evaluation/harness/test_three_arm_blind_harness.py
```
