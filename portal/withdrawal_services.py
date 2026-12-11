"""Withdrawal, program-level plan removal, and reactivation without stale dates."""

from datetime import date

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date

from .billing_programs import infer_program_key, snapshot_billing_plan
from .models import PortalBillingPlanArchive


WITHDRAWAL_REASONS = [
    ("parent_request", "Parent request"),
    ("moved", "Moved / transferred"),
    ("graduated", "Graduated / aged out"),
    ("other", "Other"),
]


def _as_date(value):
    if isinstance(value, date):
        return value
    parsed = parse_date((value or "").strip())
    if not parsed:
        raise ValueError("Enter the effective withdrawal or billing start date.")
    return parsed


def _reason_label(reason):
    return dict(WITHDRAWAL_REASONS).get((reason or "").strip(), "") or (reason or "").strip()


def archive_billing_plan(plan, reason, effective_date, program_key=""):
    child = plan.child
    PortalBillingPlanArchive.objects.create(
        child=child,
        family=child.family,
        program_key=program_key or plan.program_key or "",
        source_plan_id=plan.pk,
        reason=(reason or "").strip(),
        effective_date=effective_date,
        snapshot=snapshot_billing_plan(plan),
    )
    return plan


def clear_child_auto_billing(child):
    child.auto_charge = False
    child.next_charge_date = None
    child.last_auto_charge_date = None
    child.charge_weekday = None
    child.charge_month_day = None
    child.billing_amount = None
    child.weekly_rate = None
    child.billing_cleared = True
    child.save(
        update_fields=[
            "auto_charge",
            "next_charge_date",
            "last_auto_charge_date",
            "charge_weekday",
            "charge_month_day",
            "billing_amount",
            "weekly_rate",
            "billing_cleared",
        ]
    )
    return child


def _promote_remaining_plan(child):
    remaining = child.billing_plans.order_by("sort_order", "pk").first()
    if not remaining:
        clear_child_auto_billing(child)
        return None
    remaining.sort_order = 1
    remaining.save(update_fields=["sort_order"])
    from .billing_services import sync_child_from_plan

    child.billing_cleared = False
    child.save(update_fields=["billing_cleared"])
    return sync_child_from_plan(child, remaining)


def plans_for_program(child, program_key):
    key = (program_key or "").strip()
    if not key:
        return list(child.billing_plans.all())
    matched = []
    for plan in child.billing_plans.all():
        inferred = infer_program_key(plan.description, program_key=plan.program_key)
        if inferred == key or plan.program_key == key:
            matched.append(plan)
    return matched


def _remove_plans(plans, reason, effective_date, program_key=""):
    for plan in list(plans):
        archive_billing_plan(plan, reason, effective_date, program_key=program_key or plan.program_key)
        plan.delete()


@transaction.atomic
def withdraw_child(child, effective_date, reason, note=""):
    """Make the whole child inactive, archive plans, and stop future recurring charges."""
    if child is None:
        raise ValueError("Child not found.")
    effective_date = _as_date(effective_date)
    reason = (reason or "").strip()
    if reason not in dict(WITHDRAWAL_REASONS):
        raise ValueError("Choose a withdrawal reason.")
    child.is_active = False
    child.withdrawn_on = effective_date
    child.withdrawal_reason = reason
    child.save(update_fields=["is_active", "withdrawn_on", "withdrawal_reason"])
    from .member_admin import _matching_child_applications

    for app in _matching_child_applications(child):
        if not app.is_active:
            continue
        app.is_active = False
        app.save(update_fields=["is_active"])
    label = _reason_label(reason)
    if note:
        label = f"{label}: {note}".strip()
    _remove_plans(list(child.billing_plans.all()), label, effective_date)
    clear_child_auto_billing(child)
    return child


@transaction.atomic
def withdraw_program(application, effective_date, reason, note=""):
    """Make one program inactive and remove only that program's billing plan."""
    if application is None:
        raise ValueError("Application not found.")
    effective_date = _as_date(effective_date)
    reason = (reason or "").strip()
    if reason not in dict(WITHDRAWAL_REASONS):
        raise ValueError("Choose a withdrawal reason.")
    application.is_active = False
    application.save(update_fields=["is_active"])
    child = _child_for_application(application)
    if child is None:
        return application
    program_key = application.program or ""
    label = _reason_label(reason)
    if note:
        label = f"{label}: {note}".strip()
    _remove_plans(plans_for_program(child, program_key), label, effective_date, program_key=program_key)
    from .member_admin import _matching_child_applications

    remaining_apps = [app for app in _matching_child_applications(child) if app.is_active]
    if remaining_apps:
        _promote_remaining_plan(child)
    else:
        child.is_active = False
        child.withdrawn_on = effective_date
        child.withdrawal_reason = reason
        child.save(update_fields=["is_active", "withdrawn_on", "withdrawal_reason"])
        clear_child_auto_billing(child)
    return application


def _child_for_application(application):
    family = getattr(application, "portal_family", None)
    if family is None:
        return None
    from .member_report import _match_apps_for_child

    for child in family.children.all():
        if _match_apps_for_child(child, [application]):
            return child
    return None


@transaction.atomic
def reactivate_child(
    child,
    program_key,
    billing_plan,
    amount,
    next_charge_date,
    charge_weekday=None,
    charge_month_day=None,
    auto_charge=True,
):
    """Restore programs and start a new plan. Does not post the inactive period."""
    from .billing_services import update_child_billing_plan

    if child is None:
        raise ValueError("Child not found.")
    start = _as_date(next_charge_date)
    program_key = (program_key or "").strip()
    billing_plan = (billing_plan or "").strip()
    if not billing_plan:
        raise ValueError("Confirm the billing frequency.")
    if amount in (None, "") and "4cs" not in (child.family.billing_type or "").lower():
        raise ValueError("Confirm the applicable rate.")
    child.is_active = True
    child.withdrawn_on = None
    child.withdrawal_reason = ""
    child.billing_cleared = False
    child.save(update_fields=["is_active", "withdrawn_on", "withdrawal_reason", "billing_cleared"])
    from .member_admin import _matching_child_applications

    for app in _matching_child_applications(child):
        if program_key and app.program != program_key:
            continue
        if app.is_active:
            continue
        app.is_active = True
        app.save(update_fields=["is_active"])
    family = child.family
    weekday = None if charge_weekday in (None, "") else int(charge_weekday)
    month_day = None if charge_month_day in (None, "") else int(charge_month_day)
    if "month" in billing_plan.lower():
        if month_day is None:
            month_day = 0
        weekday = None
    elif weekday is None:
        weekday = 3
    update_child_billing_plan(
        family,
        child.name,
        billing_plan,
        amount=amount,
        billing_type=family.billing_type,
        auto_charge=bool(auto_charge),
        next_charge_date=start,
        charge_weekday=weekday,
        charge_month_day=month_day,
        program_key=program_key,
        skip_due_post=True,
    )
    child.refresh_from_db()
    return child


@transaction.atomic
def reactivate_program(
    application,
    billing_plan,
    amount,
    next_charge_date,
    charge_weekday=None,
    charge_month_day=None,
    auto_charge=True,
):
    from .billing_services import update_child_billing_plan

    if application is None:
        raise ValueError("Application not found.")
    start = _as_date(next_charge_date)
    billing_plan = (billing_plan or "").strip()
    if not billing_plan:
        raise ValueError("Confirm the billing frequency.")
    child_probe = _child_for_application(application)
    billing_type = ""
    if child_probe is not None:
        billing_type = child_probe.family.billing_type or ""
    if amount in (None, "") and "4cs" not in billing_type.lower():
        raise ValueError("Confirm the applicable rate.")
    application.is_active = True
    application.save(update_fields=["is_active"])
    child = _child_for_application(application)
    if child is None:
        return application
    if not child.is_active:
        child.is_active = True
        child.withdrawn_on = None
        child.withdrawal_reason = ""
        child.billing_cleared = False
        child.save(update_fields=["is_active", "withdrawn_on", "withdrawal_reason", "billing_cleared"])
    else:
        child.billing_cleared = False
        child.save(update_fields=["billing_cleared"])
    create_new = child.billing_plans.exists()
    weekday = None if charge_weekday in (None, "") else int(charge_weekday)
    month_day = None if charge_month_day in (None, "") else int(charge_month_day)
    if "month" in billing_plan.lower():
        if month_day is None:
            month_day = 0
        weekday = None
    elif weekday is None:
        weekday = 3
    update_child_billing_plan(
        child.family,
        child.name,
        billing_plan,
        amount=amount,
        billing_type=child.family.billing_type,
        auto_charge=bool(auto_charge),
        next_charge_date=start,
        charge_weekday=weekday,
        charge_month_day=month_day,
        description=application.get_program_display() if hasattr(application, "get_program_display") else "",
        program_key=application.program,
        create_new=create_new,
        skip_due_post=True,
    )
    return application


@transaction.atomic
def pause_family_auto_charges(family):
    """Keep plan configuration; skip automatic posting until unsuspend."""
    return family


@transaction.atomic
def resume_family_auto_charges(family, today=None):
    """Advance next dates to today-or-later so suspension does not dump missed weeks."""
    from .billing_services import next_plan_charge_date

    today = today or timezone.localdate()
    for child in family.children.all():
        changed = False
        if child.next_charge_date and child.next_charge_date < today:
            child.next_charge_date = next_plan_charge_date(
                today,
                child.billing_plan,
                weekday=child.charge_weekday,
                month_day=child.charge_month_day,
            )
            changed = True
        if changed:
            child.save(update_fields=["next_charge_date"])
        for plan in child.billing_plans.all():
            if plan.next_charge_date and plan.next_charge_date < today:
                plan.next_charge_date = next_plan_charge_date(
                    today,
                    plan.billing_plan,
                    weekday=plan.charge_weekday,
                    month_day=plan.charge_month_day,
                )
                plan.save(update_fields=["next_charge_date"])
    return family
