# T13 restricted demo readiness

**Decision: HOLD shared demo.** Local synthetic operations rehearsal passed. Maintainer, editorial and safety sign-off, a staffed approved correction channel and restricted deployment validation are still required. This record provides technical evidence for those approvals.

## Rehearsal record

Run at 2026-12-28 19:34 UTC against a disposable PostgreSQL 17 cluster, using manual drafting, synthetic evidence and stubbed identity-provider responses. The [operator runbook](../backend/operations/README.md) includes the repeatable command and recovery procedure.

| Measure | Observed |
| --- | --- |
| Fixture lifecycle | Imported fictional English source, extracted 10 injured civilians, denied preapproval publish, approved and published with a safe version citation, imported corrected count 12, found affected public ID through version dependencies, withheld old ID, obtained new approval and published corrected account |
| Takedown / pause | Publish denied while paused; administrator withdrew corrected ID during pause; source pause denied new imports; both public IDs withheld |
| Queue age | 3 of 3 open jobs measured; median 0.85 seconds, below the staffed 24-hour target in the synthetic run |
| Failures | No failed jobs in the lifecycle run; separate ingestion regression exercises retry, terminal failure and replay |
| Fetch success and p95 | 0 external attempts; success rate and fetch p95 unavailable. Mock-fetch regression records two failures and one success; no external service measurement |
| Reader latency | 17.12 ms p95 across two local ASGI read probes; limited sample, no deployed gateway latency measurement |
| Model spend | 0 reserved micro-USD across 2 reviewed claim revisions; 0 per reviewed item; model disabled |
| Coverage / caps | One fictional English source, paused at rehearsal end; zero external services, fetches, archives, and third-party model tokens |
| Backup / restore | 0.22 s encrypted backup, 0.72 s restore and quarantine; both old and corrected IDs return HTTP 410 after restore of the pre-withdrawal backup; no visible payload, all sources and privileged grants disabled, outbox reconciled to zero |
| Automated verification | All 51 PostgreSQL-backed backend tests passed, including publication safety, source policy, review role and extraction tests; separate real encrypted backup/restore rehearsal passed |

Timing is specific to this miniature fixture and machine. Measure the deployed backup volume, restore time, queue ages, reader latency and recovery reconciliation against actual staffing and load before pilot.

## Platform and accessibility evidence

T12's [Flutter smoke run](https://github.com/Divyanshu-kumar14/The-Human-Record/actions/runs/52367391347) passed 21 Flutter tests and web, Android and Linux builds using the pinned Flutter/Dart toolchain. T13 changes backend operations only. The [client README](../apps/tracker_flutter/README.md) lists the supported CI build environments, artifacts and staging-origin guard. Widget coverage includes compact layout, keyboard navigation, 200% text scaling, stale records, foreground refresh and credential revocation. Physical Android/desktop device runs, browser/device accessibility with assistive technology, real native citation handoff and shared-gateway access remain unverified.

## Edge-case checklist

| PRD case | Evidence or remaining gate |
| --- | --- |
| E39 / X09 | Transactional withdrawal, revalidation tests and reader 410; verify gateway caches and reconnection on two real devices |
| E40 | Existing outbox rollback/retry test; restored outbox drained to zero |
| E41 | Screening and restricted-evidence regression; verify private correction channel and safety triage with owner before admission |
| E42 | Backend unavailable/worker-held regression and reader safe states; exercise deployed outage |
| E43 | Filter, compact layout, keyboard and large-text widget tests; physical mobile/network and assistive-tech testing pending |
| E44 / X16 | Actual encrypted backup restored into isolated database with withdrawal quarantine and audit; deployed rollback and native migration/cache exercise pending |
| E45 | Release gate tests cover missing/unsafe citations, expired or revoked grants, stale revisions and pause |
| X19 | Reference-only backend audit; inspect deployed access logs, crash diagnostics and telemetry for payload redaction |
| X20 | Restricted database grants, review-role/session tests and client state clearing; real identity and gateway validation pending |
| X21 | Reviewed HTTPS citation, link validation and client launch tests; native browser handoff pending |
| X22 | Checked-in staging/production origin guard passes CI; confirm actual private gateway deployment and distinct credentials |

## Required sign-off

| Approval | Status |
| --- | --- |
| Maintainer | Local automated evidence available; confirm restricted origin, secret separation, supervised daily encrypted backups, recovery key custody, recovery register and deployed restoration |
| Editorial reviewer and independent reviewer | Fixture policy and explicit approval exercised; real staff assignments, scope and risk authority pending |
| Privacy/safety and correction owner | No staffed approved private correction contact supplied. Confirm private contact and publish safe correction instructions to admitted participants, retention/deletion schedule and urgent escalation procedure |
| Accessibility / test operator | CI evidence available; platform and assistive-technology acceptance pending |

Keep shared admission closed until signed release gates, audit/version links, source permissions, publication and withdrawal behavior, and recovery integrity are confirmed. The local rehearsal can be repeated without shared deployment or real-world sources.
