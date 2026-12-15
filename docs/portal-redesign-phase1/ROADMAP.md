# Dependency-aware implementation roadmap

Small independently reviewable PRs. **No visual theme replacement.** Financial calculation code is owned by a **separate agent** on a branch from `main` — this architecture PR must not collide with that work.

Automatic billing stays disabled. No production migrations from this proposal.

## Sequence

| # | PR theme | Depends on | Primary files / modules |
|---|----------|------------|-------------------------|
| **P1** | Targeted financial accuracy (F-01 preview net; labels for weekly/biweekly/monthly). **Separate agent.** | — | `portal/billing_preview.py`, `portal/billing_services.py` (`_preview_4cs_plan_charge`), tests |
| **P2** | Urgent security: S1 unauthenticated POSTs; S2 production preview-mode guard; S4 4Cs POST billing gate; S7 plan-edit POST; S8 waitlist; S9 Account Balance unit scope | — (parallel with P1) | `portal/urls.py`, `portal/views_actions.py`, `portal/staff_auth.py`, `portal/tests/test_portal_security.py` (new) |
| **P2.2** | **Release prerequisite:** enforce `charge_type_permissions`; financial report/CSV/print site scope | P2 | `views_actions.py`, report views |
| **P3** | S3 Super Administrator explicit flag; stop `all_units_access` → Django superuser; permission-change audit | P2 | `portal/models.py` `PortalStaffAccount`, `staff_auth.py` `sync_django_backend_access`, `management/commands` |
| **P4** | Read-only schedule audit GET + CSV; Task-ready `issue_key`; **no plan writes**; migration assessment report for weekly/biweekly/monthly legacy amounts | P1 (preview net), P2 | `portal/billing_preview.py`, new report view, `agency_weeks.py` (read) |
| **P5** | Confirmed policy **code** behind flags: Thursday weekly default, biweekly `weekly×2` for **new** plans only, monthly last-day of **preceding** month → upcoming month (already in `billing_month_date_for_charge`); Thursday ownership including Dec/Jan; CC WK 17 2026–27 nonbillable; overrides table | P1, P4 assessment | `billing_services.py`, `agency_weeks.py`, calendar — **PR #166 must not collide**; this architecture PR still does not edit those files |
| **P6** | Centralized `effective_permissions` + four action levels (view/request/direct); no extra grants to existing users | P3 | `staff_auth.py`, `PortalStaffAccount` flags, tests |
| **P7** | Unified internal login/shell + Option A+Tasks chrome; URL aliases; session compatibility | P2, P6 | templates `sidebar.html`, `portal/urls.py`, `auth_views.py` |
| **P8** | Task Center foundation: `PortalTask` kinds **staff, audit, approval only**; My Tasks; assign; checklists. **Do not** merge `PortalAIRequest` | P6, P7 | new `portal/tasks_*.py`; leave `ai_assistant.py` identifiers intact |
| **P8b** | Recurring templates, program-calendar occurrences, audit routing rules, escalations, oversight reports | P8 | `portal/task_templates.py`, `PortalAuditRoute`, management command (not billing scheduler) |
| **P9** | Sensitive-action approval integration (financial/attendance/admin defaults) | P8, P6 | `views_actions.py` intercept: request vs execute |
| **P10** | Audit engine command + daily job; duplicate `issue_key`; no billing scheduler | P8, P4 | new `portal/audit_engine.py`, management command |
| **P10b** | Resumable **baseline** historical audit UI (progress, resolution options). **No production run until Jakera authorizes** | P10 | `PortalAuditRun` batches |
| **P11** | Allowlisted correction execution + stale recheck + idempotency on **approval-kind PortalTask** (AI execute path stays on `PortalAIRequest`) | P9, P10 | `portal/task_execute.py`; do not weaken `ai_assistant.py` |
| **P12** | Chronological catch-up UI (post/waive/defer/investigate, 8-period cap, 8-day stale → task) | P5, P9, P1 | member billing templates, `preview_due_plan_charges` |
| **P12b** | Attendance-to-billing reconciliation + scholarship-aware weekly credits | P10, P9, P5 | new recon views; reuse absence-alert seed; **no auto refunds** |
| **P12c** | Manual charge + eligible scholarship atomic form | P9, P2.2 | billing forms; keep proportional post formula |
| **P13** | Dashboard + family workspace consolidation (D3–D7, D15 header balance) | P7 | `templates/portal/admin/*.html`, `family_list.py` labels |
| **P14** | Remaining internal workspaces (reports, programs, comms) | P7, P13 | templates |
| **P15** | Comprehensive permission, approval, financial, operational regression | P11–P14 | `portal/tests/` |
| **P16** | Parent Portal structural redesign — **separate approval** | P15 | `templates/portal/parent/`, keep existing identity |
| **P17** | MFA: WebAuthn + TOTP + recovery + trusted devices | P2 (lockout), P3 | django-otp stack; no custom crypto; no SMS |
| **P18** | Jakera **My AI Assistant** dashboard (deterministic only) + keep PR #162 routes | P8, P10 | new views; **adapter** to Tasks/audit; no paid API |

Charge-type JSON enforcement and financial report unit-scope (**P2.2**) are **release prerequisites** for unified financial access — they must not slip past P7.

Do **not** interfere with PR #166 (financial correction agent).

P2 security that could allow unauthorized financial changes or children’s records **must not wait** until P7.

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

Feature flags per PR. Additive columns. Unified shell flag. Task Center off → PR #162 AI pages still work. My AI Assistant off → Tasks still work. Auditor off → no tasks, no writes. MFA off must not disable production preview-mode guard or S1–S9 fixes.