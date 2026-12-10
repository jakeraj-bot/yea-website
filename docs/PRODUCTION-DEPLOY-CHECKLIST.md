# Production deploy checklist (yeanj.org)

Do **not** merge, deploy, run production migrations, or create the production AI account until Jakera explicitly authorizes those steps. Paid staging is not required; verify on an isolated local PostgreSQL database with synthetic data.

## Read-only production configuration

Confirm from the public site and committed files only. Do not copy passwords, database URLs, or family records into chat.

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
| Bootstrap | `PORTAL_BOOTSTRAP_ON_DEPLOY=True` (org defaults only; `get_or_create`) |
| Member wipe | **Not** in `build.sh`. Command refuses yeanj.org even with `STAGING_SITE=True` |
| Admin password env | If `PORTAL_ADMIN_PASSWORD` is still set, `--if-missing` leaves existing admins unchanged |
| Username migrate | **Not** in `build.sh`. Production requires `--allow-on-production` |
| Django `/admin/` flags | `ensure_django_superuser --require-portal-admin --skip-if-missing` does not set a password and does not reactivate disabled admins |

Render dashboard secret **values** are not listed here.

## Migration compatibility with the previous application

This branch adds:

- `portal/migrations/0051_ai_administrative_assistant.py` — new nullable AI fields on existing rows, plus new `PortalAIRequest` and `PortalAIAuditEvent` tables
- `portal/migrations/0052_ai_assistant_hardening.py` — `applied_fields` JSON (default `[]`) and a partial unique constraint on open AI idempotency keys

Both are additive. The previous application version can keep running against the new tables and columns because it does not read them. **Do not reverse** these migrations on a database that already has AI rows, payments, enrollment, or attendance.

Deploy order: `build.sh` runs `migrate --no-input` before gunicorn starts, so schema is applied, then the new code serves traffic.

## Backup and restore verification (before deploy)

1. Render → `yea-db` → take a snapshot, **or** `pg_dump` the External Database URL to an offline file Jakera controls.
2. Restore that dump into a **throwaway** local or throwaway Render database (not yeanj.org).
3. Confirm a known family, a payment, an enrollment application, and an attendance row load.
4. Keep the snapshot until post-deploy smoke tests pass.

Do not restore over production to “test” the backup.

## Rollback that preserves later legitimate activity

If parents pay, staff take attendance, or enrollment changes **after** the backup:

- Roll back the **web service** to the previous Render deploy (previous code).
- Leave the database in place. Do **not** restore the pre-deploy snapshot over later payments, enrollment, or attendance.
- Suspend the AI account if it exists (`/portal/admin/ai-assistant/` → Suspend AI assistant now).
- Reverse only eligible executed AI enrollment rows from the request screen. Reverse skips fields that staff changed later.

A snapshot restore is last resort and would erase legitimate transactions recorded after the backup unless those tables are dumped separately and merged by a human.

## Post-deploy tests (after Jakera authorizes deploy)

1. Jakera signs in at `/portal/admin/login/` with the existing password.
2. `/portal/admin/` dashboard opens. Existing staff and parent logins still work.
3. Django `/admin/` still opens for the existing portal admin.
4. Create the AI account **only after** those checks, from Render Shell:

```bash
python manage.py create_ai_assistant --approver <Jakera-portal-admin-username>
```

Password is prompted; do not put it in env vars or shell history if avoidable.

5. AI account: 403 on medical, compliance, Stripe CSV, and family profile writes.
6. Submit one harmless draft; Jakera reject; suspend; confirm the AI session is blocked.

## Emergency AI suspension

`/portal/admin/ai-assistant/` → **Suspend AI assistant now**. Existing AI sessions receive 403. New login: “The AI assistant account is suspended.”

## Local verification (no paid services)

Use synthetic data only (`ALLOW_PORTAL_DEMO_SEED` on a local database, never production):

```bash
export DATABASE_URL=postgres://yea:yea@127.0.0.1:5432/yea_verify
export DJANGO_DEBUG=False
export SECURE_SSL_REDIRECT=False
python manage.py test portal.tests.test_ai_assistant portal.tests.test_portal_security
python manage.py test
```
