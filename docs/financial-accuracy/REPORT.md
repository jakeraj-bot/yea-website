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

Unposted older months stay `status=review` and are excluded from eligible-to-post totals. Discount is **not** invented. Amount is labeled a **gross copay estimate — not a confirmed net family obligation**. Aggregate “Needs review” is the sum of those gross estimates only.

### Two 4Cs plans on the same child reused contract weeks in preview

Contract weeks live on the child’s authorizations, not on the billing plan. Posting marks `parent_posted` globally, so a second 4Cs plan (primary + additional, or two overlapping 4Cs targets) cannot bill the same week twice.

Dry-run consumption was per `_MutableChargeTarget`. Two due 4Cs plans could both preview the same weeks and overstate eligible-to-post.

Correction: preview shares an in-memory week-id set **per child** across primary, additional, catch-up, and future-estimate walks. Invalid dual-4Cs configurations no longer inflate posting totals. Mixed private + 4Cs is unchanged (different charge kinds). No new funding policy was invented.

### F-02 — Overlapping monthly 4Cs review periods duplicated Needs Review

Shared week-id consumption applies to **would-post / zero-copay** periods. Older unposted monthly review rows are emitted per target (`older_emitted` is local to each `_walk_due_periods` call). Two monthly 4Cs plans on the same child therefore each listed the same October and November contract weeks.

Synthetic reproduction (preview date November 30, weekly copay $26.50):

| | Amount | Kind |
|--|------:|------|
| October older gross copay | $132.50 | review / gross estimate |
| November older gross copay | $106.00 | review / gross estimate |
| **Correct Needs Review** | **$238.50** | unique contract-week pks |
| **Incorrect displayed amount (before)** | **$477.00** | $238.50 × two plans |
| Eligible December net (scholarship $10 / $26.50) | **$40.00** | unchanged; weeks already shared |

Failing regression before the correction: `Decimal('477.00') != Decimal('238.50')`.

Correction: each older review row carries `review_weeks` (`id` + parent amount). `allocate_unique_review_amounts` counts each contract-week pk **once** in the current row set, keeps a detail row for every related billing plan, and records `related_plan_ids`. Dedup is by week id, not by dollar amount, month label, child name, or cadence. Filtered previews re-allocate so a program/plan filter still shows the unique weeks present in that subset. Eligible-to-post is unchanged. Preview still does not write.

### F-02B — Stale overlap explanations after reallocation

`allocate_unique_review_amounts` previously **appended** related-plan and $0.00 overlap notes to `reason`. A later filter (for example before-care only) correctly reassigned October $132.50 and November $106.00 to the remaining rows, but those rows still said the amount was $0.00 because the weeks were already counted, and `related_plan_ids` could be empty while the reason still named another plan.

Correction: each review row stores `review_base_reason` (the original business / gross-estimate warning). Every allocation rebuilds `reason`, `related_plan_ids`, and overlap notes from that base plus the **current** unique-week result:

- Full overlap in this row set → $0.00 amount and the duplicate-week explanation.
- Partial overlap → remaining unique weeks, with a remaining-weeks explanation (never a $0.00 explanation next to a positive amount).
- No other plans in the current set → empty `related_plan_ids` and no related-plan sentence.
- Legitimate $0 copay weeks that this row uniquely owns → $0.00 amount, original warning kept, no duplicate-week explanation.

Unique-week totals stay **$238.50** review / **$40.00** eligible December net. Preview remains read-only.

### Test-only — HTML proposed-amount parser (no production change)

Independent review of `05265859d31e0a4cd8855c88d273d55a98550a43` confirmed F-02 / F-02B amounts and reasons across synthetic combinations. One automated-test weakness remained:

`test_rendered_html_amounts_and_reasons_agree` collected every `$` from the complete HTML row and treated `amounts[-1]` as the proposed amount. On a Needs-review row the last dollar can be a stale overlap note (`amount is $0.00 because…`) rather than the Proposed cell (`$132.50`).

Correction (tests only; production calculations, templates, and billing behavior were not changed):

1. Proposed amount is taken from `td.portal-cell-amount` index 3 (Original / Discount / 4Cs copay / Proposed), before any `<p>` note inside that cell.
2. Explanatory notes are parsed only from the Review / reason cell.
3. The live HTML test asserts that the expected review rows were actually rendered (4 unfiltered, 2 before-care, 2 after-care) and inspected.
4. Negative fixture: Proposed **$132.50** with an incorrect **$0.00** overlap explanation. Naive last-`$` scanning still yields `$0.00`; the cell parser yields `$132.50`; `review_html_amount_agrees_with_reason` is **False** and the assertion rejects the fixture.

Existing F-02 and F-02B regressions are preserved.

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

| ID | Scenario | Independent expected | Preview after F-02 |
|----|----------|----------------------|--------------------|
| R1 | Two monthly 4Cs plans, identical older weeks | Review $238.50, eligible $40.00 | $238.50 / $40.00 (was $477.00 / $40.00) |
| R2 | Partial overlap of week ids 11–13 and 13–14 | Unique sum $106.00 | $79.50 + $26.50 |
| R3 | Distinct sequential auths ($26.50 Oct, $20.00 Nov) | Review $212.50, eligible Dec $80.00 | same; not collapsed to one copay |
| R4 | Distinct week ids with the same $26.50 amount | $53.00 | both weeks kept |
| R5 | Two households + sibling in first household | Review $715.50, eligible $120.00 | children not merged |
| R6 | Weekly / biweekly dual 4Cs | No monthly review rows | review $0.00 |
| R7 | Filtered before-care / page size 1 / repeat GET | Review still $238.50 | totals from filtered unique weeks |
| R8 | Future Dec 31 monthly 4Cs | Future estimate; no older review | eligible still $40.00 for the due child |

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

### New Year week — known discrepancy, later policy correction

Jakera confirms: the Thursday of the program week owns the month, **including New Year transitions**. Month ownership is not the same as billable-week eligibility.

**CC Week 17, December 28, 2026–January 1, 2027** is fully closed and nonbillable. Thursday is December 31. Calendar ownership under the confirmed Thursday rule is **December**. It generates **no tuition**.

Existing code still treats a week that *crosses New Year* as **January** (`default_month_key_for_span`). That is a documented discrepancy. This PR does not change historical periods or stored schedules.

| | Thursday rule (confirmed) | Existing engine (unchanged) | Closed CC Week 17 |
|--|--|--|--|
| Open crossing week | December | January | n/a |
| Closed CC Week 17 | December, $0 | January, $0 | Not in either month’s billable list |

When the week is closed, both month assignments produce $0 tuition. The ownership bug only changes which month an *open* crossing week is billed in. Correct that in a later independently reviewed PR.

Existing calendar generation omits fully closed weeks from billable CC numbering, so after the closure the following week’s number advances. That is current billable-week behavior, not a silent policy change.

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
2. Supervisor selects a **contiguous prefix** of missed periods, or documents a decision to **waive, defer, or investigate** an earlier period. Silent schedule skipping is rejected.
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

## 7. Confirmed owner policies (this PR vs later)

Jakera confirmed the following. This PR **preserves** existing matching behavior and **does not** implement new schedule, rate-entry, attendance-credit, or override workflows.

### Advance billing (existing monthly behavior is correct)

All tuition is billed in advance.

- Weekly Thursday posting for the **following** service week.
- Biweekly Thursday posting for upcoming applicable service periods.
- Monthly last-calendar-day posting for the **following** month (11/30 → December). Preserve this.

### Monthly ownership

Thursday of the program week owns the month, including New Year. Closed weeks are nonbillable even when they have a Thursday in the month. See §3 for the existing New Year exception.

### Attendance (future reconciliation; not implemented here)

For standard school-year tuition:

- At least one day attended in the applicable program week → **full** weekly tuition.
- Confirmed absence for the entire eligible week → **no** tuition.
- Partial attendance is **not** prorated.
- Fully closed program weeks are nonbillable.
- Drop-in remains pay as you go.
- Summer registered-week billing remains separate.
- 4Cs must respect subsidy and authorization rules.

Because billing is in advance, attendance corrections happen through **subsequent reconciliation**. Missing attendance is not proof of absence.

### Existing schedules

Thursday is the default for weekly and biweekly plans. Existing alternative schedules will be reviewed; approved exceptions may remain. **Do not mass-update schedules.**

### Biweekly rates

Future plan setup accepts the weekly rate and calculates the two-week amount, with authorized overrides. **Never automatically double existing stored biweekly period amounts.**

### Scholarships and special charges

Scholarships belong with the applicable regular rate and billing plan. Preserve current **proportional** posting (`parent_copay_after_scholarship`) in this PR.

Future: optional scholarship application when entering a **manual or missed tuition** charge (gross, scholarship, discount, and net reviewed together). Do not auto-apply a scholarship to unrelated special fees.

Future override types (document now, implement later):

- **Gross charge override:** replace the calculated gross; scholarship ratio still applies unless staff uncheck scholarship.
- **Final family obligation override:** replace the net; record the implied discount or waiver with reason/audit. Do not silently skip scholarship.

### Catch-up

Retain the eight-period manual cap and eight-day unattended stale-charge safeguard. Future selective catch-up is chronological, with documented waive / defer / investigate decisions. No silent schedule skipping.

---

## 8. Absence-charge alerts — current capabilities (not expanded)

| Surface | Current behavior |
|--|--|
| Demo dashboard | `ABSENCE_CHARGE_ALERTS` in `portal/demo_data.py`: sample “zero attendance last week” rows, after-school enabled, summer registered-week programs excluded. |
| Live dashboard | `get_absence_charge_alerts()` returns `feature_enabled=False`, empty families. **Not wired to attendance or the billing engine.** |
| Waive action | `waive_absence_charge` stores `PortalWaivedAbsenceCharge` by family slug, child name, week label, and charge description. Unique together prevents a second waive of the same row. Does **not** post a ledger credit, reverse a charge, or consult scholarships. |
| Billing engine | Recurring preview/post does **not** read attendance, waived-absence rows, or these alerts. Advance billing is independent of attendance. |

Limitations: no confirmed-absence vs missing-record distinction; no plan/cadence awareness; name/slug matching rather than child/plan ids; no duplicate-credit guard against ledger; no 4Cs authorization check; waive is a flag, not a financial posting.

Do **not** implement the comprehensive attendance audit engine in this PR.

---

## 9. Attendance reconciliation — later independent synthetic plan

Distinguish **existing behavior**, **verified defects**, **confirmed new policy**, and **future functionality**. Do not change production records.

| ID | Scenario | Independent expected (confirmed policy) | Existing engine today | Future |
|--|--|--|--|--|
| A1 | Attends five days | Full weekly tuition | Advance charge already posted; no attendance lookup | No credit |
| A2 | Attends one day | Full weekly tuition (not prorated) | Same | No credit |
| A3 | Confirmed full-week absence | Zero applicable weekly tuition | Charge remains unless staff credit | Weekly net credit after confirmation |
| A4 | Missing attendance records | Investigation, not automatic credit | No alert in live mode | Task Center investigation |
| A5 | Entire program week closed | Zero tuition | Already excluded from billable weeks | Keep |
| A6 | Monthly plan, one absent week | Credit that week’s net (rate × 1, then scholarship) | No auto credit | Month-level credit of one week |
| A7 | Biweekly plan, one absent week | Credit that week’s net | No auto credit | Period-level weekly credit |
| A8 | Before-care attendance differs from after-school | Plan-specific | Plans already separate; attendance is not | Per-plan attendance |
| A9 | Scholarship on absent week | Reverse the **net** family obligation, not the gross | No auto reverse | Reverse charge+discount as a pair |
| A10 | Previously applied credit | Prevent duplication | Waive table is independent of ledger | Ledger-aware duplicate guard |
| A11 | Later attendance correction after credit | Flag for authorized review | None | Do not silently re-charge |
| A12 | Summer registered week | Preserve existing registered-week policy | Demo alerts exclude summer | Keep separate |
| A13 | Drop-in attendance | Existing drop-in pay-as-you-go | Drop-in is not recurring tuition | Keep |
| A14 | 4Cs attendance and copay | Respect authorization and agency policy | Copay from contract weeks, not attendance | Agency rules before any credit |

---

## 10. Remaining financial policy implementation (not this PR)

Confirmed but not implemented here:

1. Thursday-based monthly ownership **correction**, including New Year (CC Week 17 2026–27 stays closed/$0; open crossing weeks move from January to December).
2. Weekly-rate biweekly entry for **new** plans; never auto-double stored amounts.
3. New-plan Thursday / last-calendar-day defaults.
4. Legacy plan read-only migration assessment (see §6).
5. Authorized billing overrides (gross vs final-obligation) with reason/audit.
6. Combined manual/missed tuition charge + optional scholarship form.
7. Attendance-to-billing reconciliation (see §9).
8. Approved credits and reversals, including scholarship-aware nets and duplicate prevention.
9. Selective manual catch-up with documented waive/defer/investigate.
10. Task Center and supervisory approval integration (PR #165 track).

Still open (do not invent a rule):

- Existing non-Thursday private weeklies: review; approved exceptions may remain.
- Gross override vs skipping scholarship on special charges.
- Half-day / partial-week tuition (current: no pro-rate).

---

## 11. Recommended later independently reviewed PRs

Keep these **separate** from this preview-accuracy PR:

1. Thursday monthly ownership correction, including New Year.
2. Weekly-rate biweekly entry + new-plan schedule defaults.
3. Legacy plan read-only migration assessment.
4. Authorized billing overrides (gross vs final obligation).
5. Combined manual charge and scholarship workflow.
6. Attendance-to-billing reconciliation + approved credits/reversals.
7. Selective manual catch-up.
8. Task Center and supervisory approval (with PR #165; not this branch).

---

## 12. Files changed (implementation)

- `portal/billing_services.py` — 4Cs preview discount; private-pay ratio; shared in-memory 4Cs week consumption across targets; review gross-estimate labeling; unique contract-week review allocation (`allocate_unique_review_amounts`) that rebuilds allocation notes from `review_base_reason`
- `portal/agency_weeks.py` — optional `exclude_week_ids` on child period selectors
- `portal/billing_preview.py` — child-level week sharing into future estimates; gross-estimate labels and review totals; re-allocate unique review amounts after filter/before pagination; preserve `review_base_reason`
- `portal/billing_scheduler.py` — forwards shared preview week ids
- `templates/portal/admin/member_billing.html` — review totals labeled as gross estimates, not amounts owed
- `portal/tests/test_financial_accuracy.py` — independent scenarios, including overlapping monthly review and Proposed-cell HTML parsing (stale `$0.00` notes are not treated as the proposed amount)
- `portal/tests/test_recurring_billing_preview.py` — F-01 and review-total regressions
- `.github/workflows/ci.yml` — include the new module in the PostgreSQL job
- `docs/financial-accuracy/REPORT.md` — this document

---

## 13. F-02 / F-02B local verification (synthetic only)

- Overlapping monthly review class: 9 tests OK (includes the original $477.00 → $238.50 case).
- F-02B stale-reason class: 8 tests OK (filter/reallocate, reversed order, repeat, partial overlap, legitimate $0 copay, pagination, rendered HTML, negative $132.50 / stale $0.00 fixture).
- SQLite `portal.tests.test_financial_accuracy` + `portal.tests.test_recurring_billing_preview`: **76 OK**.
- SQLite full suite: **1202 tests, OK (2 skipped)**.
- PostgreSQL targeted CI module list: **330 tests, OK**.
- Preview GET / dry-run snapshot: ledger, plans, `parent_posted`, billing runs, and scheduler locks unchanged.
- Posted December ledger for the dual-monthly scholarship fixture remains **$40.00**; October/November review rows are not posted.
