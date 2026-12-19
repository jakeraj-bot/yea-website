# System audit engine

Configurable, **read-mostly** checks that open Task Center items. Independent of automatic billing. No paid infrastructure.

## Principles

- Distinguish **confirmed discrepancy** vs **needs investigation**.
- Do **not** treat legitimate exceptions as errors: alternative weekdays with override records, credits, zero-dollar 4Cs copays, suspended families excluded from recurring, intentional extra plans.
- Stable `issue_key` = `check_id + object_type + object_id + period_or_hash`. Re-detecting the same open issue **updates** the existing task (last_seen, evidence) instead of duplicating.
- Incremental: watermark `updated_at` / `id` per check. Full scan only on manual “Run full reconciliation” (Super Administrator).
- Batch + `select_for_update` skip locked + time budget (e.g. 60s per run) so the existing host is enough.
- Writes: task rows and audit events only. **Never** post ledger, change plans, or mark contract weeks from the auditor.
- Failed runs record `PortalAuditRun` status=failed; they do not leave half-open execute payloads.

## Initial comprehensive baseline (D29 — design only)

Jakera wants the **first authorized** audit to cover historical portal records across applicable school sites and programs. **No production execution in this PR.**

Bounded, **resumable** `PortalAuditRun` (watermark per check: last `id` / `updated_at` / site). Classes: attendance, billing, enrollment, scholarships, 4Cs, payments, balances, documents, staff compliance, security, system operations.

UI: progress %, records scanned vs estimated, unresolved periods, failed checks, actionable findings. Pause/resume. Time budget ~60s/batch on existing Render; max 500 new findings per batch; `.iterator()`; skip locked rows.

Each finding: evidence, affected records, rule id, current vs expected, proposed correction **when reliable**. Options: **Approve correction** · **Resolved — no further action** · **Assign to staff** · **Request information** · **Investigate** · **Defer**. Resolution notes required. Complete history retained.

Do not recreate a finding whose `issue_key` was resolved unless **facts or the rule** changed (`supersedes_id`). After baseline: incremental (watermark), event-triggered, and Super Administrator manual runs. **Never** use `PORTAL_BILLING_SCHEDULER`.

## Frequencies

| Class | When |
|-------|------|
| Event-triggered | After plan save, ledger insert, 4Cs auth save, attendance checkout, permission change (cheap, targeted) |
| Daily integrity | Overnight: stale schedules, missing checkout yesterday, expired auth, failed jobs |
| Weekly broader | Family ledger vs displayed balance sample, membership fee gaps, scholarship vs plan |
| Manual | Super Administrator “Run schedule audit / Run financial integrity” |

Schedule audit findings (D13) feed the **same** Task Center via `issue_key`; the report page remains GET-only.

## Automatic assignment (configurable)

Administrators configure `PortalAuditRoute` per check (person, role, site-relative role). Examples are in [`TASK-CENTER.md`](TASK-CENTER.md) — **not hardcoded**.

Resolution order: matching route whose assignee still has the **minimum view permission** for that finding’s site → else Super Administrator. Never assign to someone who cannot be shown the underlying record class (e.g. do not route financial calculation findings to Youth Counselors).

If the routed person lacks record-level access, they receive a task **without** the restricted fields (same rule as staff assignment). Prefer routing to someone who already has the permission.

Duplicate `issue_key` updates the open task (assignee unchanged unless the route was edited and the old assignee is ineligible). Recurrence after completion opens a new instance with `supersedes_id`.

## Financial checks (proposed)

| ID | Finding | Confirmed vs investigate | Suggested correction allowlist |
|----|---------|--------------------------|--------------------------------|
| A-FIN-STALE | `next_charge_date` > 8 days overdue; scheduler would skip | Confirmed stale | None — investigation + optional catch-up request |
| A-FIN-DUP | `last_auto_charge_date == next_charge_date` or duplicate ledger hash | Investigate (ledger may have been deleted) | None |
| A-FIN-SCHED | 4Cs weekly next date not Thursday; monthly not month-end (after policy migration) | Investigate until override exists | `set_plan_schedule` only after approved migration |
| A-FIN-NOPLAN | Active enrolled child without primary plan | Investigate | None |
| A-FIN-NOEXTRA | Before-care enrolled, no additional plan | Investigate | None |
| A-FIN-MEM | Approved child missing membership fee with no waive | Investigate | `post_membership_if_missing` |
| A-FIN-SCHOL | Posted 4Cs/private scholarship vs `parent_copay_after_scholarship` | Confirmed when formula mismatches **and** no override | Preview-only until F-01 agent ships; then `post_scholarship_adjustment` |
| A-FIN-4CS | Expired/missing covering auth with auto_charge still on | Confirmed | None (ops must attach auth) |
| A-FIN-SUSP | Suspended/withdrawn/inactive still receiving recurring eligibility | Confirmed | `clear_recurring_eligibility` |
| A-FIN-BAL | Cached `PortalFamily.balance` ≠ household ledger | Confirmed | `refresh_family_balance_cache` |
| A-FIN-PAY | Stripe payment without ledger (where webhook evidence exists) | Investigate | None |
| A-FIN-JOB | Failed billing command / lock leftover | Confirmed | None |

Attendance-to-billing checks: [`ATTENDANCE-RECONCILIATION.md`](ATTENDANCE-RECONCILIATION.md) (`A-ATT-*`). They feed this engine with the same `issue_key` rules.

F-01 preview net remains a **code fix** for the separate financial agent (PR #166), not a per-family task flood.

## Operational / security checks

Missing checkout; duplicate attendance same day; enrollment vs unit mismatch; missing/expired required documents; staff compliance due; missing lesson plans; incomplete applications.

Permission grant of Super Administrator or `all_units_access`; repeated 403s from one account; failed mail; failed background jobs. Security findings route only to Super Administrator or a named security administrator.

On `audit_verify` staff-task submit, the engine re-runs the originating check. If the discrepancy is gone, the task may close. If it persists, the task stays open with a system comment. This still does not post ledger, plans, or attendance.

## Duplicate prevention

Open task with same `issue_key` → update `last_seen_at`, refresh evidence JSON, bump notification only if severity increased or idle > N days.

Resolved/denied keys may reopen if the discrepancy **returns** after a cooldown (e.g. 7 days) with a new task linked to the prior id.

## Resource limits

- Per-check queryset `.iterator()` + unit filter.
- Max 500 new tasks per run.
- No N+1 billing previews on every family; reuse `preview_due_plan_charges` in batches of plans already due.
- Never enable `PORTAL_BILLING_SCHEDULER` to “help” the auditor.