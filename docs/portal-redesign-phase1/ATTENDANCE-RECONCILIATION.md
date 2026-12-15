# School-year attendance-to-billing reconciliation

**Not implemented. No production run. Synthetic examples only.**

Because tuition is billed **in advance**, school-year private-pay weekly amounts are later matched to **completed** program weeks. This is separate from summer **registered-week** billing (pay whether or not the child attends).

Reuse the existing absence-charge alert seed (`ABSENCE_CHARGE_ALERTS` / `get_absence_charge_alerts`, currently disabled in production helpers) as the **investigation queue**, not as auto-credits.

## Confirmed school-year rules (D24)

| Situation | Private-pay weekly / the weekly portion of biweekly or monthly |
|-----------|----------------------------------------------------------------|
| ≥1 attended day in the eligible program week | Full weekly amount for that **plan** (no daily prorate) |
| Confirmed **zero** attendance all eligible days | No tuition for that week |
| Fully closed program week | Nonbillable; keep CC week number |
| Drop-in | Pay-as-you-go (not this weekly rule) |
| Summer registered week | Unchanged: registered weeks bill regardless of attendance |
| Incomplete / missing attendance | **Not** treated as absence. Investigate first. |

Evaluate **before-care** and **after-school** independently when the member has both.

Do **not** issue absence credits for an **ongoing** or incomplete service week.

Do **not** automatically apply these private-pay rules to **4Cs** copay / contract weeks. Validate the authorization, copay, and attendance requirements first (remaining Jakera question).

Account for enrollment start, withdrawal, suspension, program calendar, approved arrangements, and program-specific participation.

## Automated checks (after the week’s last eligible day)

| ID | Finding | Confirmed vs investigate |
|----|---------|--------------------------|
| A-ATT-UNCHARGED | Attendance exists; no matching tuition/copay charge for that plan/week | Investigate if enrollment/plan/4Cs eligibility unclear; else propose charge (scholarship-aware) |
| A-ATT-ABSENT-CHARGED | **Confirmed** full-week absence (every eligible day marked absent / no show with complete roster) **and** a charge exists | Propose weekly-portion credit (private-pay school year) |
| A-ATT-INCOMPLETE | Missing marks or missing checkout; roster not closed | **Investigate** — never assume absence |
| A-ATT-NOCHECKOUT | Check-in without checkout | Investigate / ops task |
| A-ATT-ENROLL | Attendance vs enrollment/site/program mismatch | Investigate |
| A-ATT-CLOSED-CHARGED | Charge exists for a fully closed week (e.g. CC WK 17 2026–27) | Propose weekly-portion reversal |
| A-ATT-SCHOL-MISS | Eligible scholarship not applied to that week’s tuition | Propose linked discount (same ratio as post) |
| A-ATT-PERIOD-AMT | Biweekly/monthly gross does not match remaining billable weeks after closures/absences | Propose week-portion adjustment, not full-period void |
| A-ATT-DUP-CREDIT | Duplicate credit or stacked prior correction | Investigate; do not stack |

Missing attendance records **never** prove the member was absent. Route to an authorized employee **before** proposing a financial adjustment.

## Financial corrections (after confirmation)

- Prefer **auditable reversals and credits**. Preserve original ledger lines. No hard delete.
- For **monthly or biweekly**, credit the **applicable weekly portion** only (`weekly_rate` for private; 4Cs only after subsidy validation).
- Reconcile original **gross**, **scholarship discount**, payments, credits, and earlier adjustments.
- Example: $70 weekly charge + $20 scholarship → family obligation **$50**. Absence credit is **$50 net** (reverse $70 charge **and** reverse $20 discount, or post a $50 credit with a linked discount reversal). Never a $70 net credit on a $50 obligation.
- **No automatic cash or card refunds.** Credits change the household ledger. Refunds remain a separate Jakera-approved payment action.
- Execute only after authorized approval and **immediate pre-execution revalidation** (same snapshot_hash / stale rules as [`APPROVALS.md`](APPROVALS.md)).

## Existing absence-charge alerts

Live helper `get_absence_charge_alerts()` currently returns `feature_enabled: False`. Demo seed in `demo_data.ABSENCE_CHARGE_ALERTS` shows after-school families with 0 attendance days and charges to review, and notes summer camp as registered-week (no absence alerts).

Design: replace the stub with the checks above, site-scoped, Task Center / reconciliation workspace, **no auto-waive**. `waive_absence_charge` today only stores a waiver row — future execute path must post linked ledger credits, not a silent skip.

## Timing

Run after the program week is complete (after Friday dismissal or next business morning). Never mid-week auto-credit. Independent of `PORTAL_BILLING_SCHEDULER`.
