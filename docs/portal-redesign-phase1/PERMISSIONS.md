# Granular account and permission management

## Current model (verified)

Permissions live on **`PortalStaffAccount`**, not on `PortalStaffRole` (roles are a name catalog). Invite copies `PortalBillingDefaultRule` for that role name; later default-rule edits **do not** update existing people.

| Flag | Typical gate today |
|------|--------------------|
| `all_units_access` | All sites in menus; also makes `is_portal_admin` true except Program director / Front desk |
| `accessible_units` + `unit` | Assigned sites; Account Balance uses **only** these |
| `can_see_billing` | Program director billing visibility (plus org toggle) |
| `can_add_charge` / `can_delete_charge` / `can_add_credit` | Ledger mutations (delete not applied to offline payments) |
| `can_edit_family_plans` | **UI only** — `staff_billing_action` does not enforce it |
| `can_approve_applications` / `can_approve_waitlist` / `can_edit_applications` | Applications (waitlist action not fully checked) |
| `can_delete_attendance` | Delete attendance marks |
| `charge_type_permissions` JSON | Saved; **not enforced** |
| `is_ai_account` / `ai_suspended` | Dedicated AI assistant |

**Gaps vs Jakera’s example:** there is no “view balances + record payment” without also reaching plan edit / refund (refunds are admin-session-only; payments are “can reach billing”).

Admin session = `ADMIN_BILLING_PERMISSIONS` (add/delete charge, credit, edit plans).

Django `/admin/` superuser is granted to portal-admin-shaped accounts via `sync_django_backend_access`.

## Proposed model

### Super Administrator (protected) — confirmed D14

- Explicit `is_super_administrator` (or equivalent), **not** inferred from `all_units_access`.
- School-site (All Sites) and Super Administrator are **independent**.
- Only an existing Super Administrator can grant or revoke it (bootstrap: Jakera).
- Cannot be assigned by a custom role template.
- Audit log on every change.
- AI account can never receive it.

Action levels (view / request / direct) and the Task Center are specified in [`APPROVALS.md`](APPROVALS.md) and [`TASK-CENTER.md`](TASK-CENTER.md).

### Role templates (starting points, not cages)

| Template | Intent (starting flags — customizable) |
|----------|----------------------------------------|
| Super Administrator | All modules (protected) |
| Program Director | Org/program ops, multi-site view, billing **view** optional |
| Unit Director | One or more assigned sites, attendance, families, limited billing |
| Front Desk | Applications, attendance, communications; billing view optional |
| Youth Counselor | Attendance, groups, incidents; no financial writes |
| Billing clerk (custom) | View balances, record payments; **no** refunds, plan edits, recurring post |
| AI Administrative Assistant | System template, not editable into a human role |

Changing a template never silently rewrites existing accounts. An “Apply template” action is explicit, previewed, and logged.

### Module and action catalog (proposed)

Each module has view + actions. Sensitive financial and account-management actions are separate.

| Module | View | Actions |
|--------|------|---------|
| Dashboard | scoped KPIs | — |
| Members / families | list + profile | edit household, notes |
| Attendance | roster | check in/out, absent, **delete** |
| Applications | list | edit, approve, waitlist, create |
| Billing ledger | balances, ledger | record payment, add charge, credit |
| Billing sensitive | — | refund, waive, edit plans, post recurring, bulk post, charge-description apply |
| 4Cs | roster | contract weeks, mark received |
| Programs / calendar / groups | view | edit |
| Communications | inbox | send |
| Reports | view | **export / print** |
| Settings | — | units, fees, scholarships |
| Accounts | staff list | invite, edit permissions, assign sites |
| AI assistant | queue (service account) | approve (Jakera only) |
| My AI Assistant | Jakera human account only | never granted via template |
| Tasks | My Tasks (`tasks.view_own`) | assign (`tasks.assign`), manage/review (`tasks.manage`), approve transactions (`tasks.approve_transactions`, separate) |

**Read-only** is `view` without mutating actions.

### School sites

- Home site + additional assigned sites.
- Super Administrator: All Sites.
- Program Director: all real sites **only if** an explicit all-sites grant is set (today PD gets all sites automatically in `staff_accessible_units` — **do not expand this during migration**; copy current effective set per user).
- Account Balance and other **financial** reports use assigned sites unless the user has an explicit all-sites financial grant.
- Site selector lists only authorized sites. Unauthorized `?unit=` is ignored.

### Effective permission preview

Before save, show: modules visible, actions allowed, sites, financial sensitive actions, “this person can / cannot open this URL.”

### History

Every permission or site change writes `PortalActivityEvent` (or a dedicated permission audit table): actor, before JSON, after JSON, timestamp. Super Administrator grants are highlighted.

### Privilege escalation controls

- Cannot grant Super Administrator without already being one.
- Cannot grant a permission you do not hold (except Super Administrator).
- AI cannot edit permissions (already write-blocked).
- Existing users: migration job copies current **effective** flags; default templates are not applied.

### AI

Keep middleware default-deny, page allowlists, all billing writes false, Jakera-only approval. Unified shell still hides Settings / permission management / charge descriptions / billing permissions. **My AI Assistant** is never granted by a role template.

### Task assignment vs access

Assigning a task does **not** grant family, billing, or document permissions. Linked records that the assignee cannot view stay hidden; the task still appears with non-sensitive instructions. Deactivated accounts lose My Tasks immediately; administrators with `tasks.manage` retain history for authorized sites.

## Wireframes

See `wireframes/index.html` screens: account create, edit, templates, individual flags, sites, effective preview, and role dashboards.
