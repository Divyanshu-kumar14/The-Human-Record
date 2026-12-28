# Staffed pilot corrections

Keep shared admission restricted until the operators have completed the [demo release gates](../../specs/Restricted%20Demo%20Readiness.md) and signed the correction rehearsal. The application accepts reports only during an authorized staffing window.

## Coverage and handover

Record the following in the private pilot register before enabling intake.

| Assignment | Evidence to record |
| --- | --- |
| Moderation lead and alternate | Named people, coverage hours, safe contact route and confirmation that each can access both queues |
| Safety lead and alternate | Who is monitoring urgent reports and who can pause publication or the gateway during an absence |
| Editorial reviewer and independent reviewer | Verified identities, qualification and separate approval authority for each high-risk case |
| Evaluation annotators and adjudicator | Two named annotators and who resolves disagreements, with each assigned to the same corpus revision |
| Release and privacy owners | Acceptance of the rehearsal, approved retention limit and deletion schedule, and responsibility for renewing or closing intake |

At handover, review open references, the oldest unacknowledged request in each queue, withdrawn records, outstanding evidence checks and the next coverage deadline. Transfer ownership in the restricted register and confirm the incoming operator has access. When coverage lapses, close intake at the gateway and remove `CORRECTION_INTAKE_UNTIL`. Pause shared admission and escalate through the verified alternate. If independent review is unavailable, leave affected records withheld.

Provide admitted participants the safe contact route before admission. Tell them that the on-screen reference confirms private receipt. The ordinary pilot target is human acknowledgment within two working days. Acknowledge through the approved private contact route when known. In-app submissions have no contact fields or public tracking page. For an urgent report, ask the participant to use their private pilot contact as well and triage as soon as reviewed.

## Deployment

1. Apply migrations and the updated [review grants](../review/grants.sql). Provision named moderator grants through `POST /internal/v1/review-access`. Moderation and editorial review are distinct grants. Both are checked against live identity and expiry.
2. Create the PostgreSQL group `human_record_intake` and apply [correction-grants.sql](correction-grants.sql) as the schema owner. Give the intake API a dedicated login inheriting this group, and set `CORRECTION_DATABASE_URL` in the restricted deployment. This login can submit and check staffing without reading reports. Use separate existing reader and reviewer logins.
3. Route `/v1/corrections` through the authorized pilot gateway. Restrict it to the admitted cohort, bound requests to 8 KiB with a short body timeout, and enforce a per-pilot-identity submission limit such as five requests per 15 minutes. The application also caps valid attempts across instances at 10 urgent and 20 ordinary submissions per UTC minute, including retries. Keep an approved private reporting route available if intake fills up.
4. Disable caching, cross-origin access and request/response logging on intake and moderation routes. Exclude retry keys, private references, raw text and contact information from telemetry. Reports are plain text and must be displayed as text. Attachments and contact fields are unsupported.
5. After staffing approval, set `CORRECTION_INTAKE_UNTIL` to the end of the authorized coverage window as a timezone-qualified ISO 8601 timestamp at most 24 hours away. Start only behind the restricted gateway. Check `GET /v1/corrections` returns `{"enabled":true}` with the supported `X-Tracker-Build` and matching `X-Tracker-Environment` request headers. The application also requires at least two unexpired moderator grants and two unexpired reviewer grants. The register supplies the shift-level availability check.

## Moderator operations

Use the authenticated reviewer API from an authorized desktop client. The optional reader endpoint uses only the restricted gateway session. The moderator routes require the dedicated role.

1. Check `GET /internal/v1/corrections?urgent=true` first, then `?urgent=false`. Each queue returns up to 50 open references with timestamps and the record ID. Unacknowledged reports come first, oldest first. Read the body at `GET /internal/v1/corrections/{reference}` only when needed. Reads of a report body are audited.
2. Send `POST /internal/v1/corrections/{reference}` with a fresh `Idempotency-Key`. Use `{"action":"acknowledge","reason":"correction"}` to record triage. Duplicate reports from independent retry keys have separate references. Close independently confirmed duplicates with disposition `duplicate` without disclosing another report or requester.
3. For a credible privacy or safety risk, verify the current record revision and send `{"action":"withhold","reason":"safety","expected_revision":1}` using the verified revision. This revokes the record and creates a correction flag for each dependent claim in one transaction. Probe the record through the gateway and confirm withdrawal. If the revision raced, refresh and retry against the current version. If the affected record is unclear or withholding fails, escalate and use the [publication pause and recovery runbook](README.md).
4. Review the exact cited versions, downstream records and any related incident groups. Keep identifying or threatening text in restricted intake. Record only safe identifiers and reason codes in handovers. Apply claim/evidence corrections, resolve the associated review flags once substantiated, and close the ticket with `{"action":"close","reason":"correction","disposition":"corrected"}`. Other dispositions are `no_change` and `withdrawn`. A closed ticket alone grants no release authority.
5. Obtain fresh primary and independent secondary approvals for each affected claim after withholding. A publisher must review the replacement projection and its exact revision binding. The republished record notes that it was reviewed after a correction request, using fixed public wording.

Closure erases the description and preserves the minimal disposition. Details older than seven days are withheld from the moderator API. Run this restricted maintenance daily and monitor its execution. Retain audit events under the approved audit policy. Include encrypted backups in the deletion policy. Quarantined restores erase report bodies before enabling any service grants.

```sql
UPDATE evidence.corrections SET description = NULL
WHERE description IS NOT NULL AND received_at <= clock_timestamp() - interval '7 days';
DELETE FROM evidence.corrections WHERE closed_at <= clock_timestamp() - interval '30 days';
```

## Rehearsal and evaluation

With synthetic reports, verify private receipt, retry-key reuse, safe handling of separate duplicates and throttling (E48). Send markup and oversize bodies (E37). Submit a simulated sensitive report and check it is restricted to the urgent queue, unavailable to other roles and absent from public payloads and audit text (E41). Withhold a synthetic record, probe its withdrawn state, then resolve the issue and show that only distinct renewed approvals allow a replacement. Record safe references, times, checks and outcomes in the private rehearsal.

Simulate the lead’s absence and a revoked moderator grant. Have the alternate confirm control of the queue and safe escalation. Simulate an absent second reviewer and verify the affected record stays withheld. Exercise the shift deadline and gateway closure. Keep the deployment restricted until the named operators have passed the rehearsal.

Before widening the pilot, both evaluation annotators independently label the same versioned sample using the [evaluation protocol](../evaluation/README.md). Compare differences in eligibility, span, quantity, scope, dates, evidence origin and safety disposition. Record the disputed label, both decisions and rationale against the case ID. The designated adjudicator resolves disagreements with a written reason. Keep unresolved cases out of signed release metrics, report their count separately, and version the adjudicated labels before re-running the evaluation.
