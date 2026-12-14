# Read-only billing schedule audit (revised D13)

**This phase does not run the audit against production or staging and does not modify schedules.**

## Purpose

Give Super Administrators (and staff with an explicit “schedule audit” view permission) a GET-only report of how plans are configured versus how posting code would treat them.

Do **not** assume every non-Thursday date is wrong. Private weekly plans may legally use another `charge_weekday`. 4Cs weekly **code default** is Thursday (`FOUR_CS_WEEKLY_POST_WEEKDAY = 3`).

## Layers (do not mix)

| Layer | Meaning |
|-------|---------|
| Confirmed YEA policy | Only what Jakera states (Thursday 4Cs weekly is encoded; private weekday is **unresolved**) |
| Code behavior | See [`FINANCIAL-ACCURACY.md`](FINANCIAL-ACCURACY.md) |
| Unresolved policy | Private must-Thursday? Burst catch-up of 8 periods? |

## How an administrator would open it

Finances → **Schedule audit** (proposed). GET `/portal/admin/reports/schedule-audit/` (name TBD). CSV via `?format=csv`. No POST. Not on every dashboard refresh (too expensive).

## Columns

| Column | Meaning |
|--------|---------|
| Site | Child’s effective unit |
| Family / member | Synthetic in mockups |
| Plan role | Primary vs additional (before-care extra) |
| Program | After-school / before-care / … |
| Funding | Private, 4Cs, scholarship, mixed |
| Cadence | Weekly / biweekly / monthly |
| Charge weekday / month-day | Stored `charge_weekday` (0=Mon … 3=Thu) or `charge_month_day` |
| Next charge date | `next_charge_date` |
| Last auto charge date | `last_auto_charge_date` |
| Expected service period | CC WK label(s) from program calendar relative to that date |
| Preview amount | Read-only preview (**after F-01**, 4Cs net of scholarship) |
| Auth | Covering / expired / missing |
| Flags | Stale (>8 days), duplicate skip, suspended, withdrawn, zero copay, review |
| Disposition | Would post (admin mode) / skip scheduler / needs review |
| Classification | **Aligned** / **Intentional exception** / **Needs confirmation** |

## Identifying discrepancies vs exceptions

- **Aligned:** 4Cs weekly next date is Thursday; private weekly next date matches stored weekday; monthly on month-day.
- **Intentional exception:** private `charge_weekday` ≠ Thursday with a staff note or explicit weekday; biweekly +14; `post_today` backdated first charge.
- **Needs confirmation:** 4Cs weekly whose next date is not Thursday; missing `next_charge_date`; auth expired but plan still auto_charge; `last_auto_charge_date == next_charge_date` while ledger line was deleted.

Administrators confirm rows in a **separate** review workflow. Corrections are **previewed** (same dry-run as recurring preview) and applied only after approval. That apply path is **out of this phase**.

## Filters

Site, cadence, funding, disposition, “4Cs weekly not Thursday”, “stale”, “additional plans only”, “zero amount”.

## Database access

Read `PortalChild`, `PortalChildBillingPlan`, `PortalAgencyProfile`, `PortalAgencyContractWeek`, `PortalScholarshipAssignment`, program calendar weeks. **No** INSERT/UPDATE on ledger, plans, contract weeks, billing runs, or scheduler lock.

Implementation: reuse `preview_due_plan_charges` / `build_recurring_billing_preview` (already documented as non-persisting). Database role without write on those tables if run as a report user.

## Preventing operational writes

- GET-only view; no buttons that POST on the audit page.
- Tests: opening the page does not change `PortalBillingRun`, ledger counts, `next_charge_date`, or contract `parent_posted`.
- Never enable `PORTAL_BILLING_SCHEDULER` to produce the report.

Synthetic screenshot: `screenshots/billing/schedule-audit-desktop.png`.
