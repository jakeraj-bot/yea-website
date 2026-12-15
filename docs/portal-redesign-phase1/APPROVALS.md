# Supervisory approvals and permission levels

## Four levels (per action)

1. **No access** — hidden and 403.
2. **View only** — GET/list; no request, no execute.
3. **Request approval** — submit a proposed payload; cannot execute.
4. **Direct authorized action** — execute immediately (still audited).

View does **not** imply request. Request does **not** imply approve. Approve does **not** imply execute for a different action type.

Self-approval is forbidden. Super Administrator may take **direct** action on most operational transactions (still audited) but **cannot** silently grant Super Administrator to others without the protected assignment flow.

**D28:** Sensitive **financial** approvals are **Jakera-only** initially unless she **explicitly** delegates. Delegation is explicit, limited, and audited. Child-safety and legally required reporting stay **direct** (no queue).

## Default approval-required (recommended)

### Financial — request or Super Administrator direct

| Action | Default |
|--------|---------|
| Add manual charge | Request |
| Delete / void / reverse charge | Request; **prefer void/reversal**, not hard delete |
| Change posted amount or historical description | Request |
| Credit / waive | Request |
| Refund | Request — **Jakera-only** until she delegates |
| Delete / reverse / modify **payment** | Request — not Front Desk direct |
| Add/change scholarship or discretionary discount | Request |
| Create/change billing plan or schedule | Request |
| Override tuition calculation | Request + reason |
| Post missed periods (catch-up) | Request unless Super Administrator / explicit catch-up execute |
| Reverse/delete payment | Request |
| Backdate financial transaction | Request |
| **Record cash/check payment** | **Direct** for Front Desk / limited billing with **explicit** `billingPay` (D27, full audit) |

### Attendance / enrollment

Routine check-in, checkout, today’s absence, incident **direct** (never delay child safety or legally required reporting).

Request: delete attendance, correct/backdate historical attendance, delete member, merge families, withdraw, suspend/reactivate.

### Administrative — Super Administrator protected

Site-assignment of **other** staff, organization/financial settings, permission changes, Super Administrator grant/revoke: **not** general employee request queues. Super Administrator (or Jakera-only for Super Administrator flag).

## Workflow

1. Employee submits proposed transaction (validated, **not** executed).
2. Confirmation: pending approval.
3. Approver notification + task (no sensitive mail body).
4. Review impact; comment; request information.
5. Employee responds **on the task**.
6. Approve / deny / return for revision.
7. If approved and eligible: execute **exact** approved payload via allowlisted business service.
8. Both parties notified of outcome.
9. Full conversation + decision + execution history retained.

Statuses: Draft, Submitted, Pending approval, Information requested, Response received, Approved awaiting execution, Executed, Denied, Cancelled, Stale, Execution failed.

**Staff operational tasks** use a different lifecycle (Assigned → … → Completed) documented in [`TASK-CENTER.md`](TASK-CENTER.md). Completing a staff task does **not** execute a refund, plan change, attendance correction, or other sensitive action. If that work is needed, it remains a separate approval-kind task.

## Pre-execution recheck

Immediately before execute, re-verify: current record values vs snapshot_hash, actor still authorized to have requested, approver still authorized, site scope, financial eligibility, duplicates, payload bytes.

Mismatch → **Stale**, no execute, re-review required.

Atomic transaction; `select_for_update` on the task row; idempotency key; `executed_at` set once. An approved task **never** executes twice.

No arbitrary SQL. No unrestricted AI commands. Correction allowlist examples: `refresh_family_balance_cache`, `post_membership_if_missing`, `void_ledger_entry`, `post_check_payment`, `update_plan_schedule` (after migration approval).

## 4Cs / catch-up / duplicates

Historical 4Cs periods: catch-up lists unposted contract weeks in Monday order; selecting week N cannot skip week N−1 for that child/plan.

`last_auto_charge_date == next_charge_date` rows appear as **duplicate-risk** (investigate), not auto-post.

Skipped scheduler stale rows become audit tasks, not charges.

## Permission matrix (excerpt)

| Action | Youth Counselor | Front Desk | Ltd billing | Unit Dir | PD | Super Admin |
|--------|-----------------|------------|-------------|----------|----|-------------|
| View family | — / view if granted | view | view | view | view | view |
| Record cash payment | no | request or direct if granted | **direct** if `billingPay` | per flag | per flag | direct |
| Refund | no | no | no | request | request | direct (audited) |
| Edit plans | no | no | no | request | request | direct |
| Post catch-up | no | no | no | request | request | direct |
| Delete attendance | no | request | no | request | request | direct |
| Today check-in | **direct** | **direct** | no | **direct** | **direct** | direct |
| Change permissions | no | no | no | no | no | protected |
| Grant Super Admin | no | no | no | no | no | Jakera / existing Super Admin only |
| Approve own request | no | no | no | no | no | no (use a second Super Admin or recorded break-glass) |
| My Tasks | own | own | own | own | own | all authorized |
| Assign staff tasks | no | if granted | no | site | if granted | yes |
| Complete routine staff task | own direct if mode allows | own | own | own | own | yes |
| Approve staff-task closure | no | no | no | site if `tasks.manage` | if granted | yes |

If Jakera is the only Super Administrator, her **direct** actions on financial posts are allowed; her **requests** (if she ever submits as request) still cannot be self-approved — she should use direct action instead. Break-glass dual-control for Super Administrator grants remains two-person when a second Super Administrator exists.