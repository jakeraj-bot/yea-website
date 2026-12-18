# Unified internal portal (revised D1)

## End state

| Requirement | Design |
|-------------|--------|
| One internal login | New canonical `/portal/login/internal/` **or** reuse staff login as the internal login; admin login URL **redirects** to the same form |
| Shared navigation | One sidebar; items hidden when the effective permission is absent |
| Shared workspaces | Same family, billing, attendance, reports templates |
| Individualized access | Effective permissions = role template snapshot **plus** per-account overrides |
| School sites | Assigned sites only; Super Administrator + explicit all-sites grant may use All Sites |
| Super Administrator | Protected flag, not implied by `all_units_access` |
| No portal switch | Remove “Switch to admin / staff” from the product |
| Parent Portal | Unchanged separate area (`portal_auth_area=parent`) |
| Bookmarks | Every current named URL continues to resolve (redirect if needed) |

## Current architecture (verified)

Session `portal_auth_area` is `admin` | `staff` | `parent`. Decorators require the matching area. **Admin session currently grants full billing and application powers even when the staff row’s `can_*` flags are false** (`billing_permissions_for_staff` / `staff_can_see_billing` when `portal_area=="admin"`).

That is why “shared appearance only” is unsafe: putting a Front Desk user into an admin-looking shell **must not** call those helpers with `portal_area="admin"`.

## Phased migration (safe)

### Phase M0 — Compatibility (no user-visible permission change)

- Keep both login URLs.
- Keep `portal_auth_area` internally.
- Add a unified chrome that still consults **the same** area flags as today.
- Existing portal admins keep today’s powers.
- Existing staff keep today’s staff-row flags.
- **Do not** apply role-template defaults to existing rows.

### Phase M1 — Single login, dual session still set

- One login form authenticates `PortalStaffAccount`.
- On success: set `portal_auth_area` to `admin` **only** if the account is Super Administrator or current `is_portal_admin()` (legacy).
- Everyone else: `staff`.
- Redirect `/portal/admin/` and `/portal/staff/` catch-alls into the unified shell with the same page slugs.
- Remove the switcher **after** Super Administrators can reach Today / create application / medical prints from the unified nav (already proposed).

### Phase M2 — Permission object replaces session elevation

- Introduce `effective_permissions(account)` that **does not** look at session area.
- Super Administrator → full catalog (except AI-only denials never apply to Jakera).
- AI account → existing allowlists; all financial writes false.
- Everyone else → stored flags + site list.
- Replace `portal_area=="admin"` shortcuts in `staff_auth.py` with this object.
- Keep URL names; tests that assert admin-session elevation must be rewritten to Super Administrator accounts.

### Phase M3 — Retire session area for internal users

- `portal_auth_area` remaining values: `internal` | `parent`.
- Old admin/staff URLs 302 to `/portal/app/...` or keep dual paths forever as aliases.
- Rollback: feature flag `PORTAL_UNIFIED_SHELL=0` restores previous templates and area checks from git; no data migration required if flags were additive.

## Rollback

- M0–M1: revert templates; sessions still valid.
- M2: keep new columns nullable; old booleans remain source of truth until cutover.
- Never delete `can_*` columns in the same PR as the shell.

## Existing URLs

Preserve all 252 named routes. Family, billing POST, reports, AI, parent, and Stripe webhooks stay. Implementation adds aliases; it does not remove names from `test_named_url_smoke.py`.
