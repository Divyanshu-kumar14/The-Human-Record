# Incident and lineage review

Apply the backend migrations before using `backend.matching.store`. These functions are for trusted backend callers. Pass the authenticated reviewer identity and a reason for every write. Reviewer access control and publication are separate tasks.

## Suggest and review matches

Populate `evidence.coarse_places` with approved area keys and safe display labels. Add reviewed aliases to `evidence.coarse_place_aliases` using NFC, case folding and single spaces. `suggest(db, claim)` returns up to ten candidates by default and accepts a limit from one to twenty. It matches incident claims on an approved place alias, overlapping coarse dates, or both. Conflicting known signals exclude a candidate. Results carry the signals that matched and the exact incident revision. A reviewer decides whether to act on each result.

Pass `ClaimRef(claim_id, revision)` and, when targeting an existing incident, `IncidentRef(incident_id, revision)` to `review_match`. Use `create` to open an incident, `attach` to add a claim or replace its attached revision, `hold` to record an unresolved draft, and `reject` to dismiss a candidate at the reviewed revision. Use the latest matching decision ID as `expected_decision` after an earlier decision. Aggregate accounts stay linked to their evidence outside incident membership.

An explicit `merge_incidents` retires the source into the target. `split_incident` moves an exact subset of active claim revisions into a new incident whose coarse match fields come from the chosen account in that subset. `retract_claim` closes only the affected account's membership. Each operation records who acted and why. Use the returned incident revisions for follow-up decisions. On `ReviewConflict`, reload the incident, claim or decision before reviewing again.

## Review origins and assess claims

`review_lineage` assigns an origin to one claim revision and one evidence span. Reuse a single `origin_id` for copies or accounts that rely on the same underlying statement, interview or dataset entry for that claim. Supply `None` when the underlying origin is uncertain. When revising a lineage decision, pass its current ID as `expected_review` and refresh the incident revision before assessing it.

`assess_incident` compares each account against a focal claim. It preserves estimates separately and counts reviewed origins only for the focal claim and comparable accounts that agree with it. Shared origins, documents and exact normalized bodies are deduplicated. Conflicting origin assignments within one such group require further review.

`review_attribution` records a separate actor and proposition with its own reviewed evidence spans. Independent corroboration requires at least two reviewed supporting origins for that proposition. Use `evidence.current_incident_assessments` and `evidence.current_attribution_reviews` for the current revision. Membership and lineage changes invalidate the affected current assessments while retaining their history.

## Held-out replay

```sh
TEST_DATABASE_URL=postgresql://... uv run --project backend --locked python -m backend.matching.evaluate
```

Use an empty disposable PostgreSQL database. The replay migrates it and rolls back the synthetic fixtures. It reports wrong suggestions among adjudicated proposals, separate unresolved counts, and Wilson 95% intervals.

The held-out replay generated all three known same-incident candidates. One of four adjudicated suggestions was wrong (25%), above the target of under 5%. One proposed match and three lineage pairs had unresolved labels. There were zero automatic merges and zero false independence results among the three tested pairs with a reviewed shared origin. These counts describe the synthetic fixtures. Incident suggestions require manual review.
