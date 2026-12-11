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
    r"summer|camp|adjustment|registration|supply fee|returned check|"
    r"agency payment|4cs agency"
)
_HAS_CADENCE = r"monthly charge|weekly charge|bi-weekly|biweekly|bi weekly|cc wk|copay|4cs"

_SKIP_KIND_RE = re.compile(_SKIP_KIND, re.I)
_HAS_CADENCE_RE = re.compile(_HAS_CADENCE, re.I)
_CC_WK_RE = re.compile(r"CC WK\s+(\d+)", re.I)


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


def fingerprint_for(entry):
    return dumps(
        {
            "id": entry.pk,
            "description": entry.description or "",
            "amount": str(entry.amount),
            "date": entry.date.isoformat() if entry.date else "",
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


def _reason_for_change(old, proposed, cadence):
    old_numbers = [int(n) for n in _CC_WK_RE.findall(old or "")]
    new_numbers = [int(n) for n in _CC_WK_RE.findall(proposed or "")]
    if old_numbers and new_numbers and old_numbers != new_numbers:
        return (
            "Week number in the old description does not match the program calendar "
            f"for this {cadence.lower()} posting date."
        )
    if old != proposed:
        return "Description rebuilt from the posting date and the configured program calendar."
    return "Already matches the program calendar."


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
            continue
        original_cadence = _cadence_from_original_description(entry.description)
        if cadence_key_filter and cadence_key(original_cadence) != cadence_key_filter:
            continue
        entry_program = _program_key_for_entry(entry)
        if program_filter and entry_program != program_filter:
            continue
        proposed, error = proposed_auto_charge_description(entry)
        if error:
            continue
        if proposed == (entry.description or ""):
            if not include_already_correct:
                continue
            reason = "Already matches the program calendar."
            eligible = False
        else:
            reason = _reason_for_change(entry.description, proposed, original_cadence)
            eligible = True
        rows.append(
            {
                "id": entry.pk,
                "date": entry.date.isoformat(),
                "member": _member_label(entry),
                "family_name": entry.family.name,
                "child_name": entry.child_name or "",
                "unit": entry.family.unit.name if entry.family.unit_id else "",
                "existing": entry.description,
                "proposed": proposed,
                "amount": f"{entry.amount:.2f}",
                "reason": reason,
                "cadence": original_cadence,
                "program": PROGRAM_LABELS.get(entry_program, entry_program),
                "token": fingerprint_for(entry),
                "eligible": eligible,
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
