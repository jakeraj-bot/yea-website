# Production deploy checklist (yeanj.org)

Do **not** merge PR #162, deploy, run production migrations, or create the production AI account until Jakera explicitly authorizes those steps. Paid staging is not required.

Merging to `main` must be treated as a production deploy. Render is connected to this repo and the partner-staging notes state that Render auto-deploys from `main`. `render.yaml` does not set `autoDeploy: false`. **Unless Jakera confirms Auto-Deploy is off in the Render dashboard, backup and restore verification happen before merge.**

## Who does what

### Jakera — Render / yeanj.org (only Jakera)

Do these in the Render dashboard or on yeanj.org. Cursor cannot do them.

1. Open Render → `yea-website` → Settings and note whether **Auto-Deploy** is on for `main`.
2. Confirm production config (no secret values in chat): `DJANGO_DEBUG=False`, hosts `yeanj.org` / `www.yeanj.org`, leftover `PORTAL_BOOTSTRAP_ON_DEPLOY=True` and leftover `PORTAL_ADMIN_PASSWORD` are **ignored** by routine `build.sh` (P2.1). Do not create admins, grant Django superuser flags, or seed org defaults from deploy. Initial setup is an explicit management command. no `PORTAL_CLEAR_MEMBERS_ON_DEPLOY`.
3. Sign in at `https://www.yeanj.org/portal/admin/login/` with the existing administrator password. Confirm the dashboard opens.
4. **Backup before merge:** Render → `yea-db` → snapshot, or `pg_dump` the External Database URL to an offline file you control.
5. Restore that dump into a **throwaway** database (local or a throwaway Render DB — not yeanj.org). Confirm a known family, payment, enrollment application, and attendance row load.
6. Keep that snapshot until post-deploy smoke tests pass.
7. After you authorize merge (and Render deploys, or you click Manual Deploy if Auto-Deploy is off): watch the `yea-website` deploy logs. `build.sh` runs `migrate --no-input` (0051, 0052, 0053) then gunicorn.
8. Smoke-test: admin, staff, and parent logins; dashboard; one attendance mark; one billing page. Do **not** restore the snapshot over these actions.
9. Only after those checks: Render Shell:

```bash
python manage.py create_ai_assistant --approver <Jakera-portal-admin-username>
```

Password is prompted. Do not put it in env vars.

10. Then: AI 403 on medical / compliance / Stripe CSV; one harmless draft; reject it; Suspend AI assistant now; confirm the AI session is blocked.

### Cursor / GitHub (only after Jakera says yes, and after the backup in steps 4–6)

Do not start these until Jakera authorizes them in this chat.

1. Merge PR #162 into `main` (this is expected to trigger Render if Auto-Deploy is on).
2. Watch GitHub that `main` contains `73ef1a4` plus the follow-up commits on this branch.
3. Do **not** run production migrations from Cursor, create the production AI account, or restore `yea-db`.

## Read-only production configuration

Confirm from the public site and committed files. Do not copy passwords, database URLs, or family records into chat.

| Check | Expected |
|-------|----------|
| Public site | `https://www.yeanj.org` responds; apex `yeanj.org` redirects |
| TLS / CDN | Cloudflare in front of Render gunicorn |
| HSTS | `max-age=31536000; includeSubDomains; preload` |
| Click-jacking | `X-Frame-Options: DENY` |
| MIME sniffing | `X-Content-Type-Options: nosniff` |
| Cookies | CSRF cookie `Secure` on HTTPS |
| `render.yaml` web | Starter, `DJANGO_DEBUG=False`, hosts `yeanj.org` / `www.yeanj.org` |
| `render.yaml` database | `yea-db` basic-256mb, `DATABASE_URL` from the database (value not printed) |
| Auto-deploy | Treat a merge to `main` as a live deploy unless Auto-Deploy is confirmed off |
| Bootstrap | Leftover `PORTAL_BOOTSTRAP_ON_DEPLOY=True` is ignored by `build.sh`. Org defaults are not seeded on routine deploys. |
| Member wipe | **Not** in `build.sh`. Command refuses yeanj.org even with `STAGING_SITE=True` |
| Admin password env | Leftover `PORTAL_ADMIN_*` is ignored by `build.sh`. Explicit `create_portal_admin` is initial setup only. |
| Username migrate | **Not** in `build.sh` |

## Migrations 0051 / 0052 / 0053

- `0051_ai_administrative_assistant` — `is_ai_account` and `ai_suspended` on `PortalStaffAccount` (`NOT NULL`, database default `false`), nullable AI FKs on org settings, new AI request/audit tables
- `0052_ai_assistant_hardening` — `applied_fields` JSON and a partial unique constraint on open AI idempotency keys
- `0053_ai_staff_boolean_db_defaults` — keeps those Boolean database defaults so the **previous** application can still INSERT staff rows without naming the new columns

The previous application version (`main` at `10ab257`) can read and write parent, staff, enrollment, attendance, and billing rows on a database that already has 0051–0053. It ignores the extra AI tables. **Do not reverse** these migrations on a database that has payments, enrollment, attendance, or AI rows.

## Rollback that preserves later legitimate activity

If parents pay, staff take attendance, or enrollment changes **after** the backup:

1. **Disable the AI account first** (if it was created). In the portal: Suspend AI assistant now. That helper sets `ai_suspended`, staff `is_active=False`, and Django `user.is_active=False`. Django's auth backend then returns no user for that id, so an existing AI session becomes anonymous on the next request. Old code does not know the AI role; an unsuspended AI login would open the staff portal as an ordinary staff account.
2. Roll back the **web service** to the previous Render deploy (`10ab257` / pre-AI code).
3. Leave the database in place. Do **not** restore the pre-deploy snapshot over later payments, enrollment, or attendance.
4. Reverse only eligible executed AI enrollment rows if you are still on the new code. Reverse skips fields staff changed later.

A snapshot restore is last resort and would erase legitimate transactions recorded after the backup.

Render Shell, if the suspend button is not available (already on old code):

```python
python manage.py shell
from portal.models import PortalStaffAccount
account = PortalStaffAccount.objects.filter(is_ai_account=True).select_related("user").first()
if account:
    account.ai_suspended = True
    account.is_active = False
    account.save(update_fields=["ai_suspended", "is_active"])
    account.user.is_active = False
    account.user.save(update_fields=["is_active"])
```

On old code the `is_ai_account` column still exists; Django ORM on old code cannot filter it. Use SQL instead:

```sql
UPDATE portal_portalstaffaccount
SET is_active = FALSE, ai_suspended = TRUE
WHERE is_ai_account = TRUE;
UPDATE auth_user SET is_active = FALSE
WHERE id IN (SELECT user_id FROM portal_portalstaffaccount WHERE is_ai_account = TRUE);
```

Prefer disabling **before** rolling back the web service, while the suspend button still exists.

## Local verification already done (no paid services)

Isolated PostgreSQL `yea_rollback`, synthetic seed only:

- Applied 0051, 0052, and 0053, then ran application `10ab257` against that database.
- `sqlmigrate` for 0051 adds `is_ai_account` / `ai_suspended` as `boolean DEFAULT false NOT NULL` and does **not** `DROP DEFAULT`.
- Parent, staff, and admin logins, attendance write, billing charge, and enrollment application write succeeded (16/16).
- Staff INSERT from the old ORM (omitting the new Boolean columns) stored `(false, false)`.
- An unsuspended AI login opened `/portal/staff/dashboard/` on old code; after SQL/`set_ai_assistant_suspended(True)` the Django user is inactive, old `get_staff_account` returns none, and staff login shows invalid credentials.
