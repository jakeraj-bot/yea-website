# Phase 1 revision — Jakera and ChatGPT review

This document records approved decisions, revised decisions, and the recommended next steps. It does **not** implement the portal.

## Project priorities (ordered)

1. Unified internal portal architecture.
2. Customizable account permissions.
3. Financial accuracy and billing validation.
4. Simplified navigation.
5. Consolidated workspaces.
6. Compact layouts and responsive tables.
7. Functional and security regression testing.
8. Task Center, staff accountability, private AI Assistant (separate), audit engine, MFA (2026-12-15).

Visual theme **replacement is removed** from the roadmap. Keep the existing YEA identity. See [`DECISIONS.md`](DECISIONS.md).

## Decision log

| ID | Original proposal | After review | Status |
|----|-------------------|--------------|--------|
| **D1** | Keep admin/staff **sessions**; shared appearance | **One unified internal portal** (one login, one nav, permission-based access) | **Revised — Jakera** |
| **D2** | Nine IA groups; tone down rainbow nav | Simple expandable categories; **keep colorful navigation bubbles**; present A/B/C | **Revised — Jakera** |
| **D3** | Group family tabs | Consolidated family tabs | **Approved** |
| **D4** | Super Administrator org overview | Organization-wide default dashboard | **Approved** |
| **D5** | School-site selector + All Sites | Authorized sites only; All Sites where permitted | **Approved** |
| **D6** | Tabbed billing workspace | Tabbed billing workspace | **Approved** |
| **D7** | Compact layouts, readable type | Compact layouts; two-column phone KPIs | **Approved** |
| **D8** | Tone down colorful nav | **Keep** playful YEA identity and colorful bubbles; reduce clutter only | **Revised — Jakera** |
| **D9** | Defer Parent Portal | **Show proposed Parent dashboard now**; implementation still deferred | **Revised — Jakera** |
| **D10** | Auto billing off | Auto billing remains disabled | **Approved** |
| **D11** | Careers / Management / Training out of scope | Unchanged | **Approved** |
| **D12** | Separate security ticket | Authorization is **foundational** to the unified portal | **Revised — Jakera** |
| **D13** | Optional weekday SQL | Detailed **read-only** schedule audit proposal (not a production run) | **Revised — Jakera** |
| **D8 final** | Five optional themes | **Keep existing YEA identity; no theme replacement** | **Confirmed — Jakera** |
| **D14** | Super Admin vs all-sites | Explicit Super Administrator; all-sites never implies superuser | **Confirmed — Jakera** |
| **D15** | Family vs child balance | Household ledger is canonical; FIFO is supplemental; fees excluded | **Confirmed — Jakera** |
| **D16** | Billing cadences | Thursday weekly/biweekly; monthly last day; weekly-rate biweekly for **new** plans; no silent ×2 on legacy | **Confirmed — Jakera** |
| **D17** | Catch-up | Keep 8-day unattended skip + 8-period manual; selective periods; Task Center alerts | **Confirmed — Jakera** |
| **D18** | Tasks nav | Primary **Tasks** category; reuse AI approval infrastructure | **Confirmed to design — Jakera** |
| **D23** | — | Staff task management: assign to people/roles/sites, My Tasks, templates, configurable audit routing, escalations | **Supplemental design — Jakera** |
| **D16b** | Monthly cover month unclear | Last day of **preceding** month bills **upcoming** month (matches code) | **Confirmed — Jakera** |
| **D16c** | Partial/closed weeks | Fully closed = nonbillable; no daily prorate; school-year attendance rule | **Confirmed — Jakera** |
| **D24** | — | Advance bill then reconcile attendance after completed weeks | **Confirmed to design — Jakera** |
| **D25** | AI as Tasks filter? | **My AI Assistant** separate Jakera-only bubble; keep PR #162 table | **Confirmed — Jakera** |
| **D26** | MFA method | Passkey + TOTP + recovery; trusted device 30d; no SMS buy | **Confirmed to design — Jakera** |
| **D27** | FD cash | Direct if explicit `billingPay` | **Confirmed — Jakera** |
| **D28** | Who approves finance | Jakera-only until explicit delegate | **Confirmed — Jakera** |

## What “unified portal” means (D1)

**Desired end state**

- One internal login (existing `/portal/admin/login/` and `/portal/staff/login/` remain as aliases).
- One navigation shell.
- Shared workspaces.
- Access from **effective permissions** + **assigned school sites**, not from which URL the person typed.
- Super Administrator (Jakera) sees all authorized organizational functions and sites.
- Everyone else sees only what they were explicitly granted.
- **No “Switch to admin / Switch to staff.”**
- Parent Portal stays a separate family-owned experience.

**Not the desired end state:** two portals that merely look the same.

A compatibility layer during migration is acceptable. See [`UNIFIED-PORTAL.md`](UNIFIED-PORTAL.md).

## Navigation recommendation (D2)

**Recommend Option A + Tasks:** Home, **Tasks**, Members, Operations, Finances, Programs, Communications, Reports, Settings.

Why: fewest top-level words, maps cleanly to existing features, expandable secondaries, easy to hide empty categories when a person has no permission. Options B and C are fully mapped in [`NAVIGATION.md`](NAVIGATION.md).

Colorful bubbles stay. Fewer simultaneous bright fills (active + category accent) to reduce clutter. No generic gray corporate sidebar.

Family workspaces open from a selected family or authorized search — **not** a generic “Family workspace” nav link.

## Permissions (new requirement)

Role templates are starting points only. Individual flags can be customized. Example: view balances + record payments **without** refunds, plan edits, or posting recurring charges.

Existing users must **not** gain extra permissions when the shell unifies. Today, an **admin session** grants full billing regardless of the staff-row flags. Migration must copy **effective** permissions, not re-apply role defaults. See [`PERMISSIONS.md`](PERMISSIONS.md).

AI Administrative Assistant default-deny remains.

## Financial accuracy

Independent review (hand math vs code, not “engine matches itself”):

- **F-01 (High, fix before unified billing UI):** 4Cs scholarship is applied on **post** but omitted from recurring **preview** net (`_preview_4cs_plan_charge` has no discount). Example: posted net $10.00 vs preview $26.50.
- Stripe fees correctly **do not** inflate outstanding AR (**F-10**, preserve).
- Private weekly/biweekly amount is the **entered period amount**, not `weekly_rate × weeks` (**F-02** — label, do not assume Thursday-only).
- Scheduler skips dues more than 8 days old; admin post-due may catch up to 8 periods (**F-03**, **F-04** — surface, confirm policy).

Full write-up: [`FINANCIAL-ACCURACY.md`](FINANCIAL-ACCURACY.md). Read-only schedule report: [`BILLING-SCHEDULE-AUDIT.md`](BILLING-SCHEDULE-AUDIT.md). **No production audit and no schedule writes in this phase.**

## Security (D12)

Classify findings in [`SECURITY.md`](SECURITY.md).

**Before unified portal implementation**

1. Unauthenticated support / team-message POSTs.
2. Confirm `PORTAL_PREVIEW_MODE` is never on in production.
3. `all_units_access` currently implies Django superuser for non-PD/front-desk roles — Super Administrator must be an explicit protected assignment.
4. Some 4Cs week POSTs skip the billing visibility gate.

**During implementation:** stop treating “admin session” as full financial power; enforce flags on GET, POST, querysets, exports, and direct URLs.

**Later separate PRs:** charge-type JSON enforcement, aligning all report unit scopes with Account Balance.

Do not rewrite authentication in Phase 1.

## Visual themes (D8)

Five alternatives are **preview-only**. Structural work uses **Theme 1 — Refined Original YEA** (existing logo, Biome, colorful bubbles, rounded components). Do not pick or ship Themes 2–5 until architecture, permissions, and financial calculations are validated.

## Implementation sequence (after approval)

1. Security remediations in class (1) — small dedicated PRs.
2. Permission model + Super Administrator protection (no extra grants to existing users).
3. Unified shell + Option A nav + aliases for old URLs (compatibility layer).
4. Family tab consolidation (D3) and compact dashboards (D4–D7).
5. Tabbed billing UX **after** F-01 preview net fix; scheduler remains off (D10).
6. Parent Portal implementation (separate approval).
7. Optional theme (2–5) only if Jakera selects one.

## Policy questions still needing Jakera

Superseded by [`DECISIONS.md`](DECISIONS.md) remaining list (audit-routing defaults, escalation windows, recurring horizon, 4Cs absence vs private-pay, drop-in rate, MFA who-must-enroll, scholarship override default).

## Policy questions from the previous revision (answered 2026-12-15)

1. Confirm Super Administrator is **only** Jakera (and named successors), never granted via `all_units_access` alone.
2. Is private weekly **required** to post on Thursday, or may staff keep other weekdays?
3. Is biweekly private “one typed amount covering two CC weeks” (current code) the intended policy?
4. Should unattended catch-up stay skipped when more than 8 days overdue?
5. Should one “Post due charges” click still post up to 8 periods?
6. Which number is canonical on the family header: household ledger total or sum of child FIFO balances?
