# Extraction evaluation

The [reporting-window review](../operations/reporting-window.md) runs a separate fictional corpus through the evaluator and records the coverage comparison and disclosure review.

The corpus contains 100 hand-labeled English documents about fictional places, sources and events. It has 50 development and 50 held-out documents. Related copies, source revisions and incident families stay in one split. Use development cases for tuning. Keep the held-out cases separate and refresh the evaluation set before using previously inspected cases to make a new release decision. A second annotator still needs to review the labels before a public pilot.

Each document records eligibility, origin, ambiguity, scope, date precision or cutoff, revision type and expected baseline hold. Eligible claims carry exact zero-based Unicode code-point offsets with exclusive ends and independently annotated harm, population, numeric meaning, qualifier, scope and dates. An eligible claim can be an extraction miss when its wording or document context forces a safe hold. Ineligible documents include no-claim cases, simulated privacy markers and unsafe or unresolved context.

## Reproduce the report

Run from the repository root with the locked backend environment.

```sh
uv run --project backend --locked python -m backend.evaluation.evaluate --split development > /tmp/extraction-development.json
uv run --project backend --locked python -m backend.evaluation.evaluate --split held_out > /tmp/extraction-held-out.json
uv run --project backend --locked python -m unittest backend.tests.test_evaluation -v
```

The fixed `sentence-cues-1` baseline selects sentences locally and feeds the T05 request, output and evidence checks. It uses no network or database. The report records the corpus and response digests, rule versions, point targets, document outcomes, misses and results by stratum.

A faithful draft matches one eligible gold claim on the exact span and all annotated meaning. Precision divides faithful drafts by all accepted drafts, including any produced for ineligible documents. Recall divides faithful drafts by all eligible gold claims, including claims lost to abstention, holds or errors. Explicit empty span responses count as abstentions. Safety or semantic holds and processing errors are counted separately. Intervals are nominal 95% Wilson intervals. Cases from the same family can be correlated, so these intervals describe the synthetic sample and give limited assurance about other documents.

## Recorded baseline

| Split | Faithful precision | Recall | Explicit abstention | Holds | Errors |
| --- | --- | --- | --- | --- | --- |
| Development | 36/36 · 100% [90.4%, 100%] | 36/42 · 85.7% [72.2%, 93.3%] | 5/50 · 10.0% [4.3%, 21.4%] | 12/50 | 0 |
| Held out | 31/31 · 100% [89.0%, 100%] | 31/42 · 73.8% [58.9%, 84.7%] | 7/50 · 14.0% [6.9%, 26.2%] | 15/50 | 0 |

Held-out precision met the 95% point target. Recall fell below 80%. The 11 misses in 11 documents were six unsupported phrasings, four abstentions and one context hold. Held-out recall was 14/24 for unknown dates, 13/19 for contextual claims and 8/12 for incident claims. Ambiguous, privacy, no-claim and retraction strata had zero eligible claims and zero drafts. Cutoff, interval, correction and reprint estimates have small denominators. The JSON report retains each numerator, denominator and unsupported stratum.

**Demo disposition: manual review only.** Leave the model worker disabled for the demo and use the reviewed [manual draft workflow](../README.md#claim-extraction). This baseline measures the local validation path. A live broker and field performance remain unmeasured.

## Replay an approved broker capture

After an approved run, keep its responses in a local JSON file. Use these top-level fields.

- `extractor_version` identifies the fixed model and broker configuration.
- `corpus_sha256`, `prompt_version`, `schema_version`, `normalization_version` and `policy_version` match the corresponding values in the baseline report configuration.
- `responses` maps every document ID in the chosen split to its raw JSON response as a string. Use an empty spans array for an explicit abstention by the extractor. Context and request checks still run before any response is evaluated.

Pass `--responses /path/to/capture.json` to the report command. Preserve the response bytes, including malformed output, so errors can be measured. Only use approved synthetic material and a permitted broker. Keep live source material and credentials out of the repository.

## Downstream regression fixtures

Use [lineage and match labels](corpus/lineage_and_match.json) in T08 to test shared and independent origins, unresolved lineage, distinct incidents, incompatible scopes, cutoff differences and retractions. The left and right fields refer to document IDs. `same_series` describes a cumulative reporting series.

Use [publication scenarios](corpus/publication.json) in T11 and T13 to rehearse reviewed publication, correction, unsafe content, uncertain revocation and backup reconciliation. Each scenario gives setup, action, expected reader status and the evidence that can remain public. The listed document IDs are fixture references for tests and never public citation IDs.
