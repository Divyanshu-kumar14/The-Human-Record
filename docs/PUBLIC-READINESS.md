# Public readiness and staged rollout

**Decision — public release on hold for web, Android, iOS/iPadOS, Windows,
macOS and Linux.** Restricted staging requires its own admission approval. CI
builds and synthetic rehearsals provide technical evidence. The shared approvals,
live deployment checks and target approvals below are pending.

## Decision record

Keep the signed record in the approved release store. Record the candidate commit
and artifact digest, API version and minimum safe build, environment and origin,
scope of approved data, and target versions and channels. For each gate attach
the evidence reference, reviewer, review date, decision and any limits or expiry.
Keep raw evidence, access details and incident contacts in restricted storage.
Treat a missing, expired or failed shared approval as a hold on public access.
Treat a failed target gate as a hold on that target and update the support notice.

| Shared gate | Evidence required before approval | Accountable reviewer |
| --- | --- | --- |
| Methodology and editorial review | Approved version, evidence and numeric rules, treatment of conflicting estimates and shared source lineage, and a review of coverage limits and sample releases | Editorial lead |
| Source rights and legal review | Per-source approval for collection, retention, quotation, attribution, redistribution and any processor use, with terms and expiry recorded. Review the actual release scope and the correction and takedown process | Source owner and qualified legal reviewer |
| Privacy and safety | Signed assessment of reidentification, source and subject exposure, suppression, data retention and deletion. Check the released projection and logs through the gateway | Privacy and safety lead |
| Independent high-risk review | Qualified second reviewer signs affected revisions, with decision reasons and a verifiable audit trail. Spot-check that withheld content is absent from public responses | Independent reviewer |
| Accessibility | Manual keyboard, screen-reader, focus, scaling and responsive checks on each proposed supported target. Resolve blocking findings before approval | Accessibility lead |
| Security | Assessment of deployed ingress, session revocation, least privilege, API authorization, caching, logging, and release integrity. Resolve blocking findings and track remaining findings with owners | Security reviewer |
| Corrections and incident response | Staffed private intake, coverage and backup assignments, urgent escalation contacts and an exercised incident procedure | Operations and correction leads |
| Pilot and recovery | Sustained pilot evidence, verified correction and withdrawal, and a successful isolated restore from the approved backup process | Operations and editorial leads |

The release owner signs the decision after the shared reviewers and each enabled
target owner sign. Attach platform distribution or store approval where it
applies. Record the decision again if the approved data scope, gateway policy,
compatibility contract or candidate changes materially.

## Restricted rehearsal

Use the [staging runbook](../deploy/web/README.md) with an approved HTTPS gateway
and a capped, authorized staging corpus. Verify authenticated admission to the
app and its API, denial of direct backend access, session controls, response
headers, caching and revocation through the deployed origin. Record candidate
hashes, test window, and the exact browser, OS, device and assistive technology
versions. Redact credentials and protected material from captures.

Use these candidate pairings to define the web support matrix. Approve only the
tested versions and explicitly record any narrower scope. Run the reader checks
in a clean profile and in a profile that loaded the previous candidate with open
tabs and ordinary browser caches. Test review in the supported desktop browsers.

| Surface | Candidate browsers and assistive technology |
| --- | --- |
| Windows | Chrome, Edge and Firefox. NVDA with each supported browser |
| macOS | Safari and Chrome. VoiceOver with each supported browser |
| Linux | Chrome and Firefox. Orca with each supported browser |
| Android | Chrome on a phone, with TalkBack |
| iOS and iPadOS | Safari on a phone and tablet, with VoiceOver |

1. Search and filter, open a record and citation, and use back and forward.
   Reload and open its canonical link in a new tab, from an external app and
   after admission. Compare unknown, malformed and withdrawn routes. Confirm
   titles, focus, announced status, reading order and keyboard access through
   search, detail, methodology, correction guidance and desktop review. Verify
   the same flows with large text and a narrow viewport.
2. Verify anonymous and expired sessions cannot read restricted data or perform
   review. Sign in as an authorized reviewer, prepare a synthetic draft, then
   sign out in one tab and resume or refresh other tabs. Repeat with operator
   revocation and an attempted privileged read and write. Verify access is
   denied and the client clears drafts and receipts when revocation is detected.
   Check history, storage, logs and external citation requests for session or
   restricted data leakage.
3. With a synthetic record open, disconnect or make the API unavailable. Check
   that revalidation hides evidence, the UI explains its state and static
   reading and correction guidance remain usable. Probe foreground refresh,
   background resume, reconnect, reload and cache behavior after a deploy and
   rollback. Repeat with a build below the server's minimum safe version.
4. Run a synthetic correction through intake, triage, review and publication.
   Verify the prior record is withheld and the corrected version has the
   approved source and revision. Withdraw it with an authorized operator.
   Verify list exclusion, safe direct-link response and absence of withdrawn
   evidence after refresh, resume and reconnect, including from a tab open before
   the withdrawal. Record elapsed times and reconcile the publication events.

## Pilot evidence and recovery

Agree on a staffed pilot window, corpus and operating budgets before admission.
Record daily coverage, sample sizes, failures, backlog, median queue age,
fetch success, reader p95 and cost per reviewed item. Review authorizations and
methodology with the [evaluation guide](../backend/evaluation/README.md) and
collect metrics through the [operations runbook](../backend/operations/README.md).
Report held-out precision and recall (targets at least 95% and 80%), abstention,
wrong merge proposals (under 5%), and duplicate-origin errors (zero on known
cases). Require safe provenance on every published quantitative claim and zero
unreviewed or restricted releases. Assess the staffed median queue-age target
of under 24 hours over the pilot window and retain denominators and uncertainty.
Record correction acknowledgment and resolution times. Compare routine
acknowledgment with the proposed two-working-day pilot target and verify staff
can triage urgent safety reports and withhold affected material promptly.

Restore an encrypted backup to an isolated cluster using the operator runbook.
Choose one older than a known withdrawal. Record recovery time and lost work,
verify restored projections are quarantined and revoked privileges stay closed,
reconcile pending publication events and prove the withdrawn ID is still
unavailable. Require fresh review before any restored evidence is published.
Retain the correction and withdrawal timeline under the same release record.

## Release, hold, rollback and withdrawal

Start with approved restricted web participants. Promote the exact tested
artifact in stages only after sign-off and a fresh check of the gateway,
correction coverage and withdrawal. For every native release, use the signed
artifact and approved channel in the [shared checklist](../apps/tracker_flutter/RELEASE.md).
Monitor the pilot measures, access failures and pending withdrawals at each
expansion. Pause expansion and close public admission on a shared safety issue.
Alert the duty owner and preserve the release and audit references.

| Target | Release only after | Hold or roll back |
| --- | --- | --- |
| Web | Restricted deploy, browser matrix and staged promotion approved | Close admission or return the origin to restricted mode. Atomically restore a verified bundle compatible with the safe API. Recheck existing sessions, caches and links |
| Android | Internal Play track install and update tested, approved AAB and distribution track | Halt the rollout. Use a signed update with a higher version code for installed copies. Follow the [Android runbook](../apps/tracker_flutter/android/CANDIDATE.md) |
| iOS and iPadOS | Internal TestFlight on approved physical devices and distribution sign-off | Pause distribution or expire the test build as applicable. Release an approved replacement via the same channel. Follow the [iOS/iPadOS runbook](../apps/tracker_flutter/ios/CANDIDATE.md) |
| Windows | Signed MSIX and verified installation, update and publisher trust on supported versions | Withdraw package availability and issue a signed compatible update through the controlled channel. Follow the [Windows runbook](../apps/tracker_flutter/windows/CANDIDATE.md) |
| macOS | Notarized, stapled DMG verified on supported hardware | Remove the affected download or stop distribution, then issue an approved signed and notarized replacement. Follow the [macOS runbook](../apps/tracker_flutter/macos/CANDIDATE.md) |
| Linux | Signed manifest and tested install and upgrade on the approved distribution | Remove the affected artifact from distribution and issue a signed compatible replacement. Follow the [Linux runbook](../apps/tracker_flutter/linux/CANDIDATE.md) |

For a record withdrawal, stop publication as needed and use the authorized
server-side withdrawal procedure immediately. Check all enabled targets for list
exclusion, safe deep links and stale-state recovery. Package removal may leave
installed copies, so enforce the minimum safe build at the API whenever older
clients must be denied. Before changing a backend version, close correction
intake and block legacy review ingress pending verification. Reopen only after
compatibility, revocation and withdrawal checks pass and the responsible owners
sign the recovery decision.

## Coverage and support notice

Publish a dated, approved notice alongside the candidate before expanding its
audience. List authorized public source names and versions, covered languages,
areas and date ranges, material exclusions, known gaps and the methodology
revision. Explain that records describe reviewed available evidence and cannot
establish complete coverage or population totals. List tested browsers and OS
versions, approved native channels, held targets, and the supported desktop web
path for authorized review. Provide the approved private correction channel
and tell readers to send the opaque record ID, displayed source/version and a
brief issue while keeping personal or raw evidence out of public reports.

Current disclosure for restricted staging is synthetic coverage only, with no
public launch or supported production targets approved. Publish actual coverage,
support and contact details only after the relevant owners verify them.
