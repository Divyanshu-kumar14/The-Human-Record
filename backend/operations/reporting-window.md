# Approve a separate reporting window

The bundled July–September 2025 English reporting window uses fictional reports and geography. Its manifest is disabled. Use it to rehearse a scope review and compare coverage with the original held-out corpus.

```sh
uv run --project backend --locked python -m backend.evaluation.reporting_window > /tmp/reporting-window.json
```

The local baseline identified 8 of 9 gold claims with 8 of 8 exact matches and zero drafts from ineligible documents. The disclosure simulation found four coarse-region candidates and held five claims. Three were held by regional count rules, one by geography and one by dates. The corpus includes one origin shared across two publishers. The scope, date and origin distributions all differ from the original held-out corpus. The report includes denominators and confidence intervals for the extraction measures.

## Approval and release

1. Record a separate historical interval and source allowlist. Review each source's acquisition, retention, public citation and language permissions using the existing source approval process. Check stated origins for republication, sourcing dependence and missing provenance.
2. Evaluate an independent held-out corpus scoped to those dates, sources, language and regions. Review exact claim accuracy, qualifier and date meaning, abstentions, competing labels and reidentification risk. Consider what public citations and other available reports could reveal when combined. Revisit per-region count minimums and keep ambiguous, unrecognized or unsafe labels held pending review.
3. Use the reviewed scope fields from `scope.json` as the shape of a new `rules.reporting_window` object. Keep the evaluation-only `documents` map in the corpus. After separate approval, set `enabled` to `true` and record the durable decision ID in `approval_ref`. Use identical scope objects in current approved source and editorial policy versions. Issue a new policy version for every change in scope or approval.
4. Preserve the existing publication approval process, including exact approved neutral labels and citation metadata. Each linked report must be from an approved source and have a publication date inside the interval. Incident and aggregate dates must be bounded within the scope. Approximate counts, unknown counts and lower bounds below the local minimum are held. Recognized aliases map to the reviewed neutral region only when all provided labels agree on it.
5. Verify the live methodology dates and coverage limits before releasing any record. Explain coverage discontinuity wherever windows are compared. A change in published record counts can reflect changes in eligible sources, geography, dates or review capacity. Pause affected sources and withdraw affected records when permission, privacy or scope changes. A changed monitored report with an unverified date is withheld until a dated version can be imported and reviewed.
