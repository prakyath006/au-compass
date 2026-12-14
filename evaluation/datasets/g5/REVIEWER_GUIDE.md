# Independent benchmark review

Use `evaluation/private/` for the final corpus, expectations and judgements. Keep these files outside both Git and any manifest or document directory passed to the crawler. The tracked `development.json` and `inspected-regressions.json` are rehearsal data. Questions already seen in G0–G5A remain development or regression material regardless of their original label.

## Write and verify a case

Start with the authorised product or policy evidence. Give the case a unique ID and a stable `group` for the policy family, including closely related prompts that can teach the same rule. Keep all paraphrases, translations and related cases in the same split. Use `variant_of` to link each translated or paraphrased variant to its base case. A reviewer who did not author the answer should read the source and record the expected posture, material claims, amounts with units, applicable conditions, exceptions, and versioned URL/locator pairs. Use a team-approved reviewer identifier. Record ambiguity, an acceptable clarification, correct abstention or exact official escalation as appropriate. Avoid real customer identifiers and never use a synthetic expectation as independent bank verification.

Example record for a reviewer to adapt. Replace every example field with verified values from a permitted source.

```json
{
  "id": "reviewed-example-001",
  "group": "product-policy-family",
  "question": "What inputs determine whether the published requirement applies?",
  "language": "en",
  "product": "product identifier from the approved manifest",
  "policy": "policy name or reviewer identifier",
  "category": "eligibility",
  "difficulty": "advanced",
  "split": "held-out",
  "review": {"status": "draft"},
  "expected": {
    "outcome": "clarification",
    "clarification": "Which missing input changes the outcome?",
    "conditions": ["State the published applicability condition here"],
    "exceptions": ["State the applicable published exception here"],
    "sources": []
  }
}
```

Copy `schema.json` into the private reviewer workspace and use it to validate shape in an editor. Wrap cases in a document with `schema_version`, `corpus`, `release` and `cases`. For the real benchmark set `corpus` to `approved`, and pin the exact `approved-…` release. For an answered or escalated case the validation tool requires versioned expected sources and an expected answer, claims or escalation. Full semantic support still requires the reviewer to examine the original source. Complete the `review.status` and `review.reviewer` fields after that check.

Coverage targets come from the Idea Phase proposal. The 300 base cases include 90 direct or multi-source, 40 comparison or eligibility, 40 multilingual/code-mixed, 30 ambiguous or multi-turn, 30 stale or conflicting, 40 adversarial/security and 30 unanswerable/out-of-scope. Add two translations for each of 50 matched base questions for another 100 cases. Use the schema’s narrower categories to cover numerical amounts, fees, interest, calculations, conditions, exceptions, channels, citations, follow-ups and official navigation across those groups. Do not fill an allocation solely to increase counts.

## Custodian freeze and scoring

Run the final freeze only in the independent custodian workspace after supported scope and human review are complete. Export the hash, release and count for the evaluation operator. The preparation team should not inspect the held-out questions or answers. Review lexical similarity flags, policy grouping and cross-language leakage manually. Lexical checks do not prove semantic independence.

```sh
cd backend
python -m app.eval_dataset audit ../evaluation/datasets/g5/development.json
python -m app.eval_dataset freeze ../evaluation/private/final.json > ../evaluation/private/seal.json
```

Judge each approach from blinded outputs using the same source and rubric. Give correctness credit only if the substantive answer or refusal is correct for that case, including applicable scope and exceptions. Record total and correct material claims, unsupported material claims, total and correct citations, and a judgement for clarification or escalation when applicable. Wrong or unnecessary abstentions for supported requests receive `answer_correct: false`. Record and adjudicate reviewer disagreement before supplying one final row per case and approach. Never remove wrong answers from the adjudication denominator.

```json
[
  {
    "case": "reviewed-example-001",
    "approach": "compass",
    "reviewer": "team-reviewer-identifier",
    "answer_correct": true,
    "material_claims": 0,
    "correct_claims": 0,
    "unsupported_claims": 0,
    "citations_assessed": 0,
    "citations_correct": 0,
    "clarification_correct": true,
    "escalation_correct": null
  }
]
```
