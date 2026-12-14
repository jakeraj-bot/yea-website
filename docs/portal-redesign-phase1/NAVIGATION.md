# Navigation options (revised D2)

All three options use **expandable primary categories** and **colorful navigation bubbles** (existing YEA staff/admin chip style). Empty categories hide when the account has no permission. Family records open from search or the Members list — there is **no** generic Family Workspace item.

**Recommendation: Option A — Simple Administration.**

Color usage: each primary item has a tinted bubble (blue, green, orange, teal, purple, indigo, slate). Secondary links use a lighter tint of the parent, not a new rainbow. Active item keeps a stronger fill + left accent. Collapse reduces labels to the colored bubble.

## Option A — Simple Administration (recommended)

| Primary | Secondary (existing functionality) |
|---------|--------------------------------------|
| **Home** | Org or site dashboard (by permission); AI assistant (approver / AI) |
| **Members** | Families, applications, waitlist, policies, pickup reports |
| **Operations** | Today, attendance, dismissal / drop-off, incidents, medical / bus / sign-out prints, create application |
| **Finances** | Member billing, recurring preview, exceptions, 4Cs, collections, scholarships, fees, charge descriptions, schedule audit |
| **Programs** | Seasons, activity calendar, groups, outside programs, field-trip config, lesson planner, program calendar |
| **Communications** | Team messages, parent comms, email parents, emails sent, support |
| **Reports** | Floor prints, enrollment, financial, 4Cs payout, compliance / licensing |
| **Settings** | Sites, staff & permissions, activity log, email, drop-off, check-in, billing configuration |

Front Desk example: Home, Members, Operations, Communications, some Reports — Finances and Settings hidden.  
Youth Counselor: Home (Today), Operations, maybe Members view, Programs calendar — Finances hidden.  
Limited billing: Finances shows ledger + record payment only; Recurring post, refunds, plan edit hidden.  
AI: Home, Members list, read-only billing view, reports allowlist — Settings hidden.

## Option B — Department based

| Primary | Maps to Option A |
|---------|------------------|
| Dashboard | Home |
| Enrollment | Members applications/waitlist + create application |
| Daily Operations | Operations |
| Finance | Finances |
| Education | Programs |
| Communications | Communications |
| Administration | Settings + Reports + staff compliance |

Enrollment vs Members splits family records from applications (extra click for “open a family after approving”). Reports buried under Administration is weaker for floor staff.

## Option C — Task based

| Primary | Maps to Option A |
|---------|------------------|
| Home | Home |
| Today | Operations → Today (good for counselors) |
| Families | Members families only |
| Activities | Programs |
| Billing | Finances |
| Messages | Communications |
| Resources | Reports + policies + licensing |
| Manage | Settings |

“Today” as a top-level item helps Youth Counselors but duplicates Home for Super Administrators. “Resources” is a vague bucket.

## Feature coverage

Every current staff/admin page in `inventory/named-urls.tsv` maps into A, B, and C. No new modules (no Careers, Management, Training Academy). Parent Portal is not in this nav.

## Colorful bubbles (preserve)

Match current `portal.css` staff chips, for example:

- Home / Dashboard — blue `#1565c0` / `#42a5f5`
- Members / Families — teal `#00695c` / `#26a69a`
- Operations / Attendance — orange `#e65100` / `#ff9800`
- Finances / Billing — green `#2e7d32` / `#66bb6a`
- Programs — purple `#7b1fa2` / `#9c27b0`
- Communications — indigo `#283593` / `#5c6bc0`
- Reports — slate `#455a64` / `#78909c`
- Settings — brown/gray `#5d4037` / `#8d6e63`

Reduce simultaneous neon fills: only the **active** bubble uses full tint; inactive bubbles stay pastel.
