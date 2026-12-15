# Dependency-aware implementation roadmap

Small independently reviewable PRs. **No visual theme replacement.** Financial calculation code is owned by a **separate agent** on a branch from `main` — this architecture PR must not collide with that work.

Automatic billing stays disabled. No production migrations from this proposal.

## Sequence

| # | PR theme | Depends on | Primary files / modules |
|---|----------|------------|-------------------------|
| **P1** | Targeted financial accuracy (F-01 preview net; labels for weekly/biweekly/monthly). **Separate agent.** | — | `portal/billing_preview.py`, `portal/billing_services.py` (`_preview_4cs_plan_charge`), tests |
| **P2** | Urgent security: S1 unauthenticated POSTs; S2 production preview-mode guard; S4 4Cs POST billing gate; S7 plan-edit POST; S8 waitlist; S9 Account Balance unit scope | — (parallel with P1) | `portal/urls.py`, `portal/views_actions.py`, `portal/staff_auth.py`, `portal/tests/test_portal_security.py` (new) |
| **P3** | S3 Super Administrator explicit flag; stop `all_units_access` → Django superuser; permission-change audit | P2 | `portal/models.py` `PortalStaffAccount`, `staff_auth.py` `sync_django_backend_access`, `management/commands` |
| **P4** | Read-only schedule audit GET + CSV; Task-ready `issue_key`; **no plan writes**; migration assessment report for weekly/biweekly/monthly legacy amounts | P1 (preview net), P2 | `portal/billing_preview.py`, new report view, `agency_weeks.py` (read) |
| **P5** | Confirmed policy **code** behind flags: Thursday weekly default, biweekly `weekly×2` for **new** plans only, monthly last-day default + Thursday ownership; overrides table | P1, P4 assessment, **Jakera answers remaining monthly-cover question** | `billing_services.py`, `agency_weeks.py`, plan forms — **after** owner confirms last-day month coverage |
| **P6** | Centralized `effective_permissions` + four action levels (view/request/direct); no extra grants to existing users | P3 | `staff_auth.py`, `PortalStaffAccount` flags, tests |
| **P7** | Unified internal login/shell + Option A+Tasks chrome; URL aliases; session compatibility | P2, P6 | templates `sidebar.html`, `portal/urls.py`, `auth_views.py` |
| **P8** | Task Center foundation: `PortalTask` kinds (staff, audit, approval, AI); My Tasks; assign one/many/role/site; checklists; due dates; comments; AI source preserved | P6, P7 | `models.py`, `ai_assistant.py`, `views_ai.py`, new `portal/tasks_*.py` |
| **P8b** | Recurring templates, program-calendar occurrences, audit routing rules, escalations, oversight reports | P8 | `portal/task_templates.py`, `PortalAuditRoute`, management command (not billing scheduler) |
| **P9** | Sensitive-action approval integration (financial/attendance/admin defaults) | P8, P6 | `views_actions.py` intercept: request vs execute |
| **P10** | Audit engine command + daily job; duplicate `issue_key`; no billing scheduler | P8, P4 | new `portal/audit_engine.py`, management command |
| **P11** | Allowlisted correction execution + stale recheck + idempotency | P9, P10 | `ai_assistant.py` execute path generalized |
| **P12** | Selective catch-up UI (period picker, 8-period cap, 8-day stale → task) | P5, P9, P1 | member billing templates, `preview_due_plan_charges` |
| **P13** | Dashboard + family workspace consolidation (D3–D7, D15 header balance) | P7 | `templates/portal/admin/*.html`, `family_list.py` labels |
| **P14** | Remaining internal workspaces (reports, programs, comms) | P7, P13 | templates |
| **P15** | Comprehensive permission, approval, financial, operational regression | P11–P14 | `portal/tests/` |
| **P16** | Parent Portal structural redesign — **separate approval** | P15 | `templates/portal/parent/`, keep existing identity |

P2 security that could allow unauthorized financial changes or children’s records **must not wait** until P7.

Charge-type JSON enforcement and report unit-scope alignment stay available as extra PRs after P2 if they slip.

## Database / migrations (later PRs, not this one)

- `PortalStaffAccount.is_super_administrator` (bool, default false; backfill Jakera only).
- Permission level JSON or columns per action (`none|view|request|direct`).
- `PortalTask` (kind, lifecycle, due_at, completion_mode, issue_key, template/occurrence keys).
- `PortalTaskAssignee`, `PortalTaskChecklistItem`, `PortalTaskTemplate`, `PortalAuditRoute`, `PortalTaskEscalationRule`.
- `PortalTaskEvent` append-only (pattern from `PortalAIAuditEvent`).
- `PortalBillingOverride` (plan, field, amount, reason, approved_by, at).
- `PortalAuditRun` (check, started, finished, counts, error).
- Do **not** rewrite stored biweekly amounts in the same migration as the new calculator.

## Rollback

Feature flags per PR. Additive columns. Unified shell flag. Task Center off → AI assistant page still works. Auditor off → no tasks, no writes.