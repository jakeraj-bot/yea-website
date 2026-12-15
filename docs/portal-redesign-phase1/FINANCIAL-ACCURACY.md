# YEA Portal Billing — Independent Financial Accuracy Audit

**Scope:** Read-only review of `portal/billing_services.py`, `portal/billing_preview.py`, `portal/billing_scheduler.py`, `portal/agency_weeks.py`, `portal/models.py` (ledger/payment/plan), `portal/family_list.py`, `portal/processing_fees.py`, and encoding tests.  
**Verification method:** Policy formulas extracted from code comments and control flow; expected amounts computed by hand from those rules; compared to runtime behavior via Django shell scenarios (venv) **without** calling internal helpers as the definition of “truth.”  
**Date:** 2026-12-14

---

## 1. Policy layers (comments vs behavior vs gaps)

| Topic | CONFIRMED POLICY (code comments / tests) | CODE BEHAVIOR | UNRESOLVED / AMBIGUOUS |
|--------|------------------------------------------|---------------|-------------------------|
| Weekly 4Cs post day | Thursday post covers the **following** school week (`week_monday_covered_by_thursday`) | `_4cs_period_for_plan` / `parent_period_for_weekly_thursday_post_child` | Private weekly **default** Thursday; existing non-Thursday = read-only audit + approved exceptions |
| Private weekly CC weeks | `following_service_weeks_for_charge` uses **same Thursday → next Monday** rule as 4Cs | `program_weeks_covering_charge` → 1 week; charge **amount** = `billing_amount` (flat) | **Not** `weekly_rate × 1`; staff must set period amount. Biweekly is flat `billing_amount` for **2** CC weeks, not `2 × weekly` |
| Monthly private | Last day of **preceding** month → upcoming month; Thursday owns week including Dec/Jan; closed weeks excluded | `billing_month_date_for_charge` Nov 30 → Dec; `numbered_weeks_for_month` | CC WK 17 2026–27 must be nonbillable; 4Cs absence credits not auto-private |
| 4Cs amounts | Parent ledger = sum of `contract_week.parent_amount` only; agency rates separate | `period_parent_total` / `_period_from_remaining_weeks` | Variable daily copay tiers (`use_variable_rates`) — logic exists but field-level audit not exhaustively traced |
| Expired 4Cs | No covering profile → skip period, **advance** schedule (do not clear plan) | `agency_profile_covering`; missing period → `_advance_4cs_schedule` | Staff may see “skipped” while calendar still shows overdue `next_charge_date` until advanced |
| Zero copay | Legitimate when auth says $0; marks `zero_copay`, still advances / marks posted | `_post_4cs_copay_period` | Eligibility query still allows `billing_amount=0` if `has_4cs` |
| Scholarships (private) | Charge `full_rate` when plan amount empty or equals `parent_amount`; discount via ratio on charge | `_post_plan_scholarship_discount` → `parent_copay_after_scholarship` | Preview uses flat `(full − parent)` or `× week_count` for monthly — matches post when charge = `full_rate × weeks` |
| Scholarships (4Cs) | Ratio applied to **copay period amount**; agency weeks unchanged | Tests: $26.50 copay → $16.50 discount → $10 net | **Preview omits discount** on 4Cs rows (see Finding F-01) |
| Duplicate auto charge | Skip when `last_auto_charge_date == next_charge_date` | Regular + 4Cs paths | Re-posting after manual delete of ledger row does not reset `last_auto_charge_date` — manual correction gap |
| Suspension / withdrawal | `family.is_suspended`, inactive child, `billing_cleared` → no recurring post | Filters on due queries + `child_can_receive_recurring_charges` | Withdrawal preserves ledger; plans snapshotted elsewhere — billing restart policy is operational |
| Scheduler vs admin | Scheduler: **1 period**, skip if `next_charge_date` **> 8 days** before `today` | `_scheduler_limits` | Admin/command: up to **8** periods per run; catch-up can post 6+ weeks in one command (verified in shell) |
| Family balance | `Sum(ledger.amount)`; **Stripe `fee_amount` excluded** | `household_ledger_totals` | Child column uses FIFO allocation; **≠** sum of child balances in general |
| Refunds | Ledger `refund` rows **positive** → increase amount owed | `refund_family_payment`, `post_check_refund` | Card refund ledger line is household-level (`child_name=""`) |
| Rounding | Money quantized to `0.01`, `ROUND_HALF_UP` for scholarship split and Stripe fee | `_parse_amount`, `parent_copay_after_scholarship`, `calculate_card_processing_fee` | FIFO split uses `ROUND_DOWN` on shares — last child gets penny |

---

## 2. Formulas extracted from code (implementation truth)

### 2.1 Ledger / balance

- **Household balance:** `Σ PortalLedgerEntry.amount` per family (`household_ledger_totals`). Payments/credits/discounts negative; charges/membership positive; refunds positive.
- **Displayed running balance (billing UI):** same sum order as charges − payments − credits − discounts; fees in separate column (`attach_ledger_running_balances`).
- **Child “amount owe” (reports):** FIFO on dated entries; unlabeled payments apply to oldest charges (`fifo_allocate_family_entries`).
- **Stripe fee:** `fee = (amount × percent / 100 + flat).quantize(0.01, ROUND_HALF_UP)`; stored on `PortalPayment.fee_amount`; **not** added to ledger balance.

### 2.2 Private recurring tuition

- **Weekly / biweekly charge amount:** `target.billing_amount` (single line per period).
- **Weeks in description:** `program_weeks_covering_charge(charge_date, cadence)` → 1, 2, or month’s CC weeks.
- **Monthly charge:** `amount = weekly_rate × len(numbered_weeks_for_month(year, month))`, quantized `0.01`.
- **Next date (private):** monthly → next month-day; biweekly → `current + 14 days`; weekly → next `charge_weekday` or `+7`.
- **Scholarship on post:** charge amount `C`; discount `D = C − round(C × parent_amount / full_rate, 0.01)`; ledger net `C − D`.

### 2.3 4Cs parent copay

- **Weekly period:** Monday of week = `week_monday_covered_by_thursday(most_recent_thursday(post_date))`; bill contract weeks with that Monday; amount = `Σ week.parent_amount` for included weeks.
- **Biweekly:** next up to 2 billable unposted contract weeks (child-aware path groups by Monday).
- **Monthly:** month from `billing_month_date_for_charge(charge_date)`; older unposted months → `review` rows, not substituted.
- **Advance 4Cs schedule:** weekly → `next_thursday_after`; biweekly → `+14 days`; monthly → `next_plan_charge_date`.
- **Scholarship:** same ratio formula on copay period total.

### 2.4 Scheduler

- `source == "scheduler"` → `max_periods = 1`, `stale_days = 8`.
- Else → `max_periods = 8`, no stale skip.

### 2.5 Preview net (admin UI)

- `final_amount = amount − discount` (`billing_preview._net_amount`); **discount often empty for 4Cs**.

---

## 3. Synthetic scenarios (hand-expected vs code)

| ID | Scenario | Hand expectation | Code result | Match? |
|----|-----------|------------------|-------------|--------|
| S1 | 4Cs scholarship scale: copay $53, full $70, parent $25 | Family pays `53×25/70 = 18.93`, disc `34.07` | `parent_copay_after_scholarship` → 18.93 / 34.07 | Yes |
| S2 | Monthly Sep 2026, weekly $70, 4 billable weeks | $280 | `monthly_charge_details` → 280 | Yes |
| S3 | Stripe on $80 tuition @ 2.9% + $0.30 | Fee $2.62, total $82.62 | `calculate_card_processing_fee` | Yes |
| S4 | Private weekly $70 on 2026-12-10 | Charge $70 (not tied to week count) | `_preview_regular_plan_charge` → 70 | Yes |
| S5 | Monthly scholarship $50 full / $35 parent, Oct 2026 (5 weeks) | Gross $250, disc $15×5=$75, net $175 | Preview disc 75; post ratio on $250 → net 175 | Yes |
| S6 | 4Cs weekly with scholarship (26.50 / 10.00 net) preview UI | `final_amount` should be **10.00** | `_enrich_item` → **26.50** | **No** |
| S7 | Stale plan Nov 1 due, today Dec 10, weekly $70 | Admin catch-up: multiple periods; scheduler: skip | Command: 6× `would_post`; scheduler: `skipped` stale | Consistent with rules |
| S8 | Paid $100, refund $30 | Balance owed $30 | `family_balance` → 30 | Yes |
| S9 | Payment $50 with fee $1.75 on ledger line | Balance −$50 only | `family_balance` ignores `fee_amount` | Yes |

---

## 4. Structured findings

### F-01 — 4Cs scholarship not reflected in recurring preview totals

| Field | Value |
|--------|--------|
| **Affected** | Admin recurring billing preview, posting totals, parent-facing estimates if reused |
| **Severity** | **High** (overstates amounts for scholarship + 4Cs households) |
| **Expected (policy)** | Net family obligation after scholarship ratio on copay (e.g. $10.00). |
| **Actual** | `_preview_4cs_plan_charge` / `_4cs_period_row` set `amount` to gross copay; no `discount`; `final_amount` = gross. |
| **Reproduction** | Shell: 4Cs child with scholarship full 26.50 / parent 10.00; `preview UI final_amount` 26.50. Posted ledger correctly 26.50 − 16.50 = 10.00 (tests in `test_four_cs_agency_billing.py`). |
| **Files** | `billing_services.py` (`_preview_4cs_plan_charge`), `billing_preview.py` (`_net_amount`, `_enrich_item`) |
| **Correction** | Populate `discount` (or net copay) on 4Cs preview rows using `active_scholarship_for_plan` + `parent_copay_after_scholarship`. |
| **Before unified portal?** | **Yes** — UI must not show $16.50/week overstated collectable amounts. |

### F-02 — Private biweekly amount semantics vs CC week coverage

| Field | Value |
|--------|--------|
| **Affected** | Biweekly private plans |
| **Severity** | **Medium** (data entry / training; not arithmetic bug if staff understands) |
| **Expected (ambiguous)** | Either “$X per two weeks” or “2 × weekly rate.” |
| **Actual** | One charge of `billing_amount` covers **two** CC weeks in description; no auto-multiply by 2. |
| **Reproduction** | Biweekly $80 → charge 80 with `CC WK 16, CC WK 17`. |
| **Files** | `billing_services.py` (`_post_regular_plan_charge`), `agency_weeks.py` (`program_weeks_covering_charge`) |
| **Correction** | Document in UI; optional validation warning if `billing_amount != 2 × weekly_rate`. |
| **Before unified portal?** | **Yes** (copy/validation), not necessarily code change. |

### F-03 — Scheduler starvation on >8-day overdue plans

| Field | Value |
|--------|--------|
| **Affected** | Unattended scheduler |
| **Severity** | **Medium** (under-billing until staff intervenes) |
| **Expected** | Operations may expect slow catch-up; code explicitly refuses. |
| **Actual** | Scheduler skips stale; admin command posts up to 8 periods (6 observed for ~5 weeks overdue). |
| **Reproduction** | `preview_due_plan_charges(..., source="scheduler")` vs `source="command"` on stale child. |
| **Files** | `billing_services.py` (`_scheduler_limits`, `_stale_due_row`), `billing_scheduler.py` |
| **Correction** | Monitoring alert on stale rows; unified portal should surface stale prominently. |
| **Before unified portal?** | **Yes** for ops visibility; behavior may be intentional. |

### F-04 — Catch-up posting can create multiple ledger lines in one admin action

| Field | Value |
|--------|--------|
| **Affected** | Post due charges (command), plan save with `skip_due_post=False` |
| **Severity** | **Medium** (cash-flow timing; parent comms) |
| **Expected** | Hand audit: each missed Thursday = one period × rate. |
| **Actual** | Up to 8 sequential posts in one transaction loop. |
| **Files** | `billing_services.py` (`_walk_due_periods`, `ADMIN_MAX_PERIODS`) |
| **Correction** | Confirm YEA wants burst catch-up vs one-per-day; add confirmation in UI. |
| **Before unified portal?** | Recommended UX guardrail. |

### F-05 — Family balance vs child FIFO totals

| Field | Value |
|--------|--------|
| **Affected** | Multi-child families, household payments, membership |
| **Severity** | **Low** (documented in code comments) |
| **Expected** | Single household number on family; per-child for roster. |
| **Actual** | `family_balance` ≠ sum of `child_balance` when payments unallocated or membership unlabeled. |
| **Files** | `family_list.py` |
| **Correction** | Unified portal should label which number is shown. |
| **Before unified portal?** | **Yes** (UX clarity). |

### F-06 — Refunds increase ledger balance (positive entry)

| Field | Value |
|--------|--------|
| **Affected** | Stripe/check refunds |
| **Severity** | **Low** (correct for “amount owed” semantics) |
| **Expected** | Money returned → family owes again. |
| **Actual** | `refund` entry `amount > 0`. |
| **Files** | `billing_services.py` (`refund_family_payment`) |
| **Correction** | None if policy is gross AR; ensure parent copy explains. |
| **Before unified portal?** | Copy only. |

### F-07 — Duplicate skip tied to plan dates, not ledger contents

| Field | Value |
|--------|--------|
| **Affected** | Auto billing after manual ledger edits |
| **Severity** | **Medium** |
| **Expected** | Unclear: re-bill if charge deleted? |
| **Actual** | Skip if `last_auto_charge_date == charge_date` even if ledger charge missing. |
| **Files** | `billing_services.py` |
| **Correction** | Reconcile flag or reset guidance for staff. |
| **Before unified portal?** | Recommended support playbook. |

### F-08 — Monthly 4Cs “older unposted months” → review, not auto-posted

| Field | Value |
|--------|--------|
| **Affected** | 4Cs monthly cadence |
| **Severity** | **Medium** (revenue delay) |
| **Expected** | Staff must clear backlog explicitly. |
| **Actual** | `older` periods emitted as `status=review`; intended month only posted. |
| **Files** | `billing_services.py` (`_walk_due_periods`, `parent_period_for_monthly_from_date_child`) |
| **Correction** | Dedicated backlog workflow in portal. |
| **Before unified portal?** | **Yes** — surface review queue. |

### F-09 — Private monthly plan: entered amount is weekly rate, not monthly total

| Field | Value |
|--------|--------|
| **Affected** | Plan setup |
| **Severity** | **Low** (well-tested) |
| **Expected** | Staff enters per-week rate; system multiplies. |
| **Actual** | `_assign_plan_amount` sets `weekly_rate` for monthly label. |
| **Files** | `billing_services.py`, tests `test_monthly_weeks_billing.py` |
| **Correction** | UI labels (“weekly rate for monthly plan”). |
| **Before unified portal?** | **Yes** (labels). |

### F-10 — Stripe fee does not inflate outstanding balances

| Field | Value |
|--------|--------|
| **Affected** | Pay now, outstanding reports |
| **Severity** | **N/A (verified correct)** |
| **Expected** | Fee is parent cost, not tuition AR. |
| **Actual** | Confirmed in tests `test_overdue_balances.py`, `test_fifo_payment_oldest_charges.py`. |
| **Files** | `family_list.py`, `processing_fees.py` |
| **Correction** | None. |
| **Before unified portal?** | Preserve behavior. |

---

## 5. Tests as partial specification (not independent proof)

| Test module | What it encodes |
|-------------|-----------------|
| `test_monthly_weeks_billing.py` | Sep=4× weekly, Oct=5× weekly; scholarship on monthly schedule rows |
| `test_four_cs_agency_billing.py` | Daily×5 weekly copay; Thursday week mapping; biweekly sums; 4Cs scholarship ledger |
| `test_recurring_billing_preview.py` | Scheduler vs command stale; zero copay; totals exclude review |
| `test_billing_scheduler_safeguards.py` | Dry-run read-only; lock; 1-period scheduler execution |
| `test_membership_charge.py` | Default $20 membership on approve; waive at $0 |
| `test_overdue_balances.py` / `test_family_balances.py` | Ledger vs cached `PortalFamily.balance`; fees excluded |
| `test_account_balance_match_billing.py` | Roster “amount owe” vs billing FIFO |

Independent verification **confirms** tests align with hand math for scholarship ratio, monthly weeks, fees, and refunds; **contradicts** preview net for 4Cs scholarship (tests cover post, not preview net).

---

## 6. READ-ONLY schedule audit report (outline)

**Purpose:** Let finance/ops audit upcoming charges without mutating plans, ledger, contract-week flags, or scheduler locks.

### Suggested columns

| Column | Source / note |
|--------|----------------|
| Unit | `child.family.unit` |
| Family / slug | `PortalFamily` |
| Child | `PortalChild.name` |
| Plan role | Primary vs `sort_order > 1` |
| Program | `infer_program_key` / description |
| Billing type | Private / Scholarship / 4Cs |
| Cadence | weekly / biweekly / monthly |
| Next charge date | `next_charge_date` |
| Repeat rule | `plan_repeat_label` (weekday, month-day, Thursday for 4Cs weekly) |
| Amount shown | `effective_plan_amount` (4Cs: covering auth copay) |
| Preview amount (read-only) | `preview_plan_charge` or `preview_due_plan_charges` **with F-01 fix for 4Cs net** |
| Service period | `service_period` / CC WK list |
| Auth status | covering / expired / missing (`agency_profile_covering`) |
| Stale flag | `next_charge_date < today − 8` |
| Suspended / withdrawn | family `is_suspended`, child `is_active`, `billing_cleared` |
| Duplicate risk | `last_auto_charge_date == next_charge_date` |
| Scheduler action | Would post / skipped stale / zero copay / review |

### Filters

- Unit, cadence, billing type, due window (`<= today`, stale only, future only)
- Exception kinds (mirror `billing_preview.EXCEPTION_LABELS`)
- “Non-Thursday next date” where cadence is weekly 4Cs or private with `charge_weekday != 3`
- Amount zero vs 4Cs legitimate zero

### Distinguish intentional non-Thursday vs errors

| Pattern | Likely intentional | Likely error |
|---------|-------------------|--------------|
| 4Cs weekly + `charge_weekday=3` + next date is Thursday | Yes | |
| 4Cs weekly + next date Wednesday | | Mis-synced schedule |
| Private weekly + staff-chosen weekday | Yes (explicit `charge_weekday`) | |
| Private weekly + no weekday, +7 calendar | Yes (legacy) | CC label may not match “every Thursday” ops mental model |
| Monthly on month-day / last day | Yes | |
| Biweekly +14 from last post | Yes (code design) | May drift vs CC boundaries |
| `post_today` / first charge backdated | Yes (comments: honor explicit date) | |

### Write prevention

- Run only `preview_scheduled_billing`, `preview_due_plan_charges`, `build_recurring_billing_preview` (already no writes per `billing_preview.py` module doc).
- **Do not** call `run_due_plan_charges*`, `update_child_billing_plan` without `skip_due_post`, `mark_parent_period_posted`, or `execute_scheduled_billing(dry_run=False)`.
- DB: read replica or role without INSERT on `portal_portalledgerentry`, UPDATE on `portal_portalchild` / `portal_portalchildbillingplan` / `portal_portalagencycontractweek`.
- UI: separate “Schedule audit” route (GET-only) exporting CSV of columns above; no shared POST handler with Member billing.

---

## 7. Summary recommendation

**Must fix before unified billing UI:** **F-01** (4Cs scholarship preview net) — **separate financial agent on a branch from `main`.** **Policy now confirmed (D16–D17):** Thursday weekly/biweekly defaults; biweekly **new** plans = weekly × 2 after read-only legacy assessment (do not silent-multiply stored amounts); monthly last calendar day + Thursday week ownership; household ledger is canonical (F-05 UX); keep 8-day unattended skip (F-03) with Task Center alerts; keep 8-period manual catch-up (F-04) with **selective** periods. **Preserve:** fee exclusion (F-10). **Unresolved:** last-day post covering current vs next month; partial-week closures.

---

*Audit performed without modifying billing source files.*