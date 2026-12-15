# Task and Approval Center

Proposed primary navigation category. **Not implemented in this PR.**

## Purpose

Central workflow among Super Administrators, employees, and **system-generated audit findings**.

Three work types:

1. **System audit tasks** — discrepancies from the audit engine ([`AUDIT-ENGINE.md`](AUDIT-ENGINE.md)).
2. **Employee approval requests** — proposed transactions the actor cannot execute ([`APPROVALS.md`](APPROVALS.md)).
3. **Manually assigned tasks** — operational to-dos (documents, follow-ups, training).

## Reuse PR #162 AI infrastructure (do not duplicate)

Verified in `portal/models.py` / `portal/ai_assistant.py`:

| Building block | Reuse |
|----------------|--------|
| `PortalAIRequest` | Generalize to `PortalTask` (or wrap with `source=ai\|employee\|audit\|manual`) |
| Statuses (draft, pending, approved, executed, failed, cancelled, stale) | Extend with information-requested, response-received, denied, approved-awaiting-execution |
| `proposed_payload` + `original_payload` + `snapshot_hash` | Approval payload integrity |
| `idempotency_key` unique among open rows | Duplicate request prevention |
| `PortalAIAuditEvent` append-only | Generalize to `PortalTaskEvent` |
| Jakera-only `can_approve_ai_requests` | Keep for **AI-sourced** tasks; other approvals use the permission matrix |
| Default-deny AI HTTP allowlists | **Unchanged.** AI must not gain financial execute, account management, or Super Administrator |
| Prohibited AI categories (`payment`, `refund`, `permission`, …) | Remain prohibited for the AI account even inside Tasks |

**Recommendation:** one task table with `source`. AI requests migrate in place (`source=ai`, `public_id` stays `YEA-AI-######`). Employee and audit tasks use `YEA-TSK-######`. Shared execute pipeline with an **allowlist of correction types**. Do not build a second approval product.

The existing AI Assistant screen becomes a Tasks filter “Submitted by AI” (pending Jakera on D18 item 6).

## Visibility

| Actor | Sees |
|-------|------|
| Super Administrator | All authorized org tasks (site filter still available) |
| Delegated approver | Approval queues they are **explicitly** granted |
| Employee | Own submissions, assigned tasks, and those approval queues only |
| AI account | Own AI submissions (read) + new-request form; **no** approve, **no** execute, **no** permission screens |

School-site, family ownership, and financial view flags apply to task lists, detail, attachments, comments, notifications, CSV.

## Navigation (Option A + Tasks)

- Home
- **Tasks** — My tasks, Pending approvals, Audit findings, Assigned, Submitted, Awaiting response, Completed, History
- Members · Operations · Finances · Programs · Communications · Reports · Settings

Unread count on the Tasks bubble. Empty category hidden if the account has no task view permission (AI still sees its own queue).

## Status model

Draft → Submitted → Pending approval → (Information requested ⇄ Response received) → Approved awaiting execution → Executed.

Also: Denied, Cancelled, Stale (payload/record changed), Execution failed.

Approved payloads are **immutable**. Material edits void approval (status Stale) and require re-review.

## Notifications

Use existing portal email / in-app channels. External mail: “You have a Task Center item” + link. **No** child names, balances, or SSNs in email subject/body.

## Data (proposed)

`PortalTask`, `PortalTaskEvent` (append-only), `PortalTaskComment`, `PortalTaskAssignment`, `issue_key` (stable audit fingerprint), `correction_type` (allowlist or blank for investigate-only).

No paid queues. Django management command + existing cron/host schedule, independent of `PORTAL_BILLING_SCHEDULER`.