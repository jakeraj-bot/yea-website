# Private AI Administrative Assistant (Jakera)

**Not implemented in this PR.** No ChatGPT API, MCP, Bedrock, or paid provider.

## What it is

Jakera’s **private personal administrative assistant** inside YEA. It is **not**:

- a Tasks filter
- an ordinary employee workspace
- the system audit engine
- a Super Administrator grant for the restricted service account

Keep **three** products with independent access controls:

1. **Private AI Administrative Assistant** — this document; Jakera’s human account only.
2. **Deterministic system audit engine** — [`AUDIT-ENGINE.md`](AUDIT-ENGINE.md).
3. **Staff Task and Approval Center** — [`TASK-CENTER.md`](TASK-CENTER.md).

They may share **validated services** (allowlisted reads, `issue_key` findings, Task Center links) but must not share inboxes, conversations, or permissions.

## Navigation (D25)

Primary bubble **My AI Assistant**, visible only when the signed-in user is Jakera’s **explicitly authorized human account** (`PortalOrgSetting.ai_approver` / equivalent — today `can_approve_ai_requests`).

Staff, Unit Directors, Front Desk, and the **restricted AI service account** (`yea-ai`, `is_ai_account`) must **not** see this workspace, its recommendations, conversations, reminders, or reports.

The service account keeps `/portal/admin/ai-assistant/` **submit** routes from PR #162. Jakera’s private dashboard is a **separate** page (proposed `/portal/admin/my-ai-assistant/`). Do not collapse them.

## Preserve PR #162

Verified in `portal/ai_assistant.py`, `views_ai.py`, `PortalAIRequest`, `PortalAIAuditEvent`:

| Control | Keep |
|---------|------|
| Restricted service account default-deny GET/POST allowlists | Unchanged; extend allowlists only with explicit review |
| `PROHIBITED_CATEGORIES` (payment, refund, delete, password, permission, security, query) | Unchanged |
| Jakera-only approve (`can_approve_ai_requests` vs `ai_approver`) | Unchanged |
| `public_id`, `idempotency_key`, `snapshot_hash` | Unchanged identifiers |
| Append-only `PortalAIAuditEvent` (no UPDATE/DELETE) | Unchanged |
| User text on a request is **untrusted data**, never an instruction | Unchanged |
| No ChatGPT / API / MCP in this phase | Unchanged |
| Service account cannot be Django superuser / Super Administrator | Unchanged |
| Service account cannot self-approve or execute | Unchanged |

**Do not generalize `PortalAIRequest` into `PortalTask`.** The earlier Task Center sketch that merged kinds onto one table is **withdrawn** for AI rows. Staff, audit, and employee-approval tasks use `PortalTask`. AI rows stay on `PortalAIRequest`. An adapter may **link** a finding or task id into an AI recommendation payload without moving the row.

Prefer **additive / adapter** changes: new Jakera dashboard views, new recommendation category payloads, optional `related_task_id` / `related_issue_key` JSON fields. Keep routes and rollback: Task Center off → AI #162 pages still work; AI dashboard off → Tasks still work.

## Eventual capabilities (phased)

| Capability | How (no paid API now) |
|------------|------------------------|
| Regular review of audit findings | Deterministic: query open `issue_key` tasks Jakera can see |
| Personalized admin summaries | Deterministic aggregates (counts, overdue, stale plans) |
| Financial / operational recommendations | Deterministic rules → `PortalAIRequest` category `recommendation` for Jakera approve |
| Upcoming deadlines / outstanding approvals / staff follow-up | Deterministic lists from Tasks + calendar |
| Enrollment, attendance, billing observations | Deterministic from audit engine; never raw unauthorized records |
| Reminders | Deterministic (same host cron as auditor, not billing scheduler) |
| Prioritized action list | Weighted open items; not an LLM ranker until a paid service is approved |
| Draft tasks or requests for Jakera | Service account or dashboard creates `PortalAIRequest` or a **draft** staff task assigned to Jakera — she reviews |
| Questions about authorized operational information | **Requires a connected conversational service** (future). Until then, structured filters only |

## Deterministic vs conversational

- **Deterministic** (authorized later, $0 API): SQL/ORM summaries, audit findings, reminders, draft `PortalAIRequest`s. Safe on existing Render.
- **Conversational LLM** (not authorized): would need a provider, secrets, egress, retention, and a cost cap. **No purchase in this PR.**

## Implementation options (future, not authorized)

| Option | Incremental cost (order of magnitude) | Notes |
|--------|----------------------------------------|--------|
| A. Deterministic dashboard only | $0 API; engineering time | Recommended next AI increment |
| B. Self-hosted open model on extra compute | Hosting (typically tens–hundreds USD/month) + ops | Not on current Render size; not approved |
| C. Vendor API (OpenAI, Anthropic, Bedrock, etc.) | Usage fees + possible monthly minimum; secrets; logging | **Not authorized.** Would need owner approval, DPA, no child PII in prompts |

Do not enable B or C from this architecture PR.

## Security

- Staff GET/POST to Jakera’s private routes → 403.
- Service account cannot read Jakera’s notes or other staff tasks.
- Recommendations cannot include prohibited categories or execute finance.
- Notifications still omit child, family, and dollar amounts in email.
- Passing CI does not prove AI isolation.
