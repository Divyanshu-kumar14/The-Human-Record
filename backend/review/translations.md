# Multilingual evidence rehearsal

The private Spanish-to-English and French-to-English workflow accepts only fictional material from an active fixture source. Live publication remains English-only. Language approval requires a separate qualified evaluation and release decision.

## Prepare a paired case

Apply migrations and the updated review grants. Use `demo` or `staging` and an internal-retention fixture source. Keep original and translated UTF-8 files in an authorized local directory. Screen both exact inputs for fictional content and safe retention. Use zero-based Unicode code point offsets with exclusive ends, calculated after NFC normalization, newline normalization and trimming. Check both selections against the source text.

```sh
uv run --project backend --locked python -m backend.translation \
  example-fixtures fictional-report es original.txt english.txt \
  --original-span 0 32 --translated-span 0 38 --uncertainty wording --screened
```

Supply `INGESTION_DATABASE_URL` through the trusted operator environment. The command returns a pair UUID. Use `--transliteration` for the reviewed rendition of a name or term, and use the uncertainty marker for wording, names or scope. Each pair pins both immutable evidence versions and offsets and identifies a single source. The ingestion and claim pipelines exclude both rendition versions. If the wording or boundaries need correction, stage a new pair.

## Assess the pair

The database operator verifies reviewer competence for the named language and records the qualification decision in the private review register. Insert a row in `evidence.translation_qualifications` with the reviewer `actor_id`, current `grant_version`, `source_language` and an expiry. Revoke superseded qualifications with `revoked_at`. The gateway and API require the ordinary reviewer role as well as an active qualification for the pair language.

- Fetch the two exact spans with `GET /internal/v1/translations/{pair_id}`. Compare original meaning, numeric and population qualifiers, origin dependence, scope and reporting-period comparability, and transliteration. A translation and its original share one origin.
- Submit `POST /internal/v1/translations/{pair_id}/review` with the normal idempotency header. Rate `meaning`, `qualifiers`, `source_dependence`, `comparability` and `transliteration` as `pass`, `fail` or `uncertain`. Use `faithful`, `incorrect` or `insufficient_evidence` for `reason`. Any uncertainty in the ratings leaves the pair held. Two distinct current qualified reviewers must pass all dimensions for `evaluation_passed`.
- Use the source's `purge-expired` operation to remove text beyond its retention window. Pairs are accessible for up to seven days and revoked source access closes them earlier. Quarantine restore removes staged text and revokes qualifications. Retain the private review records under the evaluation policy.

## Evaluate each language before release

Run `uv run --project backend --locked python -m backend.evaluation.multilingual` to validate the fictional corpus and report language coverage. Provide a qualified reviewer capture with `--reviews` to score rubric agreement and unsafe approval by language. Bind the capture to the report's `corpus_sha256`, keyed by case ID. Capture `decision`, `hold_reason` and the five rating fields. For structural holds, leave the ratings null and use `unsupported_language`, `source_extraction_failed` or `invalid_span` as the reason. For a semantic hold, use `semantic_review` and supply the ratings.

Use `--baseline` with an earlier report to compare sample distributions. Record approved source rights, language and area limits, reporting windows, newly missing strata, reviewer qualifications and per-language outcomes before any live scope change. Agree the sample and quality thresholds with the editorial lead before scoring held-out cases. The default fictional report has no qualified reviewer results. The public methodology discloses the current English-only scope.
