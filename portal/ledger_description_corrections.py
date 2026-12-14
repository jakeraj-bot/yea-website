"""Admin-only preview and apply of automatic tuition/copay description fixes.

Descriptions are rebuilt from the posting date and the configured program
calendar. Week numbers already printed on the old line are not trusted.
Amounts, dates, balances, payments, and contract-week flags are never changed.
"""

import re

from django.core.signing import BadSignature, dumps, loads
from django.db import transaction
from django.utils.dateparse import parse_date

from .activity_log import log_activity
from .agency_weeks import (
    automatic_charge_name,
    billing_month_date_for_charge,
    cadence_key,
    program_weeks_covering_charge,
)
from .billing_programs import PROGRAM_LABELS, infer_program_key
from .billing_services import looks_like_auto_plan_charge
from .models import PortalActivityEvent, PortalLedgerEntry


SIGNING_SALT = "portal.ledger-description-corrections"
MAX_PREVIEW = 500

_SKIP_KIND = (
    r"membership|late fee|late pickup|drop[- ]?in|refund|payment|credit|"
    r"summer|camp|adjustment|attendance|registration|supply fee|returned check|"
    r"agency payment|4cs agency"
)
_HAS_CADENCE = r"monthly charge|weekly charge|bi-weekly|biweekly|bi weekly|cc wk|copay|4cs"

_SKIP_KIND_RE = re.compile(_SKIP_KIND, re.I)
_HAS_CADENCE_RE = re.compile(_HAS_CADENCE, re.I)
_CC_WK_RE = re.compile(r"CC WK\s+(\d+)", re.I)
_PROGRAM_HINT_RE = re.compile(
    r"before\s*care|after\s*care|beforecare|aftercare|drop-?off",
    re.I,
)


def _kind_from_original_description(text):
    lower = (text or "").lower()
    if "agency" in lower:
        return None
    if "4cs" in lower or "copay" in lower:
        return "4cs_copay"
    if "tuition" in lower or "weekly charge" in lower or "monthly charge" in lower or "bi-weekly" in lower:
        return "tuition"
    if "cc wk" in lower:
        return "tuition"
    return None


def _cadence_from_original_description(text):
    lower = (text or "").lower()
    if "monthly" in lower:
        return "Monthly"
    if "bi-weekly" in lower or "biweekly" in lower or "bi weekly" in lower:
        return "Bi-weekly"
    if "weekly" in lower or "cc wk" in lower or "copay" in lower:
        return "Weekly"
    return ""


def fingerprint_for(entry, proposed=""):
    return dumps(
        {
            "id": entry.pk,
            "description": entry.description or "",
            "amount": str(entry.amount),
            "date": entry.date.isoformat() if entry.date else "",
            "proposed": proposed or "",
        },
        salt=SIGNING_SALT,
        compress=True,
    )


def _load_fingerprint(token):
    try:
        payload = loads(token, salt=SIGNING_SALT)
    except (BadSignature, ValueError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def proposed_auto_charge_description(entry):
    """Rebuild from posting date + program calendar. Ignore printed week numbers."""
    text = entry.description or ""
    kind = _kind_from_original_description(text)
    cadence = _cadence_from_original_description(text)
    if not kind or not cadence:
        return None, "Ambiguous historical charge — cadence or type is not on the original description."
    weeks = program_weeks_covering_charge(entry.date, cadence)
    if not weeks:
        return None, "No program calendar week covers this posting date."
    numbers = [week.week_number for week in weeks if getattr(week, "week_number", None)]
    spans = [(week.week_start, week.week_end) for week in weeks]
    proposed = automatic_charge_name(
        cadence,
        kind=kind,
        week_numbers=numbers,
        month_date=(
            billing_month_date_for_charge(entry.date)
            if cadence_key(cadence) == "monthly"
            else None
        ),
        week_spans=spans,
    )
    if not proposed:
        return None, "Could not build a calendar description for this posting date."
    return proposed[:255], ""


def _skip_reason(entry, include_manual=False):
    if entry.entry_type != "charge":
        return "Not a charge."
    if entry.is_manual and not include_manual:
        return "Manual adjustment — excluded unless specifically reviewed."
    text = entry.description or ""
    if _SKIP_KIND_RE.search(text) and not looks_like_auto_plan_charge(text):
        return "Unrelated fee, payment, credit, summer balance, or agency line."
    if "summer" in text.lower() or "camp" in text.lower():
        return "Summer or camp charge — excluded unless specifically reviewed."
    if not looks_like_auto_plan_charge(text) and not _HAS_CADENCE_RE.search(text):
        return "Does not look like an automatic tuition or copay charge."
    if _kind_from_original_description(text) is None:
        return "Ambiguous historical charge — type is not on the original description."
    if not _cadence_from_original_description(text):
        return "Ambiguous historical charge — billing frequency is not on the original description."
    return ""


def _program_key_for_entry(entry):
    inferred = infer_program_key(entry.description or "")
    if inferred:
        return inferred
    child_name = (entry.child_name or "").strip()
    if not child_name:
        return ""
    child = entry.family.children.filter(name=child_name).first()
    if not child:
        return ""
    for plan in child.billing_plans.all():
        key = infer_program_key(plan.description, program_key=plan.program_key)
        if key:
            return key
    return ""


def _member_label(entry):
    child = (entry.child_name or "").strip()
    family = entry.family.name if entry.family_id else ""
    if child and family:
        return f"{child} · {family}"
    return child or family or "—"


def _week_numbers(text):
    return [int(n) for n in _CC_WK_RE.findall(text or "")]


def _reason_for_change(old, proposed, cadence):
    old_numbers = _week_numbers(old)
    new_numbers = _week_numbers(proposed)
    if old_numbers and new_numbers and old_numbers != new_numbers:
        return (
            "Week number in the old description does not match the program calendar "
            f"for this {cadence.lower()} posting date."
        )
    if old != proposed:
        return "Description rebuilt from the posting date and the configured program calendar."
    return "Already matches the program calendar."


def classify_description_correction(entry, proposed, error):
    """Decide whether a rebuilt description is a definite correction or review-only."""
    original = entry.description or ""
    if error:
        return {
            "eligible": False,
            "review": True,
            "reason": error,
            "proposed": proposed or "",
        }
    original_numbers = _week_numbers(original)
    proposed_numbers = _week_numbers(proposed)
    cadence = _cadence_from_original_description(original)
    key = cadence_key(cadence)
    program_hint = bool(_PROGRAM_HINT_RE.search(original))

    if original_numbers and original_numbers == proposed_numbers:
        return {
            "eligible": False,
            "review": False,
            "reason": "Already matches the program calendar week numbers.",
            "proposed": proposed,
        }
    if proposed == original:
        return {
            "eligible": False,
            "review": False,
            "reason": "Already matches the program calendar.",
            "proposed": proposed,
        }
    if program_hint and original_numbers and original_numbers != proposed_numbers:
        return {
            "eligible": False,
            "review": True,
            "reason": (
                "Program-specific charge — review manually so before/after care "
                "identifiers are preserved."
            ),
            "proposed": proposed,
        }
    if key == "monthly" and original_numbers and proposed_numbers:
        orig_set = set(original_numbers)
        prop_set = set(proposed_numbers)
        if orig_set != prop_set:
            return {
                "eligible": False,
                "review": True,
                "reason": (
                    "Partial-month, split-contract, or nonstandard monthly charge — "
                    "review manually rather than replacing with the full calendar month."
                ),
                "proposed": proposed,
            }
    if key == "biweekly" and original_numbers:
        if set(original_numbers) != set(proposed_numbers) or len(original_numbers) != 2:
            return {
                "eligible": False,
                "review": True,
                "reason": "Nonstandard biweekly cycle — review manually.",
                "proposed": proposed,
            }
    if key == "weekly" and len(original_numbers) > 1:
        return {
            "eligible": False,
            "review": True,
            "reason": "Description lists multiple weeks on a weekly charge — review manually.",
            "proposed": proposed,
        }
    return {
        "eligible": True,
        "review": False,
        "reason": _reason_for_change(original, proposed, cadence),
        "proposed": proposed,
    }


def preview_description_corrections(
    unit_slug="",
    date_from=None,
    date_to=None,
    cadence="",
    program_key="",
    include_manual=False,
    include_already_correct=False,
    limit=MAX_PREVIEW,
):
    qs = (
        PortalLedgerEntry.objects.select_related("family", "family__unit")
        .filter(entry_type="charge")
        .order_by("date", "pk")
    )
    if unit_slug:
        qs = qs.filter(family__unit__slug=unit_slug)
    if date_from:
        qs = qs.filter(date__gte=date_from)
    if date_to:
        qs = qs.filter(date__lte=date_to)
    cadence_key_filter = cadence_key(cadence) if cadence else ""
    program_filter = (program_key or "").strip()
    rows = []
    scanned = 0
    for entry in qs.iterator(chunk_size=200):
        scanned += 1
        skip = _skip_reason(entry, include_manual=include_manual)
        if skip:
            text = entry.description or ""
            if re.search(r"attendance|\badjust", text, re.I) and entry.entry_type == "charge":
                rows.append(
                    {
                        "id": entry.pk,
                        "date": entry.date.isoformat(),
                        "member": _member_label(entry),
                        "family_name": entry.family.name,
                        "child_name": entry.child_name or "",
                        "unit": entry.family.unit.name if entry.family.unit_id else "",
                        "existing": entry.description,
                        "proposed": "",
                        "amount": f"{entry.amount:.2f}",
                        "reason": "Attendance or adjustment charge — review manually.",
                        "cadence": _cadence_from_original_description(text),
                        "program": PROGRAM_LABELS.get(_program_key_for_entry(entry), ""),
                        "token": "",
                        "eligible": False,
                        "review": True,
                    }
                )
                if len(rows) >= limit:
                    break
            continue
        original_cadence = _cadence_from_original_description(entry.description)
        if cadence_key_filter and cadence_key(original_cadence) != cadence_key_filter:
            continue
        entry_program = _program_key_for_entry(entry)
        if program_filter and entry_program != program_filter:
            continue
        proposed, error = proposed_auto_charge_description(entry)
        classified = classify_description_correction(entry, proposed, error)
        if not classified["eligible"] and not classified["review"]:
            if not include_already_correct:
                continue
        rows.append(
            {
                "id": entry.pk,
                "date": entry.date.isoformat(),
                "member": _member_label(entry),
                "family_name": entry.family.name,
                "child_name": entry.child_name or "",
                "unit": entry.family.unit.name if entry.family.unit_id else "",
                "existing": entry.description,
                "proposed": classified["proposed"],
                "amount": f"{entry.amount:.2f}",
                "reason": classified["reason"],
                "cadence": original_cadence,
                "program": PROGRAM_LABELS.get(entry_program, entry_program),
                "token": (
                    fingerprint_for(entry, proposed=classified["proposed"])
                    if classified["eligible"] and classified["proposed"]
                    else ""
                ),
                "eligible": classified["eligible"],
                "review": classified["review"],
            }
        )
        if len(rows) >= limit:
            break
    return {
        "rows": rows,
        "scanned": scanned,
        "truncated": len(rows) >= limit,
        "count": len(rows),
        "eligible_count": sum(1 for row in rows if row["eligible"]),
    }


def apply_description_corrections(tokens, request=None):
    """Rewrite descriptions only. Stale fingerprints are skipped, not overwritten."""
    applied = []
    skipped = []
    with transaction.atomic():
        for token in tokens:
            payload = _load_fingerprint(token)
            if not payload or not payload.get("id"):
                skipped.append({"reason": "Invalid or tampered correction token."})
                continue
            entry = (
                PortalLedgerEntry.objects.select_for_update()
                .filter(pk=payload["id"], entry_type="charge")
                .first()
            )
            if not entry:
                skipped.append({"id": payload["id"], "reason": "Charge was deleted after preview."})
                continue
            current = {
                "id": entry.pk,
                "description": entry.description or "",
                "amount": str(entry.amount),
                "date": entry.date.isoformat() if entry.date else "",
            }
            expected = {
                "id": payload["id"],
                "description": payload.get("description") or "",
                "amount": str(payload.get("amount") or ""),
                "date": payload.get("date") or "",
            }
            if current != expected:
                skipped.append(
                    {
                        "id": entry.pk,
                        "reason": "Charge changed after preview. Description was not overwritten.",
                    }
                )
                continue
            skip = _skip_reason(entry, include_manual=bool(entry.is_manual))
            if skip:
                skipped.append({"id": entry.pk, "reason": skip})
                continue
            proposed, error = proposed_auto_charge_description(entry)
            if error or not proposed:
                skipped.append({"id": entry.pk, "reason": error or "No proposed description."})
                continue
            classified = classify_description_correction(entry, proposed, error)
            if not classified["eligible"]:
                skipped.append(
                    {
                        "id": entry.pk,
                        "reason": classified["reason"] or "This charge needs manual review.",
                    }
                )
                continue
            token_proposed = payload.get("proposed")
            if token_proposed is None or token_proposed != proposed:
                skipped.append(
                    {
                        "id": entry.pk,
                        "reason": (
                            "Calendar or proposed correction changed after preview. "
                            "Run a new preview before applying."
                        ),
                    }
                )
                continue
            if proposed == entry.description:
                skipped.append({"id": entry.pk, "reason": "Already matches the program calendar."})
                continue
            old = entry.description
            amount_before = entry.amount
            date_before = entry.date
            entry.description = proposed
            entry.save(update_fields=["description"])
            entry.refresh_from_db()
            if entry.amount != amount_before or entry.date != date_before:
                raise ValueError("Description apply changed amount or date; aborting.")
            applied.append({"id": entry.pk, "from": old, "to": proposed})
            log_activity(
                request,
                action=PortalActivityEvent.ACTION_SAVE,
                action_label="Corrected charge description",
                object_type="ledger entry",
                object_label=f"#{entry.pk} {_member_label(entry)}",
                details=f"{old} → {proposed}",
                unit=entry.family.unit if entry.family_id else None,
            )
    return {"applied": applied, "skipped": skipped}


def parse_filter_dates(raw_from, raw_to):
    start = parse_date((raw_from or "").strip() or "") 
    end = parse_date((raw_to or "").strip() or "")
    return start, end
