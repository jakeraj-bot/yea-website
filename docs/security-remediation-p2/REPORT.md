# P2 – Urgent portal authentication and authorization remediation

Isolated development report. Synthetic fixtures only. No production access, merges, or deployments.

Starting `main` SHA (verified): `6c5d4fe544c681f663b27c368c7f86f36bfad631`

Architecture documents were read from PR #165 without merging that branch. PR #166 financial files were not modified.

## Scope

Assigned findings: S1, S2, S4, S7, S8, S9, S16.

Not implemented here: P2.2, P3, P6, P7, P8/P9, P17, paid SMS, portal redesign.

Passing automated tests is not a complete portal security sign-off.

---

## S1 — Support and team communications

**Affected functionality:** Support ticket create/reply and staff/admin team messages.

**Original documented concern:** Unauthenticated POSTs could create tickets and replies. Sender identity and area were taken from the request body (`from_area`, `from_name`, `author`, `portal_area`).

**Existing protections (unchanged):** Support inbox GET listing remains unit-scoped through `get_support_tickets_live()`. Parent Portal family ownership on other parent pages is unchanged. AI write default-deny (PR #162) still blocks the AI service account.

**Newly implemented:**
- Create, reply, and team-message POSTs require a trusted session actor (`admin`, `staff`, or `parent`).
- Author name, role, area, household, and school site come from the signed-in account, not POST fields.
- Parents may only create tickets for their household and reply to their household tickets.
- Parent reply authorization uses the verified household FK as the authority when it is set. A matching `preview_family_slug` cannot grant access to a ticket owned by a different family. Family slugs are unique per school unit, not globally. Historical tickets with a null `family_id` remain accessible only when they originated from Parent Portal, the legacy slug matches the signed-in household, and the ticket’s school site is that household’s unit. The same rule is used for parent listings, individual ticket access, and replies. Ambiguous records (missing slug, staff-originated historical rows, or household/school disagreement) are denied without modifying the ticket.
- Staff may reply only to tickets/threads on accessible school sites. Admins may reply to any ticket.
- Parents cannot send team messages.
- Inactive staff accounts cannot open a staff session for these writes.
- Unauthorized create/reply POSTs leave tickets and messages unchanged.

**Source files:** `portal/views_actions.py`, `portal/staff_auth.py`, `portal/live_services.py`

**Regression tests:** `portal.tests.test_p2_security_remediation.SupportCommunicationTests`

**Compatibility:** Staff still send site-scoped team messages. Admins still reply across sites. Parent household tickets still work.

**Remaining:** Staff/admin inbox GET listing still filters by the current session unit (`get_unit()`), not every accessible unit. Parent listings no longer use the default unit plus slug alone.

---

## S2 — Production preview protection

**Affected functionality:** `PORTAL_PREVIEW_MODE` login bypass.

**Original documented concern:** Preview mode skipped portal authentication. A mis-set production flag would expose staff/admin/parent pages without login.

**Existing protections:** `live_production_site()` already blocked member wipes on yeanj.org. Preview was a separate flag.

**Newly implemented:**
- `portal_preview_mode()` is false whenever `SITE_URL` or `ALLOWED_HOSTS` includes `yeanj.org`, even if the env flag is true.
- Process start raises `ImproperlyConfigured` when preview bypass would run on production (`assert_preview_configuration_safe()` in `PortalConfig.ready()`).
- Isolated local/DEBUG preview and synthetic demonstration still work on non-production hosts.

**Source files:** `portal/parent_auth.py`, `portal/deploy_safety.py`, `portal/apps.py`, `portal/attendance_service.py`

**Regression tests:** `portal.tests.test_p2_security_remediation.PreviewProductionGuardTests`

**Compatibility:** Local design preview is preserved. This does not change live environment variables. A production process with the preview flag set will refuse to start instead of skipping login.

---

## S4 — 4Cs authorization

**Affected functionality:** Agency week received, contract date updates, contract delete (and related 4Cs writes that used login-only checks).

**Original documented concern:** Week POSTs were login-only and selected weeks by global primary key. Billing visibility and school-site access were not required.

**Existing protections:** `staff_billing_forbidden()` already blocked program directors without billing on some billing pages. Admin 4Cs workflows already existed. `agency_week_received` did not use that helper.

**Newly implemented:**
- 4Cs writes require an authenticated staff or admin session.
- Non-admin staff must pass `staff_billing_forbidden` (program director without billing is denied).
- Week and contract records must belong to a profile the actor can access (`staff_can_access_agency_profile`). Staff are limited to the resolved staff unit; admins keep all-school access.
- Unauthenticated and cross-school POSTs leave records unchanged.

**Source files:** `portal/views_actions.py`, `portal/staff_auth.py`

**Regression tests:** `portal.tests.test_p2_security_remediation.FourCsAuthorizationTests`

**Compatibility:** Authorized staff can still mark received weeks at their site. Admins can still edit contract dates. 4Cs calculations, scholarship math, copay policy, and preview logic were not changed. PR #166 billing preview files were not touched.

---

## S7 — Family billing plan authorization

**Affected functionality:** `update_plan`, `update_4cs_plan`, `delete_plan` on `staff_billing_action`.

**Original documented concern:** Viewing billing or posting as staff was enough to save plan changes. `can_edit_family_plans` was not enforced on POST.

**Existing protections:** `billing_permissions_for_staff()` already computed `can_edit_family_plans`. Admin sessions already received full plan permissions. Charge/credit flags were already checked for those actions.

**Newly implemented:**
- Plan save/delete requires `can_edit_family_plans`.
- Session area is taken from the trusted portal session, not POST `portal_area`.
- Viewing a billing page does not grant plan edits.
- Authorized cash/check payment recording is unchanged (no plan-edit flag required).

**Source files:** `portal/views_actions.py`

**Regression tests:** `portal.tests.test_p2_security_remediation.FamilyPlanAuthorizationTests`

**Compatibility:** Portal admin and staff with `can_edit_family_plans` still save plans. Staff without the flag still record cash. No existing account received a new permission.

---

## S8 — Waitlist approval authorization

**Affected functionality:** Staff application review, especially waitlist approve and place-on-waitlist.

**Original documented concern:** Waitlist approve permission existed for `action=approve` but school-site access was not checked. Place-on-waitlist did not require approval permission.

**Existing protections:** `can_approve_enrollment_application()` already distinguished waitlist vs open applications. Admin review remains an admin-authenticated path.

**Newly implemented:**
- Every staff review action requires `staff_can_access_application` (site match via `applications_queryset_for_unit`).
- Approve still requires `can_approve_waitlist` for waitlist rows and `can_approve_applications` for other rows.
- Place-on-waitlist requires `can_approve_applications` or `can_approve_waitlist`.

**Source files:** `portal/views_actions.py`, `portal/staff_auth.py`

**Regression tests:** `portal.tests.test_p2_security_remediation.WaitlistApprovalAuthorizationTests`

**Compatibility:** Authorized staff and admins still approve waitlist applications at assigned schools. Enrollment workflows are unchanged. AI remains default-deny on review POSTs.

---

## S9 — Account balance school-site enforcement

**Affected functionality:** Account Balance “mark paid” POST.

**Original documented concern:** Staff could post a child primary key from another school. Payment authority and assigned-site scope were not applied to the write.

**Existing protections:** Account Balance GET already used `staff_assigned_units` (not PD all-units expansion). `set_account_balance_paid` does not alter ledger amounts.

**Newly implemented:**
- Non-admin staff must pass billing visibility (`staff_billing_forbidden`).
- The child must be in `staff_assigned_units` (home unit plus `accessible_units`).
- Admins may still mark paid across schools.
- Unauthenticated, parent, cross-school, and AI requests do not create paid marks.
- Ledger charges are not deleted or recalculated.

**Source files:** `portal/views_actions.py`, `portal/staff_auth.py`

**Regression tests:** `portal.tests.test_p2_security_remediation.AccountBalanceSchoolScopeTests`

**Compatibility:** Authorized cash/check posting on family billing remains available. Balance formulas and historical transactions are unchanged.

---

## S16 — Login protection

**Affected functionality:** Parent, staff, and admin login; password reset request/confirm.

**Original documented concern:** Strengthen existing throttling (do not assume it is absent). Cover account-level and network-level limits, generic errors, recovery, and shared school NATs. Avoid permanent lockouts and custom cryptography.

**Existing protections (kept and extended):**
- Cache rate limits in `core.spam_protection` already locked by IP (`PORTAL_LOGIN_RATE_LIMIT`, default 8 / 15 minutes).
- Signup, contact, and enrollment submit throttles already existed.
- Django `AuthenticationForm` / session auth; no custom crypto.

**Newly implemented:**
- Username+IP pair limit uses the existing `PORTAL_LOGIN_RATE_LIMIT` (so current lockout tests still apply).
- Account-level limit (`PORTAL_LOGIN_ACCOUNT_RATE_LIMIT`, default same as pair) blocks password spraying across IPs.
- Network IP budget raised to `PORTAL_LOGIN_IP_RATE_LIMIT` default 40 so a shared school NAT is not locked by a few failed usernames.
- Cache keys for account/pair values are hashed.
- Invalid login, inactive, unlinked, and suspended-AI messages are the same generic string.
- Successful login clears account and pair counters (window expiry also clears; no permanent lockout).
- Password reset is limited per IP and per identifier; confirm POSTs are also rate-limited.

**Source files:** `core/spam_protection.py`, `portal/auth_views.py`, `portal/forms.py`, `portal/password_reset_views.py`, `config/settings.py`

**Regression tests:** `portal.tests.test_p2_security_remediation.LoginProtectionTests` and existing `portal.tests.test_portal_security.LoginLockoutTests`

**Compatibility:** Legitimate parent, staff, and admin logins still succeed. Existing IP lockout tests remain valid because the pair limit uses `PORTAL_LOGIN_RATE_LIMIT`. Limits live in Django cache; multi-process production shares them only if the cache backend is shared (existing contact/login throttling already had this property).

---

## Findings already protected by existing code

| Finding | Existing protection |
| --- | --- |
| S16 IP lockout | Already present; this PR adds account-level and a larger shared-IP budget |
| AI default-deny | `AIAssistantGuardMiddleware` / PR #162; this PR does not grant the AI account new writes |
| Parent household ownership | Parent portal already required a linked family for most parent pages |
| Program director billing visibility | `staff_billing_forbidden` already existed; S4/S9 now reuse it on the previously unguarded writes |
| Waitlist vs enrollment approve flags | Helper existed; S8 applies it with site checks |
| Account Balance GET site scope | Assigned-unit scope already existed on the report |

---

## Findings remaining unresolved / later phases

- **P2.2:** Individual charge-type permissions; financial reporting, printing, and export restrictions.
- **P3:** Explicit Super Administrator model; permission-change history; all-school access ≠ Super Admin.
- **P6:** Centralized four-level permission architecture.
- **P7:** Unified internal login and portal redesign.
- **P8/P9:** Task Center and approval engine.
- **P17:** Passkeys, authenticator apps, recovery codes, trusted devices. No paid SMS.
- **S1 GET inbox:** Staff/admin listing still uses the current session unit, not every accessible unit. Parent listings and ticket opens now require household plus school-site ownership, including historical slug matches.
- **Login cache:** Process-local cache does not coordinate across dynos unless a shared cache is configured (pre-existing).
- **Cash payment flag:** Routine cash/check recording is still allowed to staff who can open billing; a dedicated payment-execute permission is a later-phase item (P2.2 / P6 / owner policy).

---

## Test results

Local commands (synthetic data, `PORTAL_PREVIEW_MODE=False`):

```text
python manage.py test portal.tests.test_p2_security_remediation portal.tests.test_portal_security.LoginLockoutTests
python manage.py test  # full sqlite suite
```

PostgreSQL: no local Postgres service was available in this environment. CI `test-postgres` includes `portal.tests.test_p2_security_remediation` (additive module name on the existing job). GitHub Actions results are recorded on the pull request.

P2 module: **66 tests, 66 OK** (57 original, plus 4 household-FK regressions, plus 5 school-site historical regressions). Existing `LoginLockoutTests`: **1 test, 1 OK**. Combined targeted run: **67 tests, 67 OK**. No existing tests were deleted, skipped, or weakened. Security middleware was not disabled.

Latest local full sqlite suite: **1210 tests, 1208 OK, 2 skipped, 0 failed**. The skipped tests are pre-existing PostgreSQL-only rollback-compat checks (`test_ai_rollback_compat`, `test_billing_rollback_compat`) that call `skipTest` on SQLite. They run in CI `test-postgres`.

---

## Independent review follow-up

### 1. GitHub Actions on `496be18258ef48937d8f210675a6ce0cb4c2c975`

Empty documentation retrigger of implementation commit `c0f874d257607f104ae0f7d0baf215f5ed7ba2ca`. All four jobs succeeded.

| Trigger | Job | Conclusion | Run / job |
| --- | --- | --- | --- |
| `push` | `test` (sqlite) | success | [49826341744 / 153522238552](https://github.com/jakeraj-bot/yea-website/actions/runs/49826341744/job/153522238552) |
| `push` | `test-postgres` | success | [49826341744 / 153522238951](https://github.com/jakeraj-bot/yea-website/actions/runs/49826341744/job/153522238951) |
| `pull_request` | `test` (sqlite) | success | [49826358455 / 153522299378](https://github.com/jakeraj-bot/yea-website/actions/runs/49826358455/job/153522299378) |
| `pull_request` | `test-postgres` | success | [49826358455 / 153522298513](https://github.com/jakeraj-bot/yea-website/actions/runs/49826358455/job/153522298513) |

### 2. Previous AI concurrency failure (not weakened)

Failed once on the PR sqlite job for implementation commit `c0f874d`, job [153386209598](https://github.com/jakeraj-bot/yea-website/actions/runs/49784924891/job/153386209598), test `portal.tests.test_ai_assistant.AIAssistantConcurrencyTests.test_simultaneous_submit_respects_open_idempotency`.

**Observed evidence**

- This PR does not modify `portal/tests/test_ai_assistant.py`, `portal/ai_assistant.py`, or `portal/tests/thread_db.py`.
- The assertion was `self.assertTrue(rows)` with `rows=[]`. `rows` is built only from worker return values that are `(request, created)` tuples, so both workers returned a non-tuple (an exception or `None`).
- The test worker already retries `OperationalError` up to eight times (`for _attempt in range(8)` / `except OperationalError`) before returning the last error. `submit_ai_request` separately retries `IntegrityError` eight times.
- The same SHA’s push sqlite job and both postgres jobs passed. Later CI on this branch, including postgres, also passed. Local repeats of that single test passed 3/3.
- The test was not skipped, marked expected-failure, or otherwise weakened. Assertions were left unchanged.

**Not established**

A definitive root cause was not captured in the failing job output. Possible explanations include both workers exhausting the `OperationalError` retries, another exception type taking the worker’s `except Exception` path, or SQLite `TransactionTestCase` thread/connection isolation. Those remain hypotheses. PostgreSQL passing is consistent with a sqlite-concurrency flake, but it does not by itself prove which exception emptied `rows`.

### 3. Parent Portal support-ticket ownership

`_support_ticket_for_actor` previously allowed a parent through if **either** `ticket.family_id` matched **or** `preview_family_slug` matched. A ticket owned by household A with a leftover slug for household B could be opened by parent B. Historical slug matching also ignored school site, and family slugs are unique only within a unit (`unique_together = (unit, slug)`).

Current rule (listings, individual ticket access, and replies):

1. The ticket’s school unit must be the signed-in family’s unit.
2. If `ticket.family_id` is set, only that household may access it, and only on that school site. A leftover slug cannot override the FK. A matching FK on the wrong school is denied.
3. If `ticket.family_id` is null, a parent-originated ticket is accessible only when `preview_family_slug` equals the signed-in family's slug **and** the ticket unit matches that family.
4. Missing FK, blank slug, staff-originated historical rows, or slug-only lookup without a family object deny access. Unauthorized POSTs create no `SupportMessage` and do not rewrite the ticket.

Synthetic cases in `SupportCommunicationTests` include identical `rivera` slugs at School 18 and School 26, correct household and school ownership, conflicting school vs household, missing/ambiguous historical rows, legitimate same-school historical access, and matching list vs reply authorization.

### 4. PR #166 / PR #167 PostgreSQL CI command

Both PRs edit the same `test-postgres` `run:` line in `.github/workflows/ci.yml`. Neither branch was merged, and PR #166 was not modified.

This PR’s command (security addition in **bold**):

```text
python manage.py test portal.tests.test_ai_assistant portal.tests.test_portal_security portal.tests.test_p2_security_remediation portal.tests.test_ai_rollback_compat portal.tests.test_billing_week_month_readonly portal.tests.test_billing_ops_readonly portal.tests.test_four_cs_agency_billing portal.tests.test_charge_descriptions_and_calendar_weeks portal.tests.test_four_cs_contract_sync portal.tests.test_ledger_description_corrections portal.tests.test_billing_plan_dispatch portal.tests.test_billing_scheduler_safeguards portal.tests.test_billing_rollback_compat portal.tests.test_recurring_billing_preview --verbosity=2 --keepdb
```

PR #166’s command adds `portal.tests.test_financial_accuracy` (and also names `portal.tests.test_recurring_billing_preview`, already on main / this branch). It does not include `portal.tests.test_p2_security_remediation`.

**Required union when the branches are integrated** (do not drop either set):

```text
python manage.py test portal.tests.test_ai_assistant portal.tests.test_portal_security portal.tests.test_p2_security_remediation portal.tests.test_ai_rollback_compat portal.tests.test_billing_week_month_readonly portal.tests.test_billing_ops_readonly portal.tests.test_four_cs_agency_billing portal.tests.test_charge_descriptions_and_calendar_weeks portal.tests.test_four_cs_contract_sync portal.tests.test_ledger_description_corrections portal.tests.test_billing_plan_dispatch portal.tests.test_billing_scheduler_safeguards portal.tests.test_billing_rollback_compat portal.tests.test_recurring_billing_preview portal.tests.test_financial_accuracy --verbosity=2 --keepdb
```

`test_financial_accuracy` is not added on this branch because that module exists only on PR #166. Adding the name here would fail CI until #166 lands. A comment in `.github/workflows/ci.yml` records the same union.

---

## Database migrations

None. Permission checks use existing `PortalStaffAccount` flags and session authentication.

Automatic billing remains disabled (`PORTAL_BILLING_SCHEDULER` default off). This PR does not enable it.

---

## PR #165 and PR #166 coordination

- **PR #165:** Documentation and architecture only. Read, not merged. No overlapping application code.
- **PR #166:** Financial accuracy. This PR does not modify `portal/billing_preview.py`, `portal/billing_services.py`, `portal/agency_weeks.py`, `portal/billing_scheduler.py`, financial regression tests, or billing templates.
- **Shared file:** `.github/workflows/ci.yml` — this PR adds `portal.tests.test_p2_security_remediation` to the postgres job module list so P2 authorization tests run on PostgreSQL. PR #166 also edits that same command line to add `portal.tests.test_financial_accuracy`. Keep the union documented in the Independent review follow-up section. Do not drop either module set. This PR does not modify PR #166.

---

## Production confirmation

No pull request was merged. Auto-merge was not enabled. No deployment, production database access, live permission change, live financial change, environment-variable change, staging resume, purchase, live Stripe use, real email send, production audit, or GitHub/Render settings change was performed.
