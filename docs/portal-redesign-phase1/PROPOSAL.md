# YEA Comprehensive Portal Redesign — Phase 1 Proposal

> **Revised 2026-12-14.** Jakera’s updated D1 (unified portal), permissions, navigation A/B/C, financial accuracy, and theme previews are in [`REVISION.md`](REVISION.md). This file remains the as-is audit from the first submission.


**For:** Jakera and ChatGPT  
**Organization:** Youth Education Academy  
**Repository:** `jakeraj-bot/yea-website`  
**Branch:** `cursor/portal-redesign-phase1-c466`  
**Verified base:** `6c5d4fe544c681f663b27c368c7f86f36bfad631` (`main`, merge of PR #164)  
**Also preserved:** PR #162 (AI Administrative Assistant), PR #163 (billing week/month read-only + scheduler safeguards)

This document is an audit and architecture proposal. **It does not implement the redesign.** Distinctions:

- **Verified** — observed in this commit’s code, templates, tests, or merged PR text.
- **Proposed** — recommended for a later implementation phase after approval.
- **Uncertain** — cannot be confirmed without production data or a live environment (called out explicitly).

---

## How to use this package

1. This proposal (required deliverables 1–15).
2. Interactive wireframes: `docs/portal-redesign-phase1/wireframes/index.html` (synthetic names only).
3. URL inventory: `docs/portal-redesign-phase1/inventory/named-urls.tsv` (252 named patterns).

Wireframe names (Rivera, Patel, Chen, Brooks, Alvarez) and dollar amounts are invented. Production family, child, staff, and financial records were not accessed.

---

## 0. Scope and restrictions honored

Phase 1 work on this branch is limited to documentation and synthetic mockups.

Not done (and must not be done until a later approved phase):

- Full redesign of Django templates, CSS, or navigation
- Merge or deploy
- Access to production family records
- Posting charges or changing balances
- Enabling `PORTAL_BILLING_SCHEDULER`
- Modifying historical ledger descriptions
- Production migrations
- Late fees
- Deferred email-system improvements
- Resuming the suspended staging service
- Paid infrastructure
- Careers Portal, Management Portal, Training Academy
- Recruitment accounts or applicant records

---

## 1. Complete existing functionality inventory

**Verified** from `portal/urls.py`, view modules, `templates/portal/`, `portal/models.py`, `portal/staff_auth.py`, `portal/unit_visibility.py`, `portal/ai_assistant.py`, billing modules, and `portal/tests/test_named_url_smoke.py`.

### 1.1 Scale (this commit)

| Item | Count |
|------|------:|
| Named URL patterns | 252 |
| HTML templates under `templates/portal/` | 193 |
| Portal test modules | 91 |
| Model classes in `portal/models.py` | 60 |
| Admin catch-all page slugs | 34 |
| Staff catch-all page slugs | 16 |
| Parent page slugs | 16 |

Mount: `/portal/` via `config/urls.py`.

### 1.2 Auth model (verified)

Session key `portal_auth_area` is `parent` | `staff` | `admin` (`portal/staff_auth.py`). One Django user can hold a `PortalStaffAccount` and still must be in the matching area. `PORTAL_PREVIEW_MODE` bypasses auth on decorators.

Roles on `PortalStaffAccount`:

- Portal admin
- Program director
- Unit director
- Front desk staff / Front desk
- Unit staff
- AI Administrative Assistant (`is_ai_account`)

Portal admin ≈ role `Portal admin` or `all_units_access`, excluding Program director, Front desk, and AI accounts.

### 1.3 Parent Portal (verified)

Login `/portal/login/`. Pages via `parent_page`: dashboard, profile, emergency-contacts, applications, application, policies, billing, receipts, drop-in, drop-off (conditional), field-trips, account, tax-statements, support, contact-us, help.

Also: Stripe checkout/complete/success, card setup, profile photo, policy sign, field-trip sign/pay, drop-in/drop-off book, prints, PWA manifest + service worker, language switch.

Ownership: `PortalParentAccount` tied to one `PortalFamily`. Admins may open **Parent view** / **practice parent** without parent credentials.

### 1.4 Staff Portal pages (verified)

Catch-all `staff/<page>/`: dashboard (Today), programs, attendance, applications, waitlist, create-application, families, member-policies, agency, reports, drop-off-pickup, messages, incidents, support, emails-sent, member-billing.

Dedicated routes: family hub (profile, pickup, attendance, incidents, billing, plans, 4Cs, applications, policies, email, notes), application review/print, program roster, activity calendar, groups, outside programs, 20+ reports/exports, attendance POST, agency member add/edit.

### 1.5 Administrator Portal pages (verified)

Catch-all `admin/<page>/`: dashboard, units, programs, staff, families, applications, waitlist, agencies, fees, member-billing, charge-descriptions, billing-settings, billing-permissions, email-settings, scholarships, discounts, collections, member-policies, field-trips, drop-off, drop-off-pickup, attendance, checkin-settings, program-calendar, reports, messages, communications, parent-emails, emails-sent, lesson-planner, staff-compliance, licensing, support, activity.

Dedicated: AI assistant queue, family hub (same staff templates + Parent view + refund + merge/suspend), member-ops, parent preview/practice parent, org reports, data reports (`ADMIN_DATA_REPORTS`), calendar/groups/outside programs.

### 1.6 Family hub (verified)

Shared templates under `templates/portal/staff/family_*.html`. Tabs in `templates/portal/includes/family_account_tabs.html`:

| Tab | Staff | Admin |
|-----|-------|-------|
| Profile | Yes | Yes |
| Pickup | Yes | Yes |
| Attendance | Yes | Yes |
| Incidents | Yes | Yes |
| Billing / Plans / 4Cs | If `can_see_billing` | Always |
| Applications, Policies, Email parent, Notes | Yes | Yes |
| Parent view | No | Yes |
| Refund | No | Admin URL |
| Merge / suspend | No | Admin-only UI |

### 1.7 Billing (verified; PRs #163 and #164)

Modules: `billing_services.py`, `billing_preview.py`, `billing_scheduler.py`, `agency_weeks.py`, `ledger_description_corrections.py`, `withdrawal_services.py`.

Surfaces:

- Admin Member billing: scheduler status, recurring preview (`?recurring=1` / filters), exceptions (`?exceptions=1`), manual bulk charges, scheduled plans, billing-run history, recent ledger
- Staff Member billing: shallow launcher into family billing
- Family billing + plans + 4Cs tabs
- Charge description correction (amount-safe)
- POST: bulk post, post due plan charges, staff billing actions, waive charge

Read-only vs write (verified):

| Path | Mutates ledger? |
|------|-----------------|
| GET member billing / preview / exceptions | No |
| `preview_scheduled_billing` / `BillingPreview` | No (in-memory) |
| `execute_scheduled_billing` (admin / command / scheduler) | Yes |
| Plan save when due | Yes (existing) |
| Charge description apply | Descriptions only; not amounts/dates/balances |

Cadences: weekly, biweekly, monthly. Primary vs additional plans (`PortalChildBillingPlan.sort_order` / `program_key`). Private pay, 4Cs copay, scholarships, before-care extra plans, suspensions, withdrawals (`billing_cleared`).

Scheduler: `PORTAL_BILLING_SCHEDULER` default **off**. Unattended posts 1 period/plan and skips `next_charge_date` more than 8 days overdue. Admin “Post due charges” posts up to 8 periods and does not apply the 8-day skip.

### 1.8 4Cs (verified)

Admin agencies catalog; staff unit remittance/copay; family 4Cs tab; contract weeks; mark received; payout report; copay CSV; pending authorized children on admin dashboard/families.

Thursday posting: `FOUR_CS_WEEKLY_POST_WEEKDAY = 3` in `agency_weeks.py`. New 4Cs weekly plans default `charge_weekday` to Thursday when unset.

### 1.9 Reports and print (verified)

Print is **HTML + browser Print / Save as PDF**. No server-side PDF library.

Admin data reports (`portal/admin_reports.py`): ledger, balances, inactive-children, payments, stripe-settlement, plans, missing-plans, four-cs, member-information, scholarships, scheduled, applications (plus enrollment/financial/member-type views).

Staff operational reports include medical, school bus, sign-out blank, pickup report, enrollment roster — several **without** a first-class admin menu entry.

### 1.10 AI Administrative Assistant (verified; PR #162)

`portal/ai_assistant.py`, `views_ai.py`. Dedicated `yea-ai` account. Middleware default-deny. GET allowlist; WRITE allowlist essentially login/logout/unit switch + submit request. Approver (Jakera) only for approve/cancel/reverse. Prohibited categories: payment, refund, delete_record, password, permission, security, query. Approved enrollment field updates may execute; billing/comms stay manual. Nav hides charge-descriptions, billing-permissions, staff-compliance from the AI account. ChatGPT API / MCP **not implemented**.

### 1.11 School-site restrictions (verified)

`portal/unit_visibility.py`: staff see children and child-named ledger rows for the current unit; family-level balance is shared; portal admin and parents see the whole household. Account Balance report uses stricter `staff_assigned_units` (School 18 staff must not see School 26). Placeholder units excluded. Header unit switcher is staff-area only today.

### 1.12 Tests (verified)

91 modules including named-url smoke, security, AI, unit scope, recurring billing preview, scheduler safeguards, week/month read-only, ledger description corrections, 4Cs, attendance, applications, parent payment/PWA.

---

## 2. Administrator versus Staff functionality comparison

### 2.1 Shared (same templates or dual URLs)

Family hub, attendance (shared template, different context), drop-off pickup, emails sent, team messages, support, applications/waitlist, activity calendar, groups, outside programs, 4Cs family tab, many reports (different **scope**).

### 2.2 Staff-convenient, awkward or missing in Admin nav

**Verified gap:** administrators currently use **Switch to staff** for:

| Capability | Staff location | Admin today |
|------------|----------------|-------------|
| Today dashboard (floor KPIs) | `staff/dashboard.html` | Org KPI dashboard only |
| Create application | `create-application` | Not on admin applications toolbar |
| Program roster | `staff_program_roster` | Not in admin nav |
| Medical report | staff reports | No admin menu entry |
| School bus roster | staff reports | No admin menu entry |
| Sign-out sheet (blank) | staff reports | No admin menu entry |
| Authorized pickup report | staff reports | Family pickup tab only |
| Header school switcher | `portal_staff_unit_switch` | Optional `?unit=` on some pages |
| Attendance medical link | staff attendance context | `show_attendance_medical_link: False` |

### 2.3 Admin-only (verified)

Units, staff access, activity log, agencies catalog, fees, scholarships, discounts, charge descriptions, billing settings/permissions, email settings, collections, field-trip admin, drop-off **settings**, check-in settings, program calendar, communications/newsletters, parent emails, lesson planner, licensing, staff compliance, org reports hub, AI assistant, parent preview, practice parent, refund, family merge, suspend on Plans, bulk/recurring billing operations, member-ops.

### 2.4 Duplicated listing templates (verified)

Parallel families / applications / member-billing / 4Cs hub / reports index templates with different filters. Family tabs wrappers exist in both `admin/includes` and `staff/includes` and both include the same partial.

### 2.5 Proposed product rule

One **internal portal shell**. Navigation visibility follows role + flags + current site. **Server-side checks stay authoritative.** Administrators see Daily Operations (including Today, create application, medical/bus/sign-out) without switching areas. Staff never see Organization settings, AI approval, refund/merge, or billing configuration.

Parent Portal remains a separate area.

---

## 3. Identified architectural and usability problems

All items below are **verified** in current templates/CSS unless marked proposed.

### 3.1 Architecture

1. Two internal products (`admin` vs `staff` session) for one staff identity.
2. Related work split across Members / Settings / Billing & fees (billing lives in three nav groups).
3. Family account is 11–12 top-level tabs; Billing, Plans, and 4Cs are separate full pages.
4. Admin Member billing is one long page (preview + exceptions + bulk + scheduled + runs + ledger).
5. Staff member billing is a thin table; org billing tools are invisible unless the user switches.
6. Catch-all `admin/<page>/` and `staff/<page>/` make IA harder to evolve (one dict in `views.py`).
7. Several POST family/agency/support routes use imperative auth instead of decorators (existing risk; do not “fix” silently in a visual redesign — track as a security follow-up).

### 3.2 Usability / layout

1. Tables use `min-width: max-content` and many `white-space: nowrap` cells (`portal.css`) → horizontal scrolling.
2. Large cards, `page-hero` bands, and stacked single-column forms increase vertical scrolling.
3. Rainbow-colored nav chips and stat accents compete with content (branding can stay; density should drop).
4. Important actions sit in long toolbars or at the bottom of dashboards (`portal-quick-actions`).
5. Admin dashboard can render **full tables** (absence charges, pending profile changes, pending 4Cs, unit balances) instead of counts + links.
6. No global family search in the admin header (search exists on list pages).
7. School filter is inconsistent (staff header vs admin query params).
8. Inconsistent list toolbars (admin vs staff families).

### 3.3 What compactness must not do

Do not shrink type below ~0.8125–0.875rem for tables or ~15px body. Do not hide primary actions in unlabeled icons. Do not replace server permission errors with hidden nav only.

---

## 4. Proposed navigation hierarchy

**Proposed** shared internal IA. Category labels can change; the grouping is the recommendation.

Visibility key: **A** admin area / portal admin · **S** staff with permission · **B** billing permission · **PD** program director / outside-programs flag · **AI** AI allowlist (subset).

### Overview

| Item | Existing pages | Permissions | Site scope |
|------|----------------|-------------|------------|
| Dashboard | admin dashboard + staff Today (merged by role) | A, S | Admin: org; staff: current unit |
| AI assistant | `/portal/admin/ai-assistant/*` | A approver or AI account | Org |

Secondary: none. Frequent actions on dashboard as compact buttons.

### Daily operations

| Item | Existing | Permissions | Site |
|------|----------|-------------|------|
| Today | staff dashboard | S, A | Current / selected site |
| Attendance | staff/admin attendance | S, A; delete gated | Unit |
| Dismissal / drop-off pickup | drop-off-pickup | S, A | Unit |
| Incidents | incidents + family incidents | S, A | Unit |
| Print sheets | medical, bus, sign-out, blank attendance | S, A | Unit |
| Create application | staff create-application | S (edit apps), A | Unit |

### Members & families

| Item | Existing | Permissions | Site |
|------|----------|-------------|------|
| Families | admin/staff families lists | S, A | Staff unit; admin all + filter |
| Family workspace | family_* tabs | Same + billing flags | Staff 404 if wrong unit |
| Applications | applications, review-all | approve/edit flags | Unit / all |
| Waitlist | waitlist | waitlist flag | Unit / all |
| Policies | member-policies | S, A | |
| Parent view | admin parent preview | A | Family |

### Billing & payments

| Item | Existing | Permissions | Site |
|------|----------|-------------|------|
| Member billing workspace | admin member-billing | A (full); S billing (family-level) | Filters |
| Recurring preview | billing_preview.py UI | A | Filters |
| Exceptions | same | A | |
| Manual bulk | bulk preview/post | A | |
| Family ledger / payments / plans | family billing/plans | B | Unit-filtered rows for staff |
| 4Cs | agencies + staff agency + family agency | B | |
| Collections | collections | A | |
| Charge descriptions | charge-descriptions | A, not AI | |
| Scholarships / fees / discounts | those pages | A | |
| Billing settings / permissions | settings pages | A, not AI | |

Preserve: read-only preview ≠ eligible post ≠ authorized post. Scheduler stays off until explicit enablement.

### Programs & activities

Activity calendar, groups, seasons/programs, outside programs (PD/A), field trips (A config; parent signup stays parent portal), lesson planner, program calendar (4Cs weeks).

### Communications

Team messages, parent comms, email parents, emails sent, support inbox. Family email remains on the family workspace.

### Reports & compliance

Grouped hubs: Daily floor · Enrollment · Financial · 4Cs · Compliance (licensing, staff compliance, check-in). CSV/print unchanged.

### Organization & settings

Units, staff access, activity log, email settings, drop-off settings, check-in, default billing rules. Admin-only.

---

## 5. Current-to-proposed page mapping

No silent removals. “Workspace tab” means same view/handler, new chrome.

| Current route / slug | Current area | Proposed location |
|----------------------|--------------|-------------------|
| `admin/dashboard` | Admin Overview | Overview → Dashboard (org KPIs) |
| `staff/dashboard` | Staff Today | Daily operations → Today (also visible to admins) |
| `admin/ai-assistant` | Overview | Overview → AI assistant |
| `staff/attendance`, `admin/attendance` | Members / Staff | Daily operations → Attendance (one template, scope by role) |
| `drop-off-pickup` | Members / Staff | Daily operations → Dismissal |
| `staff/incidents` | Staff | Daily operations → Incidents |
| `staff/reports/medical` etc. | Staff reports | Daily operations → Print sheets **and** Reports hub |
| `create-application` | Staff only | Members → Applications (primary action) |
| `admin/families`, `staff/families` | Both | Members → Families (one list component, filters by role) |
| `family_*` tabs | Both | Members → Family workspace (tab IA below) |
| `admin/applications`, `staff/applications` | Both | Members → Applications |
| `waitlist` | Both | Members → Waitlist |
| `member-policies` | Both | Members → Policies (org) + family Documents |
| `admin/member-billing` | Members | Billing → Member billing workspace |
| `staff/member-billing` | Staff | Billing → same workspace, staff-safe subset |
| Recurring preview / exceptions | On member-billing | Billing → Recurring preview tab |
| Manual bulk / scheduled / runs | On member-billing | Billing tabs |
| `charge-descriptions` | Members | Billing → Charge descriptions |
| `collections` | Members | Billing → Collections |
| `billing-settings`, `billing-permissions` | Settings | Billing → Configuration (admin) |
| `agencies`, `staff/agency` | Billing & fees / Staff | Billing → 4Cs (admin catalog + unit ops as tabs) |
| `fees`, `scholarships`, `discounts` | Billing & fees | Billing → Configuration |
| `admin/programs`, `staff/programs` | Org / Staff | Programs → Seasons / roster |
| activity calendar, groups | Members | Programs |
| outside-programs | Members | Programs |
| field-trips | Members | Programs (config); parent portal unchanged |
| lesson-planner | Tools | Programs |
| program-calendar | Settings | Programs / 4Cs weeks |
| messages, communications, parent-emails, emails-sent, support | Communications / Tools | Communications |
| `admin/reports`, `staff/reports` | Tools / Staff | Reports & compliance |
| licensing, staff-compliance, checkin-settings | Tools | Reports & compliance |
| units, staff, activity | Organization | Organization |
| email-settings, drop-off settings | Settings | Organization |
| Parent `parent/<page>` | Parent | Unchanged in Admin phase |

### Family workspace mapping (proposed)

| Current tab | Proposed |
|-------------|----------|
| Profile | Overview + Household (guardians) + Members |
| Pickup | Household → Authorized pickups |
| Attendance | Attendance |
| Incidents | Incidents (or Daily ops deep-link) |
| Billing | Billing → Ledger / Payments |
| Plans | Billing → Plans (primary + additional, before-care) |
| 4Cs | 4Cs |
| Applications | Documents → Applications |
| Policies | Documents → Policies |
| Email parent | Notes & email |
| Notes | Notes & email |
| Parent view | Header action (admin) |
| Refund / merge / suspend | Admin overflow on header |

---

## 6. Recommended page consolidations

**Proposed.** Implementations keep existing view functions until a later phase replaces chrome.

1. **Internal shell** — one `templates/portal/base.html` nav for staff+admin; items gated in template **and** views.
2. **Family list** — one families table component; admin columns (unit, no-login, suspended) vs staff columns.
3. **Family workspace** — fewer top tabs; billing/plans as subtabs; stop duplicating `family_tabs.html`.
4. **Member billing** — tabbed workspace instead of one scrolling page; do not remove any section.
5. **4Cs** — one workspace with Pending / Agencies / Weeks / Family context instead of admin `agencies.html` vs staff `agency.html` as unrelated pages.
6. **Reports** — one hub with role-based cards; keep staff-only printables reachable from Daily operations.
7. **Applications** — one list; Create application visible to authorized internal users including admins.

Do **not** consolidate: Parent Portal into internal nav; AI write path with billing post; staff Account Balance scope with admin all-units report.

---

## 7. Proposed dashboard structure

**Proposed** admin dashboard: compact stats + attention queue. No long tables.

### Row 1 — summary cards (link through)

| Card | Source (verified existing data where noted) |
|------|-----------------------------------------------|
| Total enrollment | `dashboard.total_enrolled` |
| Enrollment by site | `enrollment_by_unit` (spark / 3-row table max) |
| Active members | existing enrolled/active |
| Present today | staff attendance summary, org-rolled for admin |
| Open applications | `dashboard.open_applications` |
| Outstanding / overdue | `dashboard.overdue_families`, `overdue_amount` |
| Billing exceptions | `build_billing_exceptions` count (admin) |
| Recurring eligible | preview eligible count (read-only) |
| 4Cs waiting | `dashboard.pending_4cs_count` |
| Profile updates | `pending_profile_changes` count |
| AI requests | `ai_pending_count` |

### Row 2 — Needs attention (counts + one-line each, max ~6)

Link to: billing exceptions, 4Cs pending, profile changes, absence-charge review (existing feature), applications, AI queue.

**Move off dashboard:** full absence-charge table, full pending 4Cs table, full profile-change table, full unit-balance table. Those remain on dedicated pages (existing waive/approve POSTs stay there).

### Row 3 — Frequent actions

Member billing preview, attendance, create application, email parents, account balance print, reports.

Staff Today remains operational (present / not arrived / absent / quick actions) and is the default landing for unit staff. Admins landing on Overview still have a one-click Today for the selected site.

---

## 8. Shared component and layout architecture

**Proposed** CSS/component system, still using YEA tokens from `static/css/site.css`:

```
--yea-yellow #ffcc00
--yea-orange #ff9800
--yea-blue #2196f3
--yea-blue-dark #1565c0
--yea-green #66bb6a
--yea-purple #9c27b0
--yea-yellow-soft #fff8e1
font: Biome / Comfortaa
logo: static/images/yea-logo.png
```

### Layout primitives

| Primitive | Purpose |
|-----------|---------|
| `portal-shell` | Top bar + collapsible sidebar + main |
| `portal-topbar` | Logo, site selector (all internal users with >1 site), family search, role badge |
| `portal-page-head` | Sticky title, crumbs, action toolbar |
| `portal-stat` | Compact KPI (~4.4rem tall), 3–6 per row |
| `portal-tabs` / `portal-subtabs` | Primary + secondary nav |
| `portal-table-wrap` | Overflow, sticky thead, wrap text, nowrap amounts |
| `portal-col-picker` | Optional column visibility |
| `portal-toolbar` | Search, filters, pagination |
| `portal-form-grid` | 2-column forms from 800px up |
| `portal-callout` | Read-only / danger / success |
| `portal-confirm` | Consistent confirm dialogs (billing post, delete) |

### Table rules (addresses width problems)

- Default: `table-layout: auto`; cells `overflow-wrap: anywhere`; amounts `white-space: nowrap`.
- Freeze first column only when a column picker still leaves too many columns.
- Pagination for ledgers and family lists (existing list JS `staff-list-toolbar.js` as a starting point).
- Do not set `min-width: max-content` on default operational tables.

### Sidebar

Keep collapse (`portal-collapse.js`). Groups default collapsed except the active one. Phone: overlay drawer (wireframe Menu button).

### Files likely to change in implementation (not in this phase)

See §11.

---

## 9. Visual wireframes and mockups

Interactive mockups (synthetic):

`docs/portal-redesign-phase1/wireframes/index.html`

Includes: shared shell, admin dashboard, Daily operations, families list, family workspace, member billing, recurring preview + exceptions, 4Cs, programs, communications, reports, organization settings, AI assistant. Desktop / tablet / phone. Admin vs staff nav toggle (staff hides Organization and AI).

Member billing includes a side-by-side of **current wide nowrap table** vs **proposed wrapping table**.

Open locally:

```bash
python3 -m http.server 8765 --directory docs/portal-redesign-phase1/wireframes
```

---

## 10. Permission and school-site visibility considerations

**Do not weaken server-side checks.** Nav hide ≠ authorization.

| Concern | Verified current | Proposed chrome |
|---------|------------------|-----------------|
| Session area | `portal_auth_area` must match | Prefer one internal area `internal` **or** keep areas but stop requiring switch for shared pages — **decision D1** |
| Billing | `staff_can_see_billing`, `staff_billing_forbidden`, `billing_permissions_for_staff`; admin area = full `ADMIN_BILLING_PERMISSIONS` | Same flags; staff in shared shell still 403 on post/preview they cannot use |
| Applications | `can_approve` / `can_edit` | Same |
| Attendance delete | Admin area always; staff flag | Same |
| Outside programs | Admin, PD, not front desk/unit staff | Same |
| AI | Middleware + page allowlists + no self-approve | Same patterns; new URLs must be added to allowlists or they stay denied |
| Unit | `resolve_staff_unit`, `families_qs_for_unit`, ledger child-name filter | Site selector on top bar for anyone with multiple units; Account Balance still uses **assigned** units only |
| Parent | Family ownership | Unchanged |
| Preview mode | Bypasses auth | Unchanged; never in production |

New routes in a later phase must be decorated; family POST endpoints that currently rely on inline checks should be inventoried and tightened as a **separate** security task, not mixed into CSS work.

---

## 11. Proposed files to modify (implementation phase only)

**Proposed.** Phase 1 does not edit these except this docs tree.

### High-touch chrome

- `templates/portal/base.html`
- `templates/portal/includes/sidebar.html`
- `templates/portal/includes/family_account_tabs.html`
- `templates/portal/includes/parent_nav.html` (Parent phase only)
- `static/css/portal.css`, `static/css/portal-parent.css` (parent later)
- `static/js/portal.js`, `staff-list-toolbar.js`, `admin-portal.js`, `portal-collapse.js`

### Dashboards and hubs

- `templates/portal/admin/dashboard.html`
- `templates/portal/staff/dashboard.html`
- `templates/portal/admin/member_billing.html` (tab chrome around existing preview — **do not change billing_preview.py math**)
- `templates/portal/admin/families.html`, `staff/families.html`
- `templates/portal/admin/agencies.html`, `staff/agency.html`
- `templates/portal/admin/reports.html`, `staff/reports.html`

### Family workspace

- `templates/portal/staff/family_*.html`
- Matching view context helpers in `portal/views.py`

### Routing / auth (careful, test-heavy)

- `portal/urls.py` (aliases so old bookmarks work)
- `portal/views.py`, `views_actions.py` (decorators stay)
- `portal/staff_auth.py` only if D1 changes area model
- `portal/page_guides.py` copy
- `portal/tests/test_named_url_smoke.py` and layout tests

### Must not rewrite in IA work

- `portal/billing_preview.py`, posting in `billing_services.py`, `billing_scheduler.py`
- `ledger_description_corrections.py` apply path
- `portal/ai_assistant.py` allowlists except additive URL entries
- `portal/unit_visibility.py` rules
- Stripe webhook, enrollment models

---

## 12. Phased implementation plan

Start only after Jakera + ChatGPT approve architecture and wireframes.

### Phase 2 — Administrator chrome (no billing math)

Shared shell, admin nav regrouping, compact dashboard, families list density, family tab regrouping (still separate URLs), member billing **tab layout** around existing GET preview. Redirects from old slugs. SQLite + PostgreSQL smoke.

### Phase 3 — Staff on the same shell

Staff nav uses the same groups, fewer items. Admins get Today / create application / medical/bus/sign-out without `portal_area_switch`. Keep staff URLs working.

### Phase 4 — Billing workspace UX (still no auto-post)

Tabbed preview / exceptions / bulk / runs. Confirm dialogs on post. Column wrapping. **No** scheduler enablement. **No** late fees. Preserve PR #163/#164 tests.

### Phase 5 — 4Cs, reports, communications chrome

### Phase 6 — Parent Portal (separate approval)

Mobile-first, fewer nav items, billing/pay unchanged legally/financially.

Each phase: synthetic data only; isolated env; no production migrations unless a later phase truly needs a schema change (IA should not).

---

## 13. Regression testing strategy

Existing suite is the contract (`portal/tests/`, including `test_named_url_smoke.py`, `test_recurring_billing_preview.py`, `test_billing_ops_readonly.py`, `test_billing_scheduler_safeguards.py`, `test_ai_assistant.py`, unit-scope tests, attendance, applications).

### Required for every implementation PR

1. **SQLite** full `portal` tests.
2. **PostgreSQL** same, `DJANGO_DEBUG=False` subset at minimum for billing, AI, auth, unit scope.
3. Named URL smoke: every current name still resolves (add redirects if paths move).
4. Billing: GET member billing does not post; preview snapshot immutability; AI cannot post-due or apply descriptions; duplicate skip; suspension/withdrawal exclusion.
5. Permissions: program director billing hide; Account Balance unit lock; parent cannot hit staff URLs; AI allowlist 403 on hidden pages.
6. Attendance check-in/out/absent/delete flags.
7. Print templates still render (HTML).
8. Manual (synthetic): admin dashboard, family tabs, billing tabs, staff Today as admin, phone nav.

### Out of bounds

Production data, enabling scheduler, posting real charges, staging service.

---

## 14. Risks and unresolved questions

### Risks

1. Collapsing admin/staff areas (D1) can break `portal_auth_area` tests and AI allowlists.
2. Family tab regrouping can break deep links and page guides.
3. CSS table changes can affect **print** sheets that rely on nowrap / min-width.
4. Showing staff tools in admin nav without wiring context (`_staff_attendance_context` vs `_admin_attendance_context`) would ship empty medical links.
5. Billing UI tabs must not call posting on GET (already tested; easy to regress).
6. Support/message POST routes without login decorators — redesign must not widen that.

### Thursday vs legacy weekly schedules (verified in code; production counts uncertain)

- Current 4Cs weekly default weekday is **Thursday** (`FOUR_CS_WEEKLY_POST_WEEKDAY = 3`).
- Private weekly plans with **null** `charge_weekday` advance by +7 days from `next_charge_date`, not “next Thursday”.
- CC WK labels still use Thursday-relative program weeks (`following_service_weeks_for_charge`).
- Unattended skip: dates more than 8 days overdue skipped; manual Post due charges can catch up to 8 periods.

**Uncertain without a read-only DB scan:** how many live plans have `charge_weekday != 3` or non-Thursday `next_charge_date`. Do not migrate those rows in an IA phase. Optional later: a **read-only** report of weekday distribution.

### Other uncertainties

- Whether production `PORTAL_BILLING_SCHEDULER` is on (code default off; do not enable).
- Render Auto-Deploy on `main` (treat merge as deploy unless Jakera confirms otherwise).
- Exact production pending-4Cs / exception volumes (dashboard should use counts regardless).

---

## 15. Decisions requiring Jakera’s approval

Please mark approve / change / defer. ChatGPT should challenge these independently.

| ID | Decision | Recommendation | Tradeoff |
|----|----------|----------------|----------|
| **D1** | One internal session vs keep admin/staff areas with shared nav | **Keep session areas** in Phase 2; stop requiring switch by adding admin routes/nav for staff tools. Merge sessions only if tests stay green. | Safer vs cleaner auth model |
| **D2** | Nav category names (Overview, Daily operations, Members, Billing, Programs, Communications, Reports, Organization, AI) | **Accept** with Billing absorbing current Settings billing items | Familiar vs fewer groups |
| **D3** | Family tabs: 8 grouped tabs vs keep 12 | **Group** as in §5 | Fewer clicks vs retraining |
| **D4** | Admin default landing: org Overview vs Today for a selected site | **Overview**, with Today one click | Org vs floor-first |
| **D5** | Site selector on the admin top bar | **Yes**, including “All sites” | Power vs accidental cross-site edits (mutations still unit-checked) |
| **D6** | Member billing: tabs vs accordion on one page | **Tabs** (preview / exceptions / bulk / scheduled / runs / ledger) | Scannable vs seeing everything at once |
| **D7** | Compactness: 15px body, 13px tables, ~12px radius | **Accept** (matches wireframes) | Denser vs current airy marketing radius 16px |
| **D8** | Rainbow nav chips | **Tone down** internal nav to one active accent; keep logo rainbow on public site | Professional vs current playful portal |
| **D9** | Parent Portal in this program | **Defer** to Phase 6 | Focus vs parent mobile pain |
| **D10** | Auto billing | **Remain off** | Explicit |
| **D11** | Careers / Management / Training Academy | **Out of scope** | Explicit |
| **D12** | Security pass on undecorated POSTs | **Separate ticket**, not in chrome PRs | Avoid mixing auth rewrites with CSS |
| **D13** | Read-only SQL of `charge_weekday` distribution | **Optional** after approval, staging/synthetic or Jakera-run production replica — never write | Clarity vs touching prod |

---

## Parent Portal — future phase notes (audit only)

**Verified** parent nav is long (dashboard, profile, emergency, applications, policies, billing, tax, receipts, drop-in, drop-off, field trips, help, support, contact, account) plus phone bar and PWA.

**Proposed later:** group Profile+emergency, Billing+receipts+tax, Programs (drop-in/off, trips), Help/support/contact. Keep Stripe and ownership checks. No Parent implementation in Administrator Phase 2.

---

## Appendix A — Billing safeguard checklist (must remain)

Copied from verified PR #163 / #164 behavior:

- [ ] GET never posts
- [ ] Preview ≠ billing run
- [ ] Eligible vs future vs exception vs posted
- [ ] Duplicate `last_auto_charge_date` skip
- [ ] Suspension / inactive / `billing_cleared` exclusion
- [ ] Scheduler lock + 8-day stale skip (scheduler only)
- [ ] Admin post-due ≤ 8 periods
- [ ] Charge description apply does not change amounts
- [ ] AI cannot post-due or apply descriptions
- [ ] `PORTAL_BILLING_SCHEDULER` stays off until Jakera enables it
- [ ] Stable plan identifiers unchanged

## Appendix B — Review assets

- Wireframes: `docs/portal-redesign-phase1/wireframes/index.html`
- URLs: `docs/portal-redesign-phase1/inventory/named-urls.tsv`
- Branding source: `static/css/site.css`, `static/images/yea-logo.png`
