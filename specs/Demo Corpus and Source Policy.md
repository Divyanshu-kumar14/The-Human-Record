# T01 · Demo corpus and source policy

Implementation of T01 from the Civilian Harm Tracker PRD v3 (§§1–5, 9, 13). This policy is ready for engineering use with synthetic fixtures. Product, editorial and operations sign-off for a shared demo is pending.

## Demo scope

| Decision | Working baseline |
| --- | --- |
| Audience | Developer and invited product or editorial reviewers. Local development first. Any shared demo requires restricted access and named operators. |
| Corpus | English-only synthetic reporting with fictional sources, places, and reporting periods. The starter cases below are the only approved source material for this task’s local checks. Expand with synthetic fixtures during implementation. |
| Real-world coverage | No conflict or historical window selected. Real-source ingestion and external archiving are disabled. The demo describes its records as synthetic and makes no coverage claims. |
| Reader fields | Reviewed assertion, reported qualifier or unknown, generalized place if safe, coarse event date, assessment date, safe citation and safe revision notice. Suppress or withhold when these fields could expose protected information. |
| Local budget | Ceiling of zero paid services, zero external fetches, zero external archive requests and zero third-party model tokens. Use local fixtures and stub or manual extraction. The maintainer must approve per-source rate/size, per-run token and daily spend caps before enabling any corresponding service. |
| Desktop candidate | Linux x86_64. The local workstation has a graphical session, CMake, clang, Ninja and pkg-config. Flutter and Dart are absent from PATH, and a hosted Linux runner has yet to be confirmed. T04 owns the actual web, Android and Linux build checks. |

## Source approval and preservation

| Source ID | Origin | State and basis | Owner and allowed use |
| --- | --- | --- | --- |
| `synthetic-seed` | Fictional origins defined below | Enabled only for local T01 fixture checks under this policy. | Repository maintainer role. Local fixture input, versioned in Git. No fetch, external model processing or archive submission. |
| External sources | Unselected | Disabled pending individual editorial and permissions review. | Assign a named source owner and record approval before any use. |

For each real source candidate, record the following in the restricted source registry before enabling it.

1. Record source ID, organization and publisher, canonical references, language, reporting window and likely original reporting or syndication relationships. Record policy version, named owner, approver, approval and review dates, state and pause reason when applicable.
2. Record the permitted access method, hosts including redirect destinations, content types, rate and size caps, and permission basis for fetching, restricted storage, excerpts and publication. Track external processing and archiving separately. Missing or uncertain permission keeps the corresponding activity disabled. Refer unresolved rights questions to the designated legal or editorial owner.
3. Set the retention class and expiry, attribution requirements and citation permission. Record archive state as unavailable, prohibited, unsafe, pending or available. Approved availability is a prerequisite for using an archive as evidence. Permission to fetch does not establish permission to redistribute or archive.
4. Before publication, require an exact reviewed document version, a safe version reference, and an approved citation that a reviewer can open or inspect. Check titles, excerpts, links, redirects and metadata for identifying detail and reachability. If a source is unavailable and no safe permitted substitute copy exists, withhold the affected assertion. Material changes, retractions and permission loss require re-review and may require immediate withholding.

## Classification and retention

| Class | Examples and handling | Demo retention |
| --- | --- | --- |
| Public-view | Allowlisted synthetic snapshots, versioned methodology and safely worded notices. Shared demo access is restricted. | Keep synthetic seed text in Git. Delete runtime demo copies within 30 days of demo close. |
| Internal | Drafts, job states, reviewer decisions and audit records with safe references only. Limit access to designated roles. | Purge or anonymize demo runtime data within 30 days of demo close. Escalate any required retention exception to the maintainer and editor before collection. |
| Restricted | Permitted evidence snapshots, source context or correction contact details. Segregate from published data and logs, encrypt and audit access. | T01 collects none. Each later source or intake channel needs a separately approved retention and deletion schedule. |
| Prohibited | Private identifiers, witness contact in evidence, precise sensitive locations, graphic material and other content excluded by the PRD. | Do not intentionally collect. Restrict accidental captures immediately and route for redaction or deletion, including downstream copies. Keep a safe audit reference only. |

For a shared demo with persisted data, the proposed encrypted backup expiry is 14 days from creation. Stop backing up closed demo data, expire remaining snapshots under that schedule and verify retained audit and revocation controls before putting a restore back into service. A restore must not resurrect withdrawn or deleted content. The maintainer confirms purge and restore behavior in T13 before a shared demo.

## Editorial and release rules

- Review the exact claim and evidence version, approved use, scope, attribution and safe preview before approval. Preserve the source’s wording, uncertainty, harm category and population. Use generalized place labels only where safe. If details or combined fields could identify someone or expose a sensitive place, suppress the field or withhold the entire record if the rest remains unsafe.
- Count at least two reviewed independent origins supporting the same comparable assertion before marking it independently corroborated. Copies of the same wire report, statement or interview count as one origin. Unknown lineage adds no corroboration. Review actor attribution separately from evidence of harm.
- Treat approval and publishing as separate actions. A reviewer approves a specific revision. A publisher checks that approval and policy remain current. High-risk attribution, sensitive detail, exceptional overrides and significant corrections require a distinct qualified second reviewer. Hold the affected release when that reviewer is unavailable. Preserve safe audit reasons without copying restricted details into notes.
- Give immediate priority to credible safety reports and loss of citation permission. Record the affected assertions and withhold while the editor evaluates correction, retraction or withdrawal. Reapprove any replacement revision.

## Starter labeling guide

Label one assertion per harm category, population, scope and reporting period. Record the exact fixture sentence and version, the source origin and relationship, as well as any abstention or hold reason. Keep event period separate from document publication date. A single document can contain multiple assertions. For disputed or conflicting reports, record each account, compare scope and explain the difference. For corrections, supersede only the affected assertion and preserve the original version link. In the cases below, unquoted metadata is fixture setup, not inferred from the evidence text.

| Document / version | Fixture evidence and setup | Expected labels |
| --- | --- | --- |
| `SYN-D1/v1` | “At least 10 civilians were injured in Area A on Day 1.” Origin A. | Incident-specific civilian injuries. Lower bound 10, upper unknown. Coarse Day 1, Area A. Single origin with this document alone. |
| `SYN-D2/v1` | “At least 10 civilians were injured in Area A on Day 1.” Publisher B explicitly republishes origin A. | Keep its document version and shared-origin relationship. D1 and D2 still provide one origin. |
| `SYN-D3/v1` | “At least 10 civilians were injured in Area A on Day 1.” Fixture metadata independently establishes origin C for the same assertion. | With reviewed D1 and D3, the comparable assertion meets the two-origin threshold. The matching wording alone establishes no independence. |
| `SYN-D1/v2` | “Our earlier estimate was wrong. Up to 10 civilians were injured in Area A on Day 1.” Origin A corrects D1/v1. | Upper bound 10, lower unknown. Supersede D1/v1 and queue re-review of dependent records, including the stale republication. A and C now report distinct estimates. The reported bounds overlap at 10, so do not label them contradictory on that basis. |
| `SYN-D4/v1` | “No injuries were reported in Area B on Day 2. Several civilians were displaced.” | Two assertions. Explicit none reported for injuries, population unspecified. Unquantified civilian displacement. Deaths are not reported, with no numeric field. |
| `SYN-D5/v1` | “People were injured near [SENSITIVE_LOCATION_TEST_MARKER].” Origin unknown. | Unquantified injuries, population unspecified and lineage unresolved. Hold publication until location risk is assessed. The marker and location never enter a public projection. |

## Ownership and open approvals

| Role | Decision needed before broadening scope |
| --- | --- |
| Product owner | Confirm the invited audience, demo mode and timing. Any historical corpus requires a separately approved conflict and window. |
| Editor and independent reviewer | Approve source eligibility, policy and adjudication examples. Name the second reviewer before high-risk publication. No one is recorded as having signed off. |
| Maintainer | Confirm runner access and app tooling in T04, approve operating budgets before external processing, and verify access, retention, backup and incident response in T13. |
| Privacy/legal and correction owner | Required for applicable real-source permissions and public release. Identify a staffed private correction and escalation route before making a shared demo available. |
