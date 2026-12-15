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

### Monthly

- Default posting date: **last calendar day of the month**.
- Week ownership: the **Thursday of the program week** decides the month.
  - Thursday in month M → week counts toward M.
  - Thursday in month M+1 → week counts toward M+1.
- Automatically count 4 or 5 applicable billable weeks, or fewer when the program calendar excludes weeks.
- Automatically generate: CC week numbers, service periods/dates, gross tuition, scholarships/discounts, 4Cs copays, net family charges, ledger descriptions, next posting dates.
- Administrators must not have to hand-correct monthly week counts or recurring descriptions.
- Review December/January, leap years, February, program closures, program-specific calendars.

**Unresolved (do not invent):**

- Current code `billing_month_date_for_charge` maps a **last-day-of-month** post to the **following** month (Nov 30 → December). Confirm whether last-day posts should cover **that** month’s Thursday-owned weeks or the **next** month’s.
- How partial program weeks and site closures prorate (full week, skip, or daily).

## Catch-up — D17 confirmed

- Keep unattended skip when `next_charge_date` is more than **8 days** overdue.
- Create a Task Center **audit task** for those stale plans (do not auto-post).
- Keep **manual** catch-up of up to **8 eligible periods per plan**.
- Before posting: families/members, plans, each service period, gross, discounts, net, total ledger impact, explicit scope.
- **Selective** catch-up: authorized administrators pick individual plans and missed periods.
- Selection must not silently skip earlier unposted periods or allow duplicates.
- Distinguish **posting a ledger charge** from **collecting a payment**.
- Automatic production billing remains **disabled** (D10).

## Unified portal — D1 retained

One internal login, one portal, shared workspaces, individual permissions, role templates, site assignments, protected Super Administrator, colorful expandable nav, consolidated family tabs, compact dashboards, tabbed finances, separate Parent Portal. Preserve bookmarks and server-side security.

## Navigation — D2 + D18

Option A plus **Tasks** as a primary category:

Home · **Tasks** · Members · Operations · Finances · Programs · Communications · Reports · Settings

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

## Remaining decisions requiring Jakera

1. Last-day monthly post: cover **current** month or **next** month (code today: next month)?
2. Partial / closed program weeks: skip, full week, or prorate?
3. Default Front Desk: cash/check record-payment = **direct action** (recommended) or request-approval?
4. Which action types besides Super Administrator grants are **Jakera-only** vs delegable?
5. MFA preference for privileged accounts: TOTP authenticator, WebAuthn, or email OTP?
6. Should the existing AI Assistant page become a **filter inside Tasks**, or remain a nested workspace under Tasks?
7. Accept the proposed audit-routing examples as **editable starting defaults** in Settings (recommended), or leave routing empty until Jakera fills each check?
8. Default overdue escalation: Site Director after 24 hours, Super Administrator after 72 hours?
9. Recurring-task materialization window: next 14 days (recommended) vs another horizon?

A separate agent will implement targeted financial calculation corrections on an isolated branch from `main`. This PR does not modify billing source.