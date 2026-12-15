# Task and Approval Center

Proposed primary navigation category. **Not implemented in this PR.**

This document includes the original three work types **plus** supplemental staff task management (Jakera, 2026-12-15). Nothing previously approved is removed.

## Purpose

The Task Center serves **administrators and employees**. It is the centralized workflow for:

1. **System audit tasks** — discrepancies from the audit engine ([`AUDIT-ENGINE.md`](AUDIT-ENGINE.md)).
2. **Employee approval requests** — proposed transactions the actor cannot execute ([`APPROVALS.md`](APPROVALS.md)).
3. **Staff operational tasks** — assigned work: corrections, compliance, lesson plans, documentation, inventory, follow-ups.

Keep these kinds **visually and in filters** distinct. Completing a staff task never executes a refund, plan change, or other sensitive action by itself.

**AI submissions are not a Task Center kind.** Jakera’s private assistant is a separate primary nav bubble ([`AI-ASSISTANT.md`](AI-ASSISTANT.md)). Staff never see that workspace. The restricted service account still uses PR #162 `PortalAIRequest` routes.

## Assignment never grants permissions

Assigning a task **does not** grant the assignee view, request, or execute rights on linked records.

If the assignee lacks permission for a linked family, ledger, or document:

- The task still appears on My Tasks with title, instructions, due date, and checklist that do not leak unauthorized fields.
- Linked record panels show “You do not have access to this record. Ask the assigner to share the needed facts in the instructions, or request access separately.”
- Attachments that the assignee cannot legally see are omitted (403), not listed by filename if the name itself is sensitive.
- The assignee cannot open the family workspace, billing, or export from the task.

Deactivation: inactive staff lose My Tasks access; historical rows remain for authorized administrators. Permission changes are re-evaluated on every GET.

## Relationship to PR #162 (adapter, do not merge tables)

The earlier sketch that generalized `PortalAIRequest` → `PortalTask` **kind=ai** is **withdrawn**. Merging would risk weakening default-deny, `public_id`, and prohibited categories.

| Building block | How Tasks reuses it |
|----------------|---------------------|
| `PortalAIRequest` | **Stays.** Jakera-only AI queue. Optional JSON link `related_issue_key` / draft staff task id |
| Employee approvals / audit / staff work | New `PortalTask` (kinds `approval`, `audit`, `staff` only) |
| Payload + snapshot_hash | Approval-kind `PortalTask` **and** unchanged AI requests |
| Idempotency / `issue_key` | Audit + recurring instance keys |
| `PortalAIAuditEvent` | Pattern for `PortalTaskEvent` — **separate** table |
| AI default-deny + prohibited categories | Unchanged. Service account is **not** a staff assignee |

Three products: private AI · audit engine · Task Center. Shared allowlisted services only.

## Administrator capabilities (staff tasks)

Authorized administrators (Super Administrator; others only with **task.assign** / **task.manage** at their sites) may:

- Create tasks; assign to one employee, several employees, a role at a site, a site’s Unit Directors, or themselves.
- Reassign; set priority; due date **and time** (America/New_York).
- Detailed instructions; checklists / subtasks; attachments; links to existing portal records (family, member, application, attendance day, plan) **without expanding the assignee’s permissions**.
- Require completion notes; require evidence (file or structured checklist); require **administrator review before closure**.
- Comment; return a submission for correction; monitor overdue/incomplete; cancel or reopen with audit history.

Role/site assignment expands to **currently eligible** people at create/recurrence time. People who later join the role do not automatically inherit **past** instances. Recurring templates re-resolve assignees when generating the next instance.

## Employee My Tasks

Permission `tasks.view_own`. Employees see only:

- Newly assigned, due today, upcoming, overdue (computed from due datetime; does **not** replace workflow status), in progress, needing a response, submitted awaiting review, returned for correction, completed (own), and **their own approval requests**.

They may: acknowledge, update progress, ask questions, submit completion notes and evidence.

They must not see other people’s tasks, other sites, or unauthorized attachments.

## Staff task lifecycle

Assigned → Acknowledged → In progress → (Blocked | Awaiting information) → Submitted for review → (Returned for correction ⇄ Submitted) → Completed.

Also: Cancelled, Reopened.

`overdue` is a **flag** (`due_at < now` and status not in Completed/Cancelled), not a status.

### Configurable completion

| Mode | Behavior |
|------|----------|
| `employee_direct` | Assignee marks complete (routine: inventory check, acknowledge a memo). |
| `admin_review` | Stays open until an authorized administrator accepts the submission. |
| `audit_verify` | System-generated: on submit, re-run the check; if the discrepancy is gone, allow complete; if it persists, keep open and attach fresh evidence. |

Marking complete **never** bypasses financial / attendance / enrollment / permission approval workflows. If the work *is* a sensitive transaction, the staff task may **link** to an approval request; both rows stay independently auditable.

## Recurring templates

`PortalTaskTemplate`: one-time, daily, weekly, biweekly, monthly, custom RRULE-like fields, or **program-calendar** (e.g. each CC week Thursday 16:00).

Configurable: assignees (people / role / site), deadline offset, checklist, completion mode, admin review.

Examples: lesson-plan submission, attendance review, documentation review, staff compliance, program inventory.

**Duplicate prevention:** `template_id + occurrence_key` unique (occurrence_key = calendar date or CC week number). If an open instance exists for that key, do not create another.

**History:** generated instances store a snapshot of title, checklist, and instructions. Later template edits affect **future** occurrences only.

Materialize the next N days (e.g. 14) via the same host cron as the auditor — not the billing scheduler. No paid queue.

## Automatic audit routing (configurable, not hardcoded)

`PortalAuditRoute`: `check_id` → assignee rule (user, role, site-relative role, Super Administrator).

Proposed **examples** (Jakera can change in Settings):

| Finding | Example route |
|---------|----------------|
| Missing attendance / checkout | Site Unit Director |
| Missing lesson plans | Assigned Youth Counselor |
| Incomplete applications | Front Desk at that site |
| Missing enrollment documents | Site Director or Front Desk |
| Staff compliance | Named compliance administrator |
| Missing tuition charges | Billing clerks with `billingView` at that site |
| Expiring 4Cs | Named 4Cs administrator |
| Financial calculation discrepancy | Super Administrator |
| Security findings | Super Administrator (or named security admin) |

If **no eligible assignee** after applying site + permission filters → Super Administrator only. Never broadcast to unauthorized users.

Same `issue_key` updates the existing open task. If the finding was completed and the discrepancy **returns**, reopen a **new** instance linked to the prior id (history retained).

On `audit_verify` completion, re-run the check; if still failing, return to In progress with a system comment.

## Notifications and escalations

In-app + existing email. External copy: “YEA Task Center: you have an item” + link. **No** child, family, or dollar amounts in subject or body.

Events: new assignment, acknowledgment, upcoming deadline (configurable, default 24h), overdue, new comment, question/response, submission, returned, completion approved, reopened.

Escalation (configurable): e.g. overdue staff task → Site Director after 24h, Super Administrator after 72h. Deduplicate: one reminder per window per task per recipient. Digest option for administrators (daily).

## Administrator oversight

Dashboard/report (task.manage or Super Administrator), site-scoped:

Open by employee, by site, by category/department; overdue; awaiting admin review; awaiting employee response; completed; history; recurring compliance (% of instances completed on time); unresolved audit findings.

Filters, search, authorized CSV (same permission as on-screen). Export still omits records the exporter cannot see.

## Data (proposed, later PRs)

- `PortalTask` — kind, lifecycle, due_at, priority, completion_mode, issue_key, template_id, occurrence_key, linked object, require_notes, require_evidence, require_admin_review
- `PortalTaskAssignee` — user, role snapshot, site
- `PortalTaskChecklistItem`
- `PortalTaskComment`, attachment (stored like existing portal files; permission-checked)
- `PortalTaskEvent` append-only
- `PortalTaskTemplate` + frozen snapshot JSON on each instance
- `PortalAuditRoute`
- `PortalTaskEscalationRule`

## Security (task-specific)

- Assignment ≠ authorization.
- Site + record ACLs on every task query, comment, attachment, notification, export.
- Self-approval of **approval-kind** tasks still forbidden.
- Completion and transaction execution are separate audit streams.
- AI cannot be assigned staff work, cannot see others’ tasks, cannot manage templates/routes.
- Historical events cannot be deleted or edited (same pattern as `PortalAIAuditEvent`).

## Navigation

Tasks → My tasks · Create & assign · Recurring templates · Audit routing · Oversight · Pending approvals · Audit findings · History.

**My AI Assistant** is a **separate** primary bubble (Jakera only), not nested under Tasks.

## Permissions

| Flag | Meaning |
|------|---------|
| `tasks.view_own` | My Tasks |
| `tasks.assign` | Create/assign within authorized sites (does not imply record access expansion) |
| `tasks.manage` | Oversight, templates, routing, cancel/reopen, completion review for the site |
| `tasks.approve_transactions` | Separate — financial/ops approval queues ([`APPROVALS.md`](APPROVALS.md)) |
