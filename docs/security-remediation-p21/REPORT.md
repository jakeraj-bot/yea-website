# P2.1 — Deployment Safety and Privilege Preservation

Isolated branch from verified `main` `6c5d4fe544c681f663b27c368c7f86f36bfad631`.

This PR is **routine-deploy safety only**. PR #166 and PR #167 were not modified. The temporary integration branch `integration/yea-finance-security-166-167` at `06a609953acc2bb8cbd414101e3402ba4c8f5a3d` remains test-only and was not merged.

No production deploy, Render dashboard change, environment-variable change, or production database access.

## Administrative operations removed from routine deployment

`build.sh` now runs only:

1. `pip install -r requirements.txt`
2. `python manage.py collectstatic --no-input`
3. `python manage.py migrate --no-input`

It no longer runs, even when leftover Render values remain set:

- `bootstrap_portal` (`PORTAL_BOOTSTRAP_ON_DEPLOY=True`)
- `create_portal_admin` (`PORTAL_ADMIN_USERNAME` / `PORTAL_ADMIN_PASSWORD`)
- `create_website_admin` (`WEBSITE_ADMIN_*`)
- `ensure_django_superuser` (previously always ran for `yeaadmin`)

Those leftover flags cannot silently recreate administrators, grant Django `/admin/` flags, reset passwords, reactivate disabled accounts, create placeholder school locations, reseed fee/role/plan/processing defaults, or rewrite email templates during a routine production build.

On the live production site (`SITE_URL` or `ALLOWED_HOSTS` contains `yeanj.org`):

- `bootstrap_portal` refuses unless `--confirm-initial-setup` is passed. `PORTAL_BOOTSTRAP_ON_DEPLOY=True` is not sufficient.
- Request-time `ensure_admin_config_minimal()` is a no-op, so a first page load after deploy cannot recreate intentionally removed optional defaults.
- `create_portal_admin` refuses to create a placeholder `main-location` unit without `--confirm-initial-setup`.

Committed `render.yaml` still lists `PORTAL_BOOTSTRAP_ON_DEPLOY=True` so the leftover blueprint value is documented. **Live Render environment variables were not changed.**

## Initial setup functionality preserved

Separate authorized commands still exist:

```text
python manage.py bootstrap_portal
python manage.py bootstrap_portal --confirm-initial-setup   # required on yeanj.org
python manage.py create_portal_admin --username ... --password ...
python manage.py create_website_admin --username ... --password ... --if-missing
python manage.py ensure_django_superuser --username ... --require-portal-admin
python manage.py seed_portal   # still requires ALLOW_PORTAL_DEMO_SEED; never in build.sh
```

Existing `--if-missing` / disabled-admin protections on those commands remain. This PR does not revoke legitimate access and does not automatically promote accounts during deploy.

## Restricted AI interface

Server-side default-deny is unchanged. Recurring billing preview remains available to the restricted AI Administrative Assistant.

The **Post due charges** form is hidden when `request_is_ai_account` is true. Authorized human administrators still see the existing form. `admin_post_due_plan_charges` still returns 403 for the AI account and does not write ledger rows or advance next charge dates.

Template overlap with PR #166 is adjacent, not the same lines. See integration below.

## Remaining privilege-management dependencies (P3)

Not implemented here:

- Django `/admin/` login still calls `sync_django_backend_access`, which grants `is_staff` / `is_superuser` to an already-authorized portal org admin on login. That is not a deploy path. Changing it without a Super Administrator model would either lock Jakera out of `/admin/` or require an account-conversion migration.
- `is_portal_admin` still treats `role == "Portal admin"` **or** `all_units_access` as organization admin. Treating school-site “all units” as Super Administrator is P3. This PR does not automatically promote from school-site access during deploy; login-time mapping is unchanged.
- There is no separate Super Administrator flag in the schema. Existing Django `is_superuser` values are preserved as-is by routine deploys.

**Do not implement the P3 redesign in this PR.** If login synchronization is to stop granting Django superuser on portal-admin login, that needs an explicit conversion plan, a preserved break-glass administrator, and synthetic tests for every current `is_portal_admin` caller.

## Migration requirements

None. This PR adds no Django migrations. PR #166 and PR #167 also add none.

## Integration with PR #166 and PR #167

Do **not** merge the temporary integration branch. When these three review PRs land, keep the **union** of PostgreSQL CI modules (16):

```text
python manage.py test portal.tests.test_ai_assistant portal.tests.test_portal_security portal.tests.test_p21_deployment_safety portal.tests.test_p2_security_remediation portal.tests.test_ai_rollback_compat portal.tests.test_billing_week_month_readonly portal.tests.test_billing_ops_readonly portal.tests.test_four_cs_agency_billing portal.tests.test_charge_descriptions_and_calendar_weeks portal.tests.test_four_cs_contract_sync portal.tests.test_ledger_description_corrections portal.tests.test_billing_plan_dispatch portal.tests.test_billing_scheduler_safeguards portal.tests.test_billing_rollback_compat portal.tests.test_recurring_billing_preview portal.tests.test_financial_accuracy --verbosity=2 --keepdb
```

| File | This PR | #166 | #167 | Integration |
|---|---|---|---|---|
| `build.sh` | routine-deploy only | no | no | take this PR |
| `portal/deploy_safety.py` | leftover-env ignore + production auto-seed gate | no | preview-mode start guard | keep **both** function sets |
| `portal/apps.py` | no | no | preview assert at startup | take #167 |
| `.github/workflows/ci.yml` | adds `test_p21_deployment_safety` | adds `test_financial_accuracy` | adds `test_p2_security_remediation` | union of all 16 modules |
| `templates/portal/admin/member_billing.html` | hide Post due form for AI | Needs-review / proposed-amount copy | no | keep #166 copy **and** this PR’s `{% if show_post_due_charges %}` wrapper |
| `portal/views.py` | `show_post_due_charges` | no | support-ticket ownership | keep both hunks |
| `portal/tests/test_portal_security.py` | `build.sh` assertions | no | no | take this PR’s assertions |

Application files from #166 (billing preview math) and #167 (S1–S16 authz) do not overlap this PR except as above.

## Security-preserving recovery if PR #166 must be reversed

**Do not restore, copy, or access the production database. Do not perform this rollback unless Jakera authorizes it. This is a plan only.**

Goal: keep P2 (#167) authorization and P2.1 deploy safeguards while removing #166 financial-preview application changes, and **preserve all operational records created after any later deploy**.

1. Leave `yea-db` in place. Do not snapshot-restore over later payments, attendance, enrollment, or support tickets.
2. Do not reverse Django migrations (none of these PRs add them).
3. Revert only #166 application paths on a new isolated branch based on the then-current `main`, while keeping:
   - P2.1 `build.sh`, `deploy_safety.py` leftover-env / auto-seed guards, and `test_p21_deployment_safety`
   - #167 authz, parent ownership, login throttling, and `test_p2_security_remediation`
   - this PR’s AI Post due form wrapper in `member_billing.html`
4. Restore `portal/agency_weeks.py`, `portal/billing_preview.py`, `portal/billing_scheduler.py`, `portal/billing_services.py`, `portal/tests/test_financial_accuracy.py`, `portal/tests/test_recurring_billing_preview.py`, and the #166 preview-copy hunks in `templates/portal/admin/member_billing.html` to pre-#166 versions **except** keep `{% if show_post_due_charges %}`.
5. Keep the PostgreSQL CI union minus `portal.tests.test_financial_accuracy` if that module is removed with #166.
6. Before any release of that reversal, rerun synthetic suites:
   - `portal.tests.test_p21_deployment_safety` (deploy must still be privilege-neutral)
   - `portal.tests.test_p2_security_remediation` (if #167 is present)
   - `portal.tests.test_billing_week_month_readonly` Restricted AI posting denials
   - `portal.tests.test_recurring_billing_preview` at the pre-#166 assertions
   - full sqlite suite and the remaining postgres CI modules
7. Known compatibility: reversing #166 returns 4Cs preview/scholarship display to the pre-#166 behavior. Posted ledger math that already existed on `main` is unchanged by #166 (preview-only). Confirm with synthetic preview vs posting tests before release; do not rewrite live ledger rows.

The temporary integration commit `06a6099` is **not** a recovery vehicle and must not be deployed.

## Tests

Synthetic fixtures only.

```text
python manage.py test portal.tests.test_p21_deployment_safety
python manage.py test portal.tests.test_portal_security
python manage.py test
```
