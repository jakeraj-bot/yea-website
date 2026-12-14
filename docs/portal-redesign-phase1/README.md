# YEA Portal Redesign — Phase 1 (revised)

**Status:** Proposal, audit, and synthetic wireframes only. Live portal code is unchanged.

**PR:** [#165](https://github.com/jakeraj-bot/yea-website/pull/165)  
**Branch:** `cursor/portal-redesign-phase1-c466`  
**Base:** `main` at `6c5d4fe` (PRs #162, #163, #164 preserved)

Jakera and ChatGPT reviewed the first proposal. This package incorporates the revised requirements: one unified internal portal, granular permissions, colorful expandable navigation, financial accuracy, and five optional visual themes (theme **implementation is deferred**).

## Start here

1. [`REVISION.md`](REVISION.md) — decisions, priorities, and what changed after review.
2. [`UNIFIED-PORTAL.md`](UNIFIED-PORTAL.md) — one login, one shell, migration from admin/staff sessions.
3. [`PERMISSIONS.md`](PERMISSIONS.md) — Super Administrator, role templates, individual flags, previews.
4. [`NAVIGATION.md`](NAVIGATION.md) — Options A, B, and C with colorful bubbles; **Option A recommended**.
5. [`SECURITY.md`](SECURITY.md) — classified auth findings and regression matrix.
6. [`FINANCIAL-ACCURACY.md`](FINANCIAL-ACCURACY.md) — independent billing review (includes **F-01** 4Cs scholarship preview).
7. [`BILLING-SCHEDULE-AUDIT.md`](BILLING-SCHEDULE-AUDIT.md) — read-only schedule report design.
8. Original inventory: [`PROPOSAL.md`](PROPOSAL.md) (first submission; still accurate as the as-is audit).

## Wireframes (open in a browser — no Terminal required after clone)

Open [`wireframes/index.html`](wireframes/index.html) from GitHub (raw is not styled) **or** open the file locally after cloning. Controls:

- Navigation Option A / B / C
- Role (Super Administrator, Program Director, Unit Director, Front Desk, Youth Counselor, limited billing, AI)
- Theme 1–5 (preview only)
- Desktop / Tablet / Phone
- Screens: dashboards, permissions, family, billing, schedule audit, Parent Portal

PNG captures for GitHub review (no extra software): [`screenshots/`](screenshots/).

## Phase 1 limits (still honored)

No live redesign, no production data, no posting charges, scheduler stays off, no staging, no Careers / Management / Training Academy, no Parent Portal implementation.
