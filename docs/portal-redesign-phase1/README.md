# YEA Portal Redesign — Phase 1

**Status:** Proposal only. No production portal templates, views, billing logic, or permissions were changed.

**Base:** `main` at `6c5d4fe544c681f663b27c368c7f86f36bfad631` (merge of PR #164; includes merged PRs #162, #163, #164).

**Audience:** Jakera and ChatGPT, before any implementation.

## How to review

1. Read [`PROPOSAL.md`](PROPOSAL.md) — the complete architecture, UX, mapping, testing, and approval package.
2. Open the visual wireframes in a browser:

   ```bash
   python3 -m http.server 8765 --directory docs/portal-redesign-phase1/wireframes
   ```

   Then open http://127.0.0.1:8765/

3. Use the screen switcher and Desktop / Tablet / Phone controls. All names, balances, and attendance figures are **synthetic**.
4. Inventory dump: [`inventory/named-urls.tsv`](inventory/named-urls.tsv) (252 named URL patterns as of this commit).

## What this branch contains

| Path | Purpose |
|------|---------|
| `docs/portal-redesign-phase1/PROPOSAL.md` | Required Phase 1 deliverables 1–15 |
| `docs/portal-redesign-phase1/wireframes/` | Interactive mockups using YEA branding |
| `docs/portal-redesign-phase1/inventory/` | Machine-readable URL inventory |

## Strict Phase 1 limits (honored)

- Full redesign is **not** implemented.
- No merge or deploy.
- No production family, child, staff, or financial records.
- No posting of charges; `PORTAL_BILLING_SCHEDULER` not enabled.
- No historical ledger description changes.
- No production migrations, late fees, email-system work, staging service, paid infrastructure, Careers / Management / Training Academy, or recruitment-account changes.
