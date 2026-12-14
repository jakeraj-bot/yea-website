# Security and authorization (revised D12)

Navigation visibility is never sufficient. The same `effective_permissions` + site scope must wrap page views, querysets, dashboard aggregations, search, `?unit=` selection, financial fields, CSV/print, and GET/POST.

## Class 1 — Required before unified portal implementation

| ID | Issue | Evidence | Remediation |
|----|--------|----------|-------------|
| S1 | Support create/reply and team message send have **no login decorator** | `portal/urls.py` support/messages; `views_actions.py` trusts `from_area` | Require authenticated parent/staff/admin; ignore POST role claims |
| S2 | `PORTAL_PREVIEW_MODE` bypasses all login decorators | `staff_auth.py` | Production env must be `False` (CI already is); refuse unified shell if preview is on |
| S3 | `all_units_access` on Unit Director ⇒ `is_portal_admin` ⇒ Django **superuser** | `is_portal_admin`, `sync_django_backend_access` | Super Administrator is an explicit protected flag; Django admin only for that flag |
| S4 | 4Cs week received / contract date / delete POSTs skip `staff_billing_forbidden` | `views_actions.py` agency week handlers | Same billing visibility as agency pages |

## Class 2 — Safeguards during unified portal implementation

| ID | Issue | Safeguard |
|----|--------|-----------|
| S5 | Admin **session** grants full billing regardless of `can_*` | `effective_permissions` must not use `portal_area=="admin"` except for Super Administrator |
| S6 | Existing users must not gain power | Copy effective flags; do not re-seed templates |
| S7 | `can_edit_family_plans` not enforced on POST | Check on `update_plan` / `delete_plan` |
| S8 | Waitlist action skips `can_approve_waitlist` | Enforce |
| S9 | `account_balance_mark_paid` child PK without unit scope | Filter by assigned units |
| S10 | Two unit scopes (menus vs Account Balance) | Keep financial reports on **assigned** sites unless explicit all-sites financial grant |
| S11 | AI allowlists | Every new unified path added to default-deny lists or it stays 403 |
| S12 | Direct URLs | 403 (not 404 spoofing) when module view is false |
| S13 | Exports | Same permission as on-screen report |
| S14 | Dashboard stats | Same queryset filters as the destination workspace |

## Class 3 — Separate later PRs

- Enforce `charge_type_permissions` JSON.
- Align owed-weeks / 4Cs payout unit scope with Account Balance.
- Support ticket unit from session, not `get_unit()`.
- Harden `staff_can_see_billing` when `account` is None.

## Regression matrix (must pass SQLite + PostgreSQL)

| Case | Expect |
|------|--------|
| Anonymous GET `/portal/admin/families/` | Redirect login |
| Anonymous POST support/messages (after S1) | 403 or login |
| Youth Counselor GET member-billing | 403 if no billing view |
| Youth Counselor GET family billing URL | 403 |
| Limited billing: record payment OK; refund POST 403; plan save 403; post-due 403 |
| Front Desk without export | CSV 403 |
| School 18 staff Account Balance `?unit=school-26` | Ignored; School 18 only |
| Super Administrator All Sites | Org KPIs labeled organization-wide |
| AI GET charge-descriptions / billing-permissions | 403 |
| AI POST post-due / description apply | 403 |
| Parent GET another family’s billing | 404/403 ownership |
| `PORTAL_BILLING_SCHEDULER` unset | No unattended post |
| Preview GET member billing | Ledger row count unchanged |

## Rollback

Feature flag for unified shell. Permission columns additive. Do not drop `portal_auth_area` until M3. No authentication rewrite in Phase 1.
