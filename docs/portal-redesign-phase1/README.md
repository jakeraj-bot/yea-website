# YEA Portal Redesign — Phase 1 (owner policies + Task Center)

**Status:** Proposal, audit, and synthetic wireframes only. Live portal code is unchanged.

**PR:** [#165](https://github.com/jakeraj-bot/yea-website/pull/165)  
**Branch:** `cursor/portal-redesign-phase1-c466`  
**Base:** `main` at `6c5d4fe` (PRs #162, #163, #164 preserved)

A **separate agent** implements targeted financial calculation corrections (PR #166). This branch does not modify billing source, live authentication, or production records.

## Start here

1. [`DECISIONS.md`](DECISIONS.md) — confirmed owner policies and remaining questions.
2. [`TASK-CENTER.md`](TASK-CENTER.md) — staff assignment, My Tasks, templates, audit routing (**preserved**).
3. [`AI-ASSISTANT.md`](AI-ASSISTANT.md) — Jakera’s private assistant; not a Tasks filter.
4. [`ATTENDANCE-RECONCILIATION.md`](ATTENDANCE-RECONCILIATION.md) · [`MANUAL-CHARGE-SCHOLARSHIP.md`](MANUAL-CHARGE-SCHOLARSHIP.md) · [`BILLING-SCHEDULE-AUDIT.md`](BILLING-SCHEDULE-AUDIT.md)
5. [`MFA.md`](MFA.md) · [`SECURITY.md`](SECURITY.md) · [`APPROVALS.md`](APPROVALS.md)
6. [`AUDIT-ENGINE.md`](AUDIT-ENGINE.md) — baseline + incremental; no production run.
7. [`ROADMAP.md`](ROADMAP.md) · [`NAVIGATION.md`](NAVIGATION.md)
8. [`FINANCIAL-ACCURACY.md`](FINANCIAL-ACCURACY.md) — F-01 still high; owned by the finance agent.
9. [`UNIFIED-PORTAL.md`](UNIFIED-PORTAL.md) · [`PERMISSIONS.md`](PERMISSIONS.md) · [`REVISION.md`](REVISION.md) · [`PROPOSAL.md`](PROPOSAL.md)

## Wireframes

[`wireframes/index.html`](wireframes/index.html) — existing YEA identity only. Staff-task screens retained.

PNG gallery: [`screenshots/README.md`](screenshots/README.md)

## Limits

No merge/deploy, no live templates, no auth rewrite, no financial code on this branch, no production records, no posting, scheduler off, no staging, no paid infra or AI API, no Careers/Management/Training Academy, no replacement theme, no interference with PR #166, no production audit execution.
