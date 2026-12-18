# Read-only billing schedule audit (updated for confirmed policies)

**Not run against production or staging in this phase. No plan writes.**

Findings open Task Center items via stable `issue_key` (no duplicate alerts). Automatic billing stays off.

## Confirmed YEA policy vs code vs unresolved

| Topic | Confirmed policy (Jakera 2026-12-15) | Current code | Unresolved |
|-------|--------------------------------------|--------------|------------|
| Weekly post | Thursday default; weekly rate; following service week | 4Cs weekly Thursday; private uses `charge_weekday` (often Thursday) | — |
| Biweekly post | Thursday on two-week cycle; **enter weekly rate**, system `× 2` for **new** plans | Flat `billing_amount` covering 2 CC weeks; **no** auto × 2 | Convert existing rows only after **read-only assessment** |
| Monthly post | Last calendar day of **preceding** month for **upcoming** month (Nov 30 → December) | `billing_month_date_for_charge` already maps last-day → next month | **Aligned** — keep |
| Month week count | Thursday of CC week owns the month, **including Dec/Jan**; 4 or 5 billable weeks or fewer if calendar excludes | `numbered_weeks_for_month` / Thursday ownership | Exclude fully closed weeks (CC WK 17 12/28/2026–1/1/2027) |
| Closed weeks | Fully closed = nonbillable; keep week number; no daily prorate | `week_is_parent_billable` / `parent_week_span` skips weeks with no remaining school days | Confirm 4Cs copay on holiday-but-not-closed weeks |
| Exceptions | Documented overrides with reason + approver | Private non-Thursday is stored weekday, not flagged as error | Read-only audit tags them; approved exceptions may remain |

Do **not** treat every non-Thursday private plan as wrong until the assessment tags it. Documented approved exceptions may remain. Thursday is the standard **default** for new schedules.

Do **not** retain a New Year exception that contradicts Thursday ownership. CC Week 17 (Dec 28, 2026–Jan 1, 2027) stays week 17, December-owned (Thursday Dec 31), **nonbillable**.

## Migration assessment (read-only)

Before applying new biweekly ×2 or monthly last-day defaults:

Columns: site, family, member, cadence, stored `billing_amount`, stored `weekly_rate`, `amount == 2 × weekly` (yes/no/empty), `charge_weekday`, `charge_month_day`, next/last dates, classification:

- **Already period amount** (do not multiply)
- **Looks like weekly stored on biweekly plan** (candidate ×2 after approval)
- **Thursday aligned** / **intentional override** / **needs confirmation**
- **Monthly last-day vs mid-month**

No UPDATE. Task Center gets one task per plan that **needs confirmation**, keyed by plan id.

## Report columns (administrator GET)

Site, family/member, plan role, funding, cadence, weekday/month-day, next, last posted, service period, **preview net (after F-01)**, expected weekly/biweekly/monthly under **new** policy, delta, override?, disposition, class.

Access: Finances → Schedule audit. CSV. Filters: cadence, “biweekly amount ≠ 2× weekly”, “monthly not last day”, stale > 8 days, 4Cs weekly not Thursday.

## Catch-up vs this report

Stale > 8 days → **audit task** (D17), not unattended post. Manual catch-up is a **separate** posting UI: chronological, up to 8 eligible periods, each **post / waive / defer / investigate**, no skipped holes, document why unbilled. This audit never posts.

## Database

Read plans, children, agency profiles/weeks, scholarships, calendar, ledger (for last posted). Role without INSERT on ledger. Reuse `preview_due_plan_charges` / `build_recurring_billing_preview`.