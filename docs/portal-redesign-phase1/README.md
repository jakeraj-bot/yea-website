# YEA Portal Redesign — Phase 1 (owner policies + Task Center)

**Status:** Proposal, audit, and synthetic wireframes only. Live portal code is unchanged.

**PR:** [#165](https://github.com/jakeraj-bot/yea-website/pull/165)  
**Branch:** `cursor/portal-redesign-phase1-c466`  
**Base:** `main` at `6c5d4fe` (PRs #162, #163, #164 preserved)

A **separate agent** implements targeted financial calculation corrections from `main`. This branch does not modify billing source.

## Start here

1. [`DECISIONS.md`](DECISIONS.md) — **confirmed owner policies** and remaining questions.
2. [`TASK-CENTER.md`](TASK-CENTER.md) — Tasks nav, staff assignment, My Tasks, templates, audit routing.
3. [`APPROVALS.md`](APPROVALS.md) — four permission levels and default approval-required actions.
4. [`AUDIT-ENGINE.md`](AUDIT-ENGINE.md) — scheduled/event audits → Task Center, no duplicates.
5. [`SECURITY.md`](SECURITY.md) — Class 1 remediations before unify; regression matrix.
6. [`ROADMAP.md`](ROADMAP.md) — small PRs P1–P16, no theme replacement.
7. [`NAVIGATION.md`](NAVIGATION.md) — Option A + Tasks.
8. [`BILLING-SCHEDULE-AUDIT.md`](BILLING-SCHEDULE-AUDIT.md) — updated for Thursday / month-end defaults.
9. [`FINANCIAL-ACCURACY.md`](FINANCIAL-ACCURACY.md) — F-01 still high; F-10 preserve; separate agent owns code fixes.
10. [`UNIFIED-PORTAL.md`](UNIFIED-PORTAL.md) · [`PERMISSIONS.md`](PERMISSIONS.md) · [`REVISION.md`](REVISION.md) (earlier review) · [`PROPOSAL.md`](PROPOSAL.md) (as-is inventory).

## Wireframes

[`wireframes/index.html`](wireframes/index.html) — **existing YEA identity only** (logo, Biome, colorful bubbles). Theme 2–5 screenshots are historical.

PNG gallery: [`screenshots/README.md`](screenshots/README.md) (GitHub, no extra software).

## Limits

No merge/deploy, no live templates, no auth rewrite, no financial code on this branch, no production records, no posting, scheduler off, no staging, no paid infra, no Careers/Management/Training Academy, no replacement theme, no interference with the financial-correction agent.
