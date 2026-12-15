# Owner policy decision log (Jakera — 2026-12-15)

Confirmed owner policies. This file is the source of truth for later implementation PRs. Unresolved items are listed at the end — **do not invent policy**.

## Visual identity — D8 final

**Retain the existing YEA visual identity.** Remove theme selection, replacement, and implementation from the roadmap.

Preserve: logo, typography (Biome), colors, colorful navigation bubbles, rounded components, recognizable branding.

Continue structural improvements: navigation, spacing, responsive layouts, tables, forms, dashboard density.

Parent Portal redesign (when separately approved) also keeps this identity.

Themes 2–5 screenshots remain as **historical review materials** under `screenshots/themes/`. No further theme exploration.

## Super Administrator — D14 confirmed

- Super Administrator is **explicitly granted** to named individuals.
- `all_units_access` / All Sites **never** implies Super Administrator or Django superuser.
- School-site access and administrative authority are **independent**.
- Unauthorized privilege escalation and unauthorized Super Administrator assignment remain blocked.
- Existing accounts must not gain extra permissions during unified-portal migration.

## Official family balance — D15 confirmed

- Canonical balance = **household ledger total** (`Σ PortalLedgerEntry.amount`).
- Child FIFO balances are for member-level reporting and allocation only.
- Stripe card-processing fees stay **excluded** from tuition AR (F-10).
- Family header, financial reports, and payment displays must reconcile to the household ledger.

## Billing cadence — D16 confirmed

### Weekly

- Default posting date: **Thursday**.
- Amount: applicable **weekly rate**.
- Coverage: the **following** service / program week (existing Thursday → next Monday mapping).

### Biweekly

- Default posting date: **Thursday** on the two-week cycle.
- **Preferred data entry:** staff enter the **weekly** tuition rate; the system calculates the two-week amount (`weekly_rate × 2`, quantized $0.01).
- Authorized **overrides** for special arrangements: stored amount, reason, approving user, audit history.
- **Do not** automatically multiply existing stored biweekly `billing_amount` by two. Some rows already hold the full period amount.
- Require a **read-only migration assessment** before converting existing plans.

### Monthly — D16b confirmed (2026-12-15)

- Default posting date: **last calendar day of the preceding month** for the **upcoming** month (Nov 30 → December).
- This matches current `billing_month_date_for_charge` (last-day post → next calendar month). Keep that mapping.
- Week ownership: the **Thursday of the program week** decides the month, **including December/January**. Do **not** keep a special New Year exception that contradicts Thursday ownership.
  - Example: CC Week 17, Dec 28, 2026–Jan 1, 2027 — Thursday is Dec 31 → **December** ownership.
- Automatically count 4 or 5 applicable **billable** weeks, or fewer when the program calendar excludes weeks.
- **CC Week 17 (Dec 28, 2026–Jan 1, 2027) is a fully closed program week.** Preserve calendar identity and week number. **Exclude from billable weeks.** No tuition.
- Automatically generate: CC week numbers, service periods/dates, gross tuition, scholarships/discounts, 4Cs copays, net family charges, ledger descriptions, next posting dates.

### Closed / partial weeks — D16c confirmed

- Fully closed program weeks are **nonbillable** (skip, keep week number).
- Standard weekly tuition is **not** daily-prorated.
- School-year: at least one attendance day in the eligible program week → **full** weekly amount for that plan; confirmed **zero** attendance for the whole eligible week → **no** tuition for that week (reconcile after the week completes; see D24).
- Drop-in is pay-as-you-go, not registered weekly tuition.
- **Summer registered-week** billing is unchanged: pay for registered weeks whether or not the child attends.
- Private-pay absence rules **must not** be applied automatically to 4Cs without validating subsidy / copay / attendance rules for that authorization.

### All tuition billed in advance

- Weekly: Thursday for the **following** service week.
- Biweekly: Thursday on the two-week cycle for the **upcoming** service periods.
- Monthly: last calendar day of the **preceding** month for the upcoming month.

## Catch-up — D17 confirmed

- Keep unattended skip when `next_charge_date` is more than **8 days** overdue.
- Create a Task Center **audit task** for those stale plans (do not auto-post).
- Keep **manual** catch-up of up to **8 eligible periods per plan**.
- Before posting: families/members, plans, each service period, gross, discounts, net, total ledger impact, explicit scope.
- **Chronological** catch-up: authorized administrators decide each eligible period in order: **post, waive, defer, or investigate**. Do not silently skip earlier periods or corrupt schedule advancement. Document why a period was not billed.
- Selection must not silently skip earlier unposted periods or allow duplicates. Preserve 4Cs contract-week integrity.
- Distinguish **posting a ledger charge** from **collecting a payment**.
- Automatic production billing remains **disabled** (D10).

## Unified portal — D1 retained

One internal login, one portal, shared workspaces, individual permissions, role templates, site assignments, protected Super Administrator, colorful expandable nav, consolidated family tabs, compact dashboards, tabbed finances, separate Parent Portal. Preserve bookmarks and server-side security.

## Navigation — D2 + D18

Option A plus **Tasks** and **My AI Assistant** (Jakera only):

Home · **My AI Assistant** · **Tasks** · Members · Operations · Finances · Programs · Communications · Reports · Settings

## Task Center, audits, approvals — D18–D21 (new, approved to design)

See [`TASK-CENTER.md`](TASK-CENTER.md), [`AUDIT-ENGINE.md`](AUDIT-ENGINE.md), [`APPROVALS.md`](APPROVALS.md).

## Staff task management — D23 supplemental (design)

Task Center is for **administrators and employees**. Administrators assign operational work (including to themselves, multiple people, roles, or sites) with due dates, checklists, evidence, and optional admin-review-before-close.

**Assignment never grants extra permissions.** Overdue is a flag, not a status. Recurring templates snapshot instances. Audit findings use configurable routing with Super Administrator fallback. Completing a staff task does not execute sensitive transactions.

## Security — D22

See [`SECURITY.md`](SECURITY.md). Class 1 before unify. Assignment ≠ access.

## Automatic billing — D10 retained

`PORTAL_BILLING_SCHEDULER` stays off.

## Out of scope — D11 retained

Careers Portal, Management Portal, Training Academy.

## Parent Portal — D9 retained

Mockups exist; implementation deferred and separately approved. Keep existing visual identity.

## School-year attendance tuition — D24 confirmed

See [`ATTENDANCE-RECONCILIATION.md`](ATTENDANCE-RECONCILIATION.md). Advance billing, then reconcile after each **completed** program week. Before-care and after-school evaluate independently. Missing attendance ≠ proven absence.

## Private AI Administrative Assistant — D25 confirmed

See [`AI-ASSISTANT.md`](AI-ASSISTANT.md). Jakera’s **private** workspace, not a Tasks filter and not a staff workspace. Separate primary bubble, Jakera’s human account only. Distinct from the deterministic audit engine and the staff Task Center. Preserve PR #162 identifiers, default-deny service account, and Jakera-only approve. No paid AI API in this phase.

## Multi-factor authentication — D26 confirmed to design

See [`MFA.md`](MFA.md). At least two enrolled methods: passkeys/WebAuthn + authenticator TOTP + protected recovery codes. Preferred method with fallback to another enrolled method. Trusted private devices, **30-day** design recommendation. No SMS purchase. No custom cryptography.

## Front Desk cash — D27 confirmed

Front Desk (or limited billing) with **explicit** `billingPay` may **directly** record routine cash and check payments. Delete / reverse / refund / modify payments remains approval-controlled.

## Financial approval authority — D28 confirmed

Sensitive financial approvals are **Jakera-only** initially unless she **explicitly** delegates. Child-safety and legally required reporting stay **direct** (no approval delay).

## Remaining decisions requiring Jakera (do not invent)

1. Accept the proposed audit-routing examples as **editable starting defaults** in Settings (recommended)?
2. Default overdue staff-task escalation: Site Director after 24 hours, Super Administrator after 72 hours?
3. Recurring-task materialization window: next 14 days (recommended)?
4. Holiday weeks that are **not** fully closed (some school days remain): still full weekly tuition when any attendance exists (implied by no daily prorate) — confirm for 4Cs copay as well?
5. Drop-in **rate formula** (per day? per session?) — not specified.
6. 4Cs: when a child has **confirmed** zero attendance for a billable contract week, does parent copay still post per the authorization, get credited, or wait for 4Cs rules? Do **not** auto-apply private absence credits.
7. Trusted-device lifetime other than 30 days? Shared-computer definition (kiosk flag vs subnet)?
8. Who besides Jakera must enroll MFA at launch (all Super Administrators, all `billingSensitive` execute, all staff)?
9. Scholarship **manual charge** override: default “entered amount is gross before scholarship” vs staff must always pick?

A separate agent implements targeted financial calculation corrections (PR #166 and related). This PR does not modify billing source, authentication, or production records.