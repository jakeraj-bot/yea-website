# Manual / missed tuition charge with scholarship

**Documentation only. Do not change current proportional scholarship posting** (`parent_copay_after_scholarship` / `_post_plan_scholarship_discount`).

Jakera needs one workflow to create a manual or missed tuition charge **and** apply the applicable scholarship.

## Scholarship identity

`PortalScholarshipAssignment` already ties **child**, optional **billing plan**, **fund**, `full_rate`, `parent_amount`, `start_date`, `end_date`, `status`. Design requires the assignment to also be valid for the **program** and **service period** (already implied by plan + dates). Do not apply a scholarship to unrelated fees (membership, late fee, drop-in, 4Cs agency side).

## Charge-entry form (proposed)

| Field | Behavior |
|-------|----------|
| Member | Authorized sites only |
| Program / plan | Plans for that member; before-care vs after-school stay separate |
| Charge type | Enforced by `charge_type_permissions` (S15 — **release prerequisite**) |
| Service period | CC week or month; closed weeks disabled |
| Regular **gross** | Default from plan weekly/period rate |
| Description | Ledger text |
| Eligible scholarships | Auto-list assignments active for that member/plan/**service date** |
| Scholarship treatment | Apply ratio / do not apply / **override** |
| Discount amount | Computed from current ratio unless override |
| **Net family obligation** | Gross − discount (preview) |
| Reason | Required |
| Approval | Jakera (D28) unless she delegated this action |

Override must state whether the typed amount is **gross before scholarship** or the **final family obligation**. Remaining Jakera question: which should be the default.

Do not indiscriminately apply scholarships to membership, card fees, or unrelated charge types.

## Atomic execute

After approval + stale recheck, in **one** DB transaction:

1. Post charge (gross).
2. Post linked scholarship discount (negative) using the **current** proportional formula unless a documented override payload says otherwise.
3. Write audit events for both lines with a shared `batch_id`.

Failure rolls both back. No orphan discount. No orphan charge.

## Corrections

Absence or closed-week credits must reverse **both** lines (or post a net credit equal to family obligation). See [`ATTENDANCE-RECONCILIATION.md`](ATTENDANCE-RECONCILIATION.md).
