# Financial accuracy corrections — independent review package

Base: `main` at the commit this branch was cut from (PRs #163 and #164 preserved).  
PR #165 (`cursor/portal-redesign-phase1-c466`) was read at `e7c4989` for reference only and is not in this branch.

This package corrects verified preview/posting discrepancies. It does **not** implement weekly-rate biweekly billing, Thursday/month-end schedule defaults, authorized-override workflow, selective catch-up, Task Center, unified portal, or production data changes.

Synthetic records only. `PORTAL_BILLING_SCHEDULER` is not enabled.

---

## 1. Confirmed defects and corrections

### F-01 — 4Cs scholarship omitted from recurring preview (High)

| | |
|--|--|
| **Example** | Gross copay $26.50, scholarship family portion $10.00 |
| **Independent expected net** | $26.50 × $10.00 / $26.50 = **$10.00**, discount **$16.50** |
| **Before** | Preview `amount` $26.50, empty `discount`, `final_amount` $26.50 |
| **Posting (unchanged, already correct)** | Charge $26.50, discount −$16.50, ledger net $10.00 |
| **After** | Preview discount $16.50, `final_amount` $10.00, eligible-to-post totals match posted ledger net |

Correction: `_4cs_period_row` now applies `active_scholarship_for_plan` + `parent_copay_after_scholarship` on would-post / posted rows. Future estimates (`preview_plan_charge`) and catch-up walks (`_walk_due_periods`) share that path.

### Private-pay preview used a flat discount; posting uses a ratio

Posting already computes `family_pays = round(gross × parent_amount / full_rate, 0.01)` via `parent_copay_after_scholarship`. Preview used `full_rate − parent_amount` (× week count on monthly). Those match only when the charged amount equals the scholarship full rate (or `full_rate × weeks` on monthly).

Independent example (weekly stored amount $80, scholarship full $70 / parent $25):

| | Gross | Discount | Net |
|--|------:|--------:|----:|
| **Expected (ratio)** | 80.00 | 51.43 | 28.57 |
| **Old preview (flat)** | 80.00 | 45.00 | 35.00 |
| **Posting** | 80.00 | 51.43 | 28.57 |
| **New preview** | 80.00 | 51.43 | 28.57 |

Monthly example (weekly rate $70 × 4 weeks = $280, scholarship full $80 / parent $20):

| | Gross | Discount | Net |
|--|------:|--------:|----:|
| **Expected (ratio)** | 280.00 | 210.00 | 70.00 |
| **Old preview (flat × weeks)** | 280.00 | 240.00 | 40.00 |
| **New preview / posting** | 280.00 | 210.00 | 70.00 |

Posting math is unchanged. Preview now uses the same ratio.

### 4Cs biweekly catch-up preview reused the same contract weeks

Actual posting marks `parent_posted` after each period. Dry-run catch-up did not, so each biweekly preview period selected the same first two unposted Mondays.

Correction: `_MutableChargeTarget` tracks consumed week ids in memory and passes them as `exclude_week_ids` into the child period selectors. Database flags are not written.

### Older 4Cs monthly review rows

Unposted older months stay `status=review` and are excluded from eligible-to-post totals. Discount is **not** invented. Amount is labeled a **gross copay estimate**.

---

## 2. Independent calculation results

Scholarship policy used for expected values (not “engine matches itself”):

```
family_pays = ROUND_HALF_UP(gross × parent_amount / full_rate, 0.01)
discount    = gross − family_pays
```

| ID | Scenario | Gross | Discount | Net | Ledger |
|----|----------|------:|--------:|----:|--------|
| S1 | Weekly 4Cs scholarship | 26.50 | 16.50 | 10.00 | charge +26.50, discount −16.50 |
| S2 | Biweekly 4Cs (two $26.50 weeks) | 53.00 | 33.00 | 20.00 | same ratio on period total |
| S3 | Uneven ratio $26.50 of $70 / $25 | 26.50 | 17.04 | 9.46 | 26.50 × 25 / 70 |
| S4 | Weekly private, amount = parent $50, full $70 | 70.00 | 20.00 | 50.00 | charge full rate, then discount |
| S5 | Weekly private, stored $80 ≠ full $70 / $25 | 80.00 | 51.43 | 28.57 | ratio on stored amount |
| S6 | Biweekly private stored $140, full $70 / $50 | 140.00 | 40.00 | 100.00 | stored amount is **not** doubled |
| S7 | Monthly Sep 2026, $70 × 4, full $70 / $50 | 280.00 | 80.00 | 200.00 | |
| S8 | Monthly Sep 2026, $70 × 4, full $80 / $20 | 280.00 | 210.00 | 70.00 | |
| S9 | Oct 2026, $70 × 5 | 350.00 | — | 350.00 | before scholarship |
| S10 | Legitimate $0 4Cs copay | 0.00 | — | 0.00 | `zero_copay`, not missing-plan |
| S11 | Expired scholarship on charge date | 26.50 | 0.00 | 26.50 | no discount row |
| S12 | Scholarship start after charge date | 26.50 | 0.00 | 26.50 | no discount row |
| S13 | After-care scholarship, before-care extra | 70.00 / 20.00 | 20.00 / 0 | 50.00 / 20.00 | plan-specific |
| S14 | Mixed: private $70 + 4Cs net $10 | 96.50 | 16.50 | 80.00 | two plans |
| S15 | Stripe $70 @ 2.9% + $0.30 | tuition 70.00 | fee 2.33 | AR −70.00 | fee excluded from balance |
| S16 | Pay $70 then refund $20 | — | — | household 60.00 after $110 charges | refund increases AR |
| S17 | Scheduler vs manual on 13-day overdue weekly | — | — | — | scheduler skips; command up to 8 periods |
| S18 | Duplicate “Jordan Jacobs” in two families | — | — | — | distinct family_id / child_id / plan_id |

Review-required older 4Cs months: gross estimate only; not in `posting_amount`.

---

## 3. Monthly billing validation (Thursday ownership)

The existing engine **already implements** Thursday-based month ownership for school-year weeks (`thursday_of_program_week`, `default_month_key_for_span`, `numbered_weeks_for_month`). It was not rewritten.

At $70/week, before program closures:

| Month | Calendar Thursdays | Engine billable weeks | Gross |
|-------|-------------------:|----------------------:|------:|
| Sep 2026 | 4 | 4 | $280 |
| Oct 2026 | 5 | 5 | $350 |
| Apr 2027 | 5 | 5 | $350 |
| Feb 2024 (leap, Thu 2/29) | 5 | n/a in 2026–27 year | Thursday 2/29 → February |
| Feb 2025 / 2027 (non-leap) | 4 | 4 in 2027 | |

Week of 9/28/2026–10/2/2026 has Thursday 10/1 → **October** (first October week). Correct.

Month-end posting dates already bill the **following** month (`billing_month_date_for_charge`: 11/30 → December, 12/31 → January). Mid-month dates bill that month. Last-day default (`charge_month_day=0`) already exists. Do not auto-change stored schedules in this PR.

Closed weeks: calendar Thursday count and billable program weeks are different. A fully closed October week drops billable count 5 → 4 ($350 → $280). Partial-week amount policy is unchanged (weekly copay is not pro-rated by remaining days unless already encoded).

### New Year week — do not silently change

Week of 12/28/2026–1/1/2027 has **Thursday 12/31/2026**. Jakera’s Thursday rule assigns that week to **December**. Existing code treats a week that crosses New Year as **January** so “December is not padded with January days.”

Engine result with that exception: December 2026 **4** billable weeks; January 2027 **5** (gains the crossing week). Pure Thursday counts: December **5**, January **4**.

**Question for Jakera:** Should the New Year-crossing week follow the Thursday rule (December) or keep the documented January exception? This PR does not change it.

---

## 4. Safeguards preserved

- GET / preview helpers do not create or update ledger rows, plans, `parent_posted` flags, billing runs, or scheduler locks (`operational_billing_snapshot`).
- Stable `family_id` / `child_id` / `plan_id` on preview rows.
- Duplicate skip when `last_auto_charge_date == next_charge_date`.
- Plan-specific scholarship assignment; legacy rows apply to the primary plan only.
- Authorization coverage, suspension, withdrawal / `billing_cleared` exclusions.
- Scheduler lock + 8-day unattended stale skip + 1 period; manual catch-up max 8 periods.
- AI Administrative Assistant can preview, cannot post.
- Parent accounts cannot open the admin preview.
- Household ledger sum is the canonical family balance; child FIFO is supplementary.
- Stripe `fee_amount` is not tuition AR.
- Historical ledger descriptions are not rewritten.

---

## 5. Manual catch-up — current behavior and future selective posting

### Current behavior (retained)

- Unattended scheduler: one period, skip if `next_charge_date` is more than 8 days before today.
- Manual / command: up to **8** eligible periods per plan, chronological by advancing `next_charge_date`.
- Charge date is the plan’s scheduled date, not “today.”
- Scholarships use the **charge date** for eligibility.
- 4Cs posting marks contract weeks `parent_posted`; preview now models that in memory.
- Already-posted dates skip (`last_auto_charge_date`).
- Older unposted 4Cs months are review rows, not auto-substituted.

### Future selective catch-up (proposal only — not implemented)

**Do not** post a later missed period while leaving an earlier eligible period unposted on the same plan. That would skip an obligation, leave `next_charge_date` behind the posted date, and invite duplicates when the earlier period is later posted.

Safe approach:

1. Task Center lists missed periods from the same dry-run walk used today (read-only).
2. Supervisor selects a **contiguous prefix** of missed periods, or explicitly confirms skipping an earlier period with a documented reason (special arrangement). Skipping without that reason is rejected.
3. Execution posts selected periods in chronological order inside one locked transaction, using the existing `_walk_due_periods(..., persist=True)` primitives filtered to the chosen posting dates.
4. After posting date D, `last_auto_charge_date` becomes D and `next_charge_date` becomes the existing cadence successor. Intermediate unselected earlier dates must not remain as `next_charge_date`.
5. 4Cs: only mark `parent_posted` on weeks included in posted periods. Review-required months stay out of the selectable set until reviewed.
6. Duplicate guard remains `last_auto_charge_date == charge_date` plus existing week flags.
7. Audit: who approved, which periods, amounts, scholarship ids, reason.

Wire this to Task Center and supervisory approval in a later PR. Do not add a “post any subset” control that can jump the schedule.

---

## 6. Existing-plan migration assessment (read-only)

Newly confirmed policy (later enhancement PR, not this one):

- Weekly default post day Thursday; amount = weekly tuition for the following service week.
- Biweekly default Thursday on the two-week cycle; **enter weekly rate**, charge = weekly × billable weeks in the period; authorized override may replace the calculated amount; **never auto-double stored biweekly amounts**.
- Monthly default last calendar day; weeks by Thursday ownership; auto week counts and descriptions.
- Special arrangements: documented reason + audit history.

### What exists today (compatibility)

| Field | Current meaning | Migration risk |
|-------|-----------------|----------------|
| Weekly `billing_amount` | Period amount (usually the weekly rate) | Low if it already equals weekly tuition |
| Biweekly `billing_amount` | **Flat period amount** covering two CC weeks | High if a later PR treats it as a weekly rate |
| Monthly `billing_amount` / `weekly_rate` | Weekly rate; engine multiplies by week count | Already matches desired monthly semantics |
| `charge_weekday` | Staff-chosen; 4Cs weekly defaults to Thursday | Non-Thursday private weeklies are not assumed wrong |
| `charge_month_day` | 1–31, or `0` = last day | Last-day posts already bill the **next** month |
| Additional plans | Separate rows, own scholarship FK | Must stay plan-specific |
| 4Cs plans | Authorization-driven copay, not private rates | Must remain authorization-driven |
| Scholarships | `full_rate` / `parent_amount` / dates / plan FK | Ratio already used on post |

### Compatibility approach (no production writes)

1. Read-only report: cadence, stored amount, `weekly_rate`, weekday, month-day, scholarship, 4Cs vs private, last/next charge dates.
2. Classify biweekly rows: `billing_amount ≈ 2 × weekly_rate` vs other (likely special arrangement) vs weekly_rate missing.
3. **Never** multiply existing biweekly amounts automatically.
4. New plans can use weekly-rate × weeks after a later policy PR; existing rows keep stored period amounts until staff confirm.
5. Default weekday/month-day apply to **new** plans only unless staff opt in.
6. 4Cs rows stay on contract-week copays.

---

## 7. Remaining questions for Jakera

1. **New Year week:** Thursday 12/31/2026 vs existing January exception (see §3).
2. **Last-day monthly post:** 11/30 currently bills **December**. Confirm that is intended when the default post date is the last calendar day.
3. **Private weekly weekday:** Default Thursday for new plans is confirmed; may existing non-Thursday private weeklies remain?
4. **Stored amount ≠ scholarship full rate:** Preview now matches posting (ratio on the stored charge). Should an authorized override skip scholarship, or keep the ratio?
5. **Partial weeks / half days:** Current policy does not pro-rate weekly copay for remaining school days (half days stored only). Confirm.
6. **Selective catch-up:** Confirm contiguous-prefix + documented skip (see §5) before implementation.

---

## 8. Recommended later independently reviewed PRs

1. **Policy enhancement:** weekly-rate biweekly entry, Thursday/last-day defaults for **new** plans, authorized override with reason/audit, read-only migration report. Do not auto-double biweekly amounts.
2. **Selective catch-up** after Task Center + supervisory approval exist.
3. Unified portal / Task Center / security architecture / visual redesign remain on the PR #165 track — not this branch.
4. New Year week ownership only after Jakera answers §7.1.

---

## 9. Files changed (implementation)

- `portal/billing_services.py` — 4Cs preview discount; private-pay ratio; in-memory 4Cs week consumption; review gross-estimate labeling
- `portal/agency_weeks.py` — optional `exclude_week_ids` on child period selectors
- `portal/billing_preview.py` — surface gross-estimate label
- `templates/portal/admin/member_billing.html` — gross-estimate note
- `portal/tests/test_financial_accuracy.py` — independent scenarios
- `portal/tests/test_recurring_billing_preview.py` — F-01 regression
- `.github/workflows/ci.yml` — include the new module in the PostgreSQL job
- `docs/financial-accuracy/REPORT.md` — this document
