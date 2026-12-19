# Security architecture (expanded D12 / D22)

Navigation visibility is never sufficient. Automated tests passing is **not** a claim of complete security.

Class 1 issues that enable unauthorized finance or children’s records **must be remediated before unified portal release** (roadmap P2).

## Existing weaknesses — priority PRs

| ID | Issue | Class | PR |
|----|--------|-------|-----|
| S1 | Support create/reply and team message send **unauthenticated**; POST trusts `from_area` | **1 — before unify** | P2 |
| S2 | `PORTAL_PREVIEW_MODE` bypasses login | **1** | P2 (fail closed in production) |
| S3 | `all_units_access` ⇒ `is_portal_admin` ⇒ Django superuser | **1** | P3 |
| S4 | Some 4Cs week POSTs skip billing visibility | **1** | P2 |
| S5 | Admin **session** grants full billing ignoring `can_*` | **2 — during unify** | P6–P7 |
| S6 | Migration must not grant extra power | **2** | P6 |
| S7 | `can_edit_family_plans` not enforced on POST | **1** (financial) | P2 |
| S8 | Waitlist skips `can_approve_waitlist` | **1** | P2 |
| S9 | Account Balance mark-paid child PK without unit | **1** (cross-school) | P2 |
| S10 | Two unit scopes | **2** | P6 |
| S11 | AI allowlists on every new path | **2** | P7–P8 |
| S12–S14 | Direct URL, export, dashboard queryset | **2** | P6–P7 |
| S15 | `charge_type_permissions` JSON unused | **1 — unified finance release** | P2.2 before financial unify |
| S12b | Financial report / CSV / print **site scope** | **1 — unified finance release** | P2.2 |
| S16 | **No login rate limiting** found in portal auth | **1** (auth) | P2 |
| S17 | Privileged MFA not present | **1 — privileged release** | P17 (design [`MFA.md`](MFA.md)) |
| S18 | Approval self-approval / payload swap | **2** | P8–P9 |
| S19 | Task assignment must not grant record access; deactivated staff; append-only history | **2** | P8 |

## Authentication and sessions

- Keep Django session auth; rotate session on login; `SESSION_COOKIE_SECURE` / `HttpOnly` / `SameSite` in production.
- Distinct parent vs internal cookies already via `portal_auth_area`; unify internal to `internal` only after P7.
- Login: lockout after N failures per username+IP (cache-based; no paid WAF required). Do not reveal whether the username exists.
- Password reset: existing parent timed tokens; staff reset equally time-limited, single use, no token in logs.
- MFA: passkeys/WebAuthn **and** TOTP **and** recovery codes ([`MFA.md`](MFA.md)). Trusted devices 30 days. No SMS purchase. Email OTP is not an enrolled method. Rollback flags must not re-open S1–S9, S15, or preview-mode bypass.
- Production: refuse start if `PORTAL_PREVIEW_MODE` or `DEBUG` with preview bypass.

## Authorization

- Page, GET, POST, queryset, `?unit=`, dashboard aggregates, CSV/print, Task Center, notifications.
- Four levels: none / view / request / direct ([`APPROVALS.md`](APPROVALS.md)).
- School-site isolation on every family/child/ledger/task query (`staff_assigned_units` for finance).
- Parent family ownership unchanged (404/403 other households).
- CSRF: Django middleware on all cookie POSTs; no CSRF-exempt financial views.
- Privilege escalation: cannot grant a permission you do not hold; cannot grant Super Administrator without already being one; AI cannot edit permissions.

## Approvals and tasks

- Self-approval blocked.
- Payload + `snapshot_hash` immutable after approve.
- Execute once; stale if records moved.
- Notifications omit sensitive fields.
- AI default-deny + prohibited categories remain. Task Center must not punch holes in AI allowlists. Jakera’s **My AI Assistant** is 403 for everyone else, including the service account.
- Task instructions, attachments, comments, and notifications must not leak unauthorized child, family, or financial fields (S19).

## Audit history

Pattern: `PortalAIAuditEvent` — no UPDATE/DELETE on queryset, no `save()` if `pk` set.

Extend to permission changes, financial executes, task decisions. Retention: keep financial/permission events; authorized Super Administrator (and legal hold) read access; AI cannot read permission audit.

## Regression (positive / negative)

Every important boundary needs both.

| Boundary | Positive | Negative |
|----------|----------|----------|
| Anonymous support POST | — | 403/login after P2 |
| Youth Counselor billing URL | — | 403 GET and POST |
| Ltd billing payment | cash POST 200 | refund POST 403; plan save 403 |
| Request-only charge | creates pending task, ledger unchanged | second execute 403 |
| Approver | approve then one ledger line | requester cannot approve self |
| Stale payload | amount changed on family → status stale, no post | — |
| Site 18 staff | family 18 visible | `?unit=26` ignored; family 26 403 |
| Super Admin All Sites | org KPIs | — |
| AI | allowlisted GET | charge-descriptions 403; post-due 403; approve 403 |
| Parent | own billing | other family 404 |
| Preview GET billing | ledger count unchanged | — |
| Catch-up select week 2 only | rejected if week 1 unposted | — |
| Duplicate issue_key | one open task | second run updates same row |
| Task assigned without family view | My Tasks shows instructions only | family URL 403; attachment 403 |
| Role-based assign | only current eligible staff | later hires do not get old instances |
| Complete staff task | does not post refund/plan | approval-kind still required |
| Deactivated assignee | My Tasks 403 | admin history retained |
| Preview mode production | process refuses | — |
| Rate limit | 5th login failure delayed | — |
| Charge-type POST | allowed type 200 | disallowed type 403 even if `can_add_charge` |
| Financial CSV | site 18 rows only | other-site family absent |
| Jakera AI dashboard | 200 for `ai_approver` | staff / `yea-ai` 403 |
| MFA trusted device | skip MFA within 30d | shared kiosk cannot persist; revoke forces MFA |
| Absence credit | $50 net on $70−$20 scholarship | $70 net credit forbidden |

SQLite + PostgreSQL CI for each of the above in the PR that introduces the behavior.

## Independently reviewable security PRs

1. P2: S1, S2, S4, S7, S8, S9, S16 login throttle.
2. P3: Super Administrator flag (S3).
3. P6: effective_permissions (S5, S6, S10, S12–S14).
4. P8–P9: task/approval integrity.
5. P2.2: S15 charge-type enforcement + financial report/export unit scope (**release prerequisite** for unified financial access).
6. P17: MFA (S17) — cannot ship privileged unify without it.
7. Compatibility/rollback flags must be tested so they **cannot** reintroduce S1–S9 or preview bypass.

Passing CI is **not** a security sign-off.
