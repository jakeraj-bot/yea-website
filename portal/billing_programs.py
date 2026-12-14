"""Stable program keys for billing plans, independent of description text."""

from enrollment.models import EnrollmentApplication

PROGRAM_AFTER_SCHOOL = "after_school"
PROGRAM_BEFORE_CARE = "before_care"
PROGRAM_SUMMER = "summer_camp"
PROGRAM_DROP_OFF = "drop_off"

PROGRAM_KEY_CHOICES = EnrollmentApplication.PROGRAM_CHOICES

PROGRAM_LABELS = dict(PROGRAM_KEY_CHOICES)

_DESCRIPTION_HINTS = (
    (PROGRAM_BEFORE_CARE, ("before care", "before-care", "beforecare", "before")),
    (PROGRAM_AFTER_SCHOOL, ("after care", "after-care", "aftercare", "after-school", "after school")),
    (PROGRAM_SUMMER, ("summer",)),
    (PROGRAM_DROP_OFF, ("drop-off", "drop off", "dropoff")),
)


def program_label(program_key):
    return PROGRAM_LABELS.get(program_key or "", "") or (program_key or "")


def infer_program_key(description="", application=None, program_key=""):
    key = (program_key or "").strip()
    if key in PROGRAM_LABELS:
        return key
    if application is not None and getattr(application, "program", ""):
        return application.program
    text = (description or "").strip().lower()
    if not text:
        return ""
    for candidate, hints in _DESCRIPTION_HINTS:
        if any(hint in text for hint in hints):
            return candidate
    return ""


def snapshot_billing_plan(plan):
    return {
        "id": plan.pk,
        "description": plan.description,
        "billing_plan": plan.billing_plan,
        "billing_amount": str(plan.billing_amount) if plan.billing_amount is not None else "",
        "weekly_rate": str(plan.weekly_rate) if plan.weekly_rate is not None else "",
        "auto_charge": bool(plan.auto_charge),
        "next_charge_date": plan.next_charge_date.isoformat() if plan.next_charge_date else "",
        "last_auto_charge_date": plan.last_auto_charge_date.isoformat() if plan.last_auto_charge_date else "",
        "charge_weekday": plan.charge_weekday,
        "charge_month_day": plan.charge_month_day,
        "billing_kind": plan.billing_kind,
        "sort_order": plan.sort_order,
        "program_key": plan.program_key or "",
    }
