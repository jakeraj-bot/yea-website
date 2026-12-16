import calendar
import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.db import connection, transaction
from django.utils import timezone

from .demo_data import prepare_billing_preview
from .payment_refs import attach_ledger_reference, method_label_for_reference
from .models import (
    PortalAgencyProfile,
    PortalChild,
    PortalChildBillingPlan,
    PortalFamily,
    PortalLedgerEntry,
    PortalPayment,
    PortalScholarshipAssignment,
    PortalScholarshipFund,
)

STAFF_PAYMENT_METHOD_LABELS = {
    "card": "Card (staff entry)",
    "cash": "Cash",
    "check": "Check",
    "money_order": "Money order",
}

# Charge, payment, membership, manual credit, and scholarship discount lines.
EDITABLE_LEDGER_TYPES = ("charge", "payment", "membership", "credit", "discount")


def agency_profile_covering(child, on_date=None):
    """Return the 4Cs contract whose dates include on_date.

    Expired and future-dated authorizations are not a fallback. Use this for
    displayed copay, plan sync, and posting the service week being billed.
    """
    if not child or not getattr(child, "pk", None):
        return None
    profiles = list(child.agency_profiles.all())
    if not profiles:
        return None
    when = on_date or timezone.localdate()
    covering = []
    for profile in profiles:
        start_ok = profile.auth_start is None or profile.auth_start <= when
        end_ok = profile.auth_end is None or profile.auth_end >= when
        if start_ok and end_ok:
            covering.append(profile)
    if covering:
        return max(covering, key=lambda row: (row.auth_start or date.min, row.pk))
    return None


def agency_profile_for(child, on_date=None):
    """Return the 4Cs contract covering on_date, else the latest start.

    Staff forms still need a profile when the last contract has ended so they
    can edit weeks. Billing amounts and posting use agency_profile_covering.
    """
    covering = agency_profile_covering(child, on_date=on_date)
    if covering is not None:
        return covering
    if not child or not getattr(child, "pk", None):
        return None
    profiles = list(child.agency_profiles.all())
    if not profiles:
        return None
    return max(profiles, key=lambda row: (row.auth_start or date.min, row.pk))


def child_has_4cs_authorization(child):
    """True when this child is billed as 4Cs, even if no contract covers today."""
    if not child:
        return False
    billing_type = (getattr(child.family, "billing_type", "") or "").lower()
    plan = (child.billing_plan or "").lower()
    if "4cs" in billing_type or "copay" in plan or "4cs" in plan:
        return True
    if getattr(child, "pk", None):
        return child.agency_profiles.exists()
    return False


def child_uses_4cs_copay_plan(child):
    return child_has_4cs_authorization(child)


def billing_kind_from_type(billing_type):
    label = (billing_type or "").strip().lower()
    if "4cs" in label or "copay" in label:
        return "4cs"
    if "scholar" in label:
        return "scholarship"
    if "private" in label:
        return "private"
    return ""


def plan_uses_4cs_copay(child, plan=None):
    if plan is not None:
        kind = (plan.billing_kind or "").lower()
        cadence = (plan.billing_plan or "").lower()
        if kind == "4cs" or "copay" in cadence or "4cs" in cadence:
            return True
        if kind in ("private", "scholarship"):
            return False
        if getattr(plan, "sort_order", 1) != 1:
            return False
    return child_has_4cs_authorization(child)


def _money_text(value):
    if value is None:
        return ""
    return f"{Decimal(value):.2f}"


def effective_plan_amount(child, plan=None, on_date=None):
    """Amount shown on a recurring plan.

    4Cs copay plans use the authorization that covers on_date (today by
    default), including a $0 copay. Future and expired contracts are ignored.
    Private extra plans keep their stored amount.
    """
    if plan_uses_4cs_copay(child, plan):
        profile = agency_profile_covering(child, on_date=on_date)
        if profile is None:
            return None
        from .agency_weeks import cadence_key, typical_parent_period_amount

        cadence = (plan.billing_plan if plan is not None else child.billing_plan) or "Weekly"
        if cadence_key(cadence) == "weekly" and profile.weekly_copay is not None:
            return profile.weekly_copay
        return typical_parent_period_amount(profile, cadence)
    if plan is not None:
        return plan.billing_amount
    return getattr(child, "billing_amount", None)


def sync_4cs_billing_plans_from_authorization(child, on_date=None):
    """Copy the currently covering 4Cs copay onto matching recurring plans.

    Does not create plans, does not post charges, and leaves private extra
    plans (for example beforecare) unchanged.
    """
    if not child or not getattr(child, "pk", None):
        return []
    if getattr(child, "billing_cleared", False):
        return []
    profile = agency_profile_covering(child, on_date=on_date)
    if profile is None:
        return []
    from .agency_weeks import cadence_key, typical_parent_period_amount

    updated = []
    plans = list(child.billing_plans.all())
    child_fields = []
    for plan in plans:
        if not plan_uses_4cs_copay(child, plan):
            continue
        cadence = plan.billing_plan or "Weekly"
        if cadence_key(cadence) == "weekly" and profile.weekly_copay is not None:
            amount = profile.weekly_copay
        else:
            amount = typical_parent_period_amount(profile, cadence)
        fields = []
        if plan.billing_amount != amount:
            plan.billing_amount = amount
            fields.append("billing_amount")
        if profile.weekly_copay is not None and plan.weekly_rate != profile.weekly_copay:
            plan.weekly_rate = profile.weekly_copay
            fields.append("weekly_rate")
        if fields:
            plan.save(update_fields=fields)
        updated.append(plan)
        if getattr(plan, "sort_order", 1) == 1:
            if child.billing_amount != amount:
                child.billing_amount = amount
                child_fields.append("billing_amount")
            if profile.weekly_copay is not None and child.weekly_rate != profile.weekly_copay:
                child.weekly_rate = profile.weekly_copay
                child_fields.append("weekly_rate")
    if not plans and child_has_saved_plan(child) and plan_uses_4cs_copay(child):
        cadence = child.billing_plan or "Weekly"
        if cadence_key(cadence) == "weekly" and profile.weekly_copay is not None:
            amount = profile.weekly_copay
        else:
            amount = typical_parent_period_amount(profile, cadence)
        if child.billing_amount != amount:
            child.billing_amount = amount
            child_fields.append("billing_amount")
        if profile.weekly_copay is not None and child.weekly_rate != profile.weekly_copay:
            child.weekly_rate = profile.weekly_copay
            child_fields.append("weekly_rate")
    if child_fields:
        child.save(update_fields=list(dict.fromkeys(child_fields)))
    return updated


def primary_billing_plan(child):
    if not child or not child.pk:
        return None
    return child.billing_plans.filter(sort_order=1).first() or child.billing_plans.order_by("sort_order", "pk").first()


def next_plan_sort_order(child):
    last = child.billing_plans.order_by("-sort_order").first()
    return (last.sort_order + 1) if last else 1


def child_has_saved_plan(child):
    if child.billing_plans.exists():
        return True
    plan = (child.billing_plan or "").strip().lower()
    return bool(
        child.billing_amount is not None
        or child.auto_charge
        or child.next_charge_date
        or child.charge_weekday is not None
        or child.charge_month_day is not None
        or (plan and plan != "weekly")
    )


def ledger_charge_description(
    child,
    cadence,
    kind="tuition",
    period_label=None,
    description="",
    week_numbers=None,
    month_date=None,
    week_spans=None,
):
    """Automatic charge wording. Plan custom descriptions are ignored at post time."""
    from .agency_weeks import automatic_charge_name

    auto = automatic_charge_name(
        cadence,
        kind=kind,
        week_numbers=week_numbers,
        month_date=month_date,
        week_spans=week_spans,
    )
    if auto:
        return auto
    if kind == "4cs_copay":
        base = f"{cadence or 'Copay'} — {child.name}"
        if period_label:
            base = f"{base} ({period_label})"
    else:
        base = f"{cadence or 'Plan'} tuition — {child.name}"
        if period_label:
            base = f"{base} ({period_label})"
    return base


def plan_description_for(child, plan=None):
    if plan is not None:
        return (plan.description or "").strip()
    primary = primary_billing_plan(child)
    return (primary.description or "").strip() if primary else ""


AUTO_CHARGE_REWRITE_DATE = date(2026, 10, 15)
_SKIP_REWRITE = re.compile(
    r"membership|late fee|late pickup|drop[- ]?in|refund",
    re.I,
)
_AUTO_HINT = re.compile(
    r"cc wk|monthly charge|weekly charge|bi-weekly|biweekly|copay|4cs",
    re.I,
)
_CC_WK_PAIR = re.compile(r"CC WK\s+(\d+)\s*[–&-]+\s*(\d+)", re.I)
_CC_WK = re.compile(r"CC WK\s+(\d+)", re.I)
_WK_LIST = re.compile(r"(?:for\s+)?(?:Wk|CC WK)\s+([\d,\s]+)", re.I)


def looks_like_auto_plan_charge(description):
    text = description or ""
    if _SKIP_REWRITE.search(text):
        return False
    return bool(_AUTO_HINT.search(text))


def _kind_from_description(text):
    lower = (text or "").lower()
    if "agency" in lower:
        return "4cs_agency"
    if "4cs" in lower or "copay" in lower:
        return "4cs_copay"
    return "tuition"


def _cadence_from_description(text, fallback="Weekly"):
    lower = (text or "").lower()
    if "monthly" in lower:
        return "Monthly"
    if "bi-weekly" in lower or "biweekly" in lower or "bi weekly" in lower:
        return "Bi-weekly"
    if "weekly" in lower:
        return "Weekly"
    return fallback


def _numbers_from_description(text):
    pair = _CC_WK_PAIR.search(text or "")
    if pair:
        return [int(pair.group(1)), int(pair.group(2))]
    listed = _WK_LIST.search(text or "")
    if listed:
        blob = listed.group(1) or ""
        return [int(n) for n in re.findall(r"\d+", blob)]
    return [int(n) for n in _CC_WK.findall(text or "")]


def _spans_for_numbers(numbers, calendar=None):
    from .agency_weeks import listed_program_weeks

    by_number = {}
    for week in listed_program_weeks(calendar):
        by_number.setdefault(week.week_number, week)
    ordered = []
    spans = []
    for number in numbers or []:
        week = by_number.get(int(number))
        if not week:
            continue
        ordered.append(week.week_number)
        spans.append((week.week_start, week.week_end))
    return ordered, spans


def _biweekly_numbers(numbers, calendar=None):
    from .agency_weeks import listed_program_weeks

    if len(numbers) >= 2:
        return numbers[:2]
    if not numbers:
        return numbers
    weeks = listed_program_weeks(calendar)
    current = None
    for week in weeks:
        if week.week_number == numbers[0]:
            current = week
            break
    if not current:
        return [numbers[0], numbers[0] + 1]
    found = []
    taking = False
    for week in weeks:
        if week.week_start == current.week_start:
            taking = True
        if taking:
            found.append(week.week_number)
        if len(found) >= 2:
            break
    return found or numbers


def rebuilt_auto_charge_description(entry):
    from .agency_weeks import (
        automatic_charge_name,
        billing_month_date_for_charge,
        cadence_key,
        program_weeks_covering_charge,
    )

    text = entry.description or ""
    kind = _kind_from_description(text)
    cadence = _cadence_from_description(text)
    if entry.child_name:
        child = (
            PortalChild.objects.filter(family=entry.family, name=entry.child_name)
            .select_related("family")
            .first()
        )
        if child:
            family_type = (child.family.billing_type or "").strip().lower()
            if kind == "tuition" and family_type.startswith("4"):
                kind = "4cs_copay"
            if child.billing_plan and cadence_key(child.billing_plan) == cadence_key(cadence):
                cadence = child.billing_plan
    numbers = _numbers_from_description(text)
    if cadence_key(cadence) == "biweekly":
        numbers = _biweekly_numbers(numbers)
    if numbers:
        numbers, spans = _spans_for_numbers(numbers)
    else:
        weeks = program_weeks_covering_charge(entry.date, cadence)
        numbers = [week.week_number for week in weeks if getattr(week, "week_number", None)]
        spans = [(week.week_start, week.week_end) for week in weeks]
    return automatic_charge_name(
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


def rewrite_auto_charge_descriptions(on_date=None):
    """Update descriptions only for auto plan charges posted on on_date."""
    on_date = on_date or AUTO_CHARGE_REWRITE_DATE
    updated = []
    qs = PortalLedgerEntry.objects.filter(date=on_date, entry_type="charge", is_manual=False)
    for entry in qs:
        if not looks_like_auto_plan_charge(entry.description):
            continue
        new_desc = rebuilt_auto_charge_description(entry)
        if new_desc and new_desc != entry.description:
            entry.description = new_desc[:255]
            entry.save(update_fields=["description"])
            updated.append(entry)
    return updated




def monthly_schedule_rows(weekly_rate, scholarship=None, calendar=None, on_date=None):
    """Upcoming program-year months with week counts and amounts.

    Family-pays after scholarship uses the same ratio as weekly copay.
    """
    from .agency_weeks import (
        configured_month_keys,
        format_week_label,
        parse_money,
        MONEY,
    )

    from .agency_weeks import monthly_charge_name, numbered_weeks_for_month

    weekly = weekly_rate if isinstance(weekly_rate, Decimal) else parse_money(weekly_rate or 0)
    rows = []
    for year, month in configured_month_keys(calendar, on_date=on_date):
        numbered = numbered_weeks_for_month(year, month, calendar=calendar)
        if not numbered:
            continue
        count = len(numbered)
        numbers = [week.week_number for week in numbered if getattr(week, "week_number", None)]
        gross = (weekly * Decimal(count)).quantize(MONEY)
        family_pays, discount = parent_copay_after_scholarship(scholarship, gross)
        week_labels = [format_week_label(week.week_start, week.week_end) for week in numbered]
        month_date = date(year, month, 1)
        charge_name = monthly_charge_name(month_date, numbers)
        cc_display = ", ".join(f"CC WK {n}" for n in numbers)
        rows.append(
            {
                "year": year,
                "month": month,
                "label": month_date.strftime("%B %Y"),
                "week_count": count,
                "week_numbers": numbers,
                "week_labels": week_labels,
                "week_labels_display": " · ".join(part for part in (cc_display, ", ".join(week_labels)) if part),
                "charge_name": charge_name,
                "amount": f"{gross:.2f}",
                "amount_value": gross,
                "family_pays": f"{family_pays:.2f}",
                "family_pays_value": family_pays,
                "discount": f"{discount:.2f}",
                "formula": f"{count} × ${weekly:.2f} = ${gross:.2f}",
                "has_scholarship": bool(scholarship and discount > 0),
            }
        )
    return rows


def serialize_billing_plan(plan, child=None):
    child = child or plan.child
    kind = (plan.billing_kind or "").lower()
    if kind == "4cs":
        billing_type = "4Cs"
    elif kind == "scholarship":
        billing_type = "Scholarship"
    elif kind == "private":
        billing_type = "Private pay"
    else:
        billing_type = child.family.billing_type or "Private pay"
    from .agency_weeks import cadence_key, weekly_rate_for_plan

    amount = effective_plan_amount(child, plan)
    if plan_uses_4cs_copay(child, plan):
        profile = agency_profile_covering(child)
        weekly = profile.weekly_copay if profile is not None else None
    else:
        weekly = weekly_rate_for_plan(plan)
    assignment = active_scholarship_for_plan(child, plan)
    schedule = []
    if cadence_key(plan.billing_plan) == "monthly" and weekly is not None:
        schedule = monthly_schedule_rows(weekly, scholarship=assignment)
    row = {
        "id": plan.pk,
        "description": plan.description or "",
        "plan": plan.billing_plan or "Weekly",
        "amount": _money_text(amount),
        "amount_display": _money_text(amount) or "—",
        "weekly_rate": _money_text(weekly),
        "monthly_schedule": schedule,
        "auto_charge": plan.auto_charge,
        "next_charge_date": plan.next_charge_date.isoformat() if plan.next_charge_date else "",
        "charge_weekday": "" if plan.charge_weekday is None else plan.charge_weekday,
        "charge_month_day": "" if plan.charge_month_day is None else plan.charge_month_day,
        "auto_charge_label": plan_repeat_label(plan),
        "billing_type": billing_type,
        "is_primary": plan.sort_order == 1,
        "scholarship_fund_id": "",
        "full_rate": "",
        "parent_amount": "",
        "scholarship_name": "",
        "scholarship_discount": "",
    }
    if assignment:
        row.update(scholarship_display_fields(assignment))
    return row


def serialize_child_primary_plan(child, extra=None):
    extra = extra or {}
    shown = extra.get("amount")
    if shown in (None, "", "—"):
        shown = _money_text(effective_plan_amount(child))
    row = {
        "id": extra.get("id", ""),
        "description": extra.get("description", ""),
        "plan": extra.get("plan") or child.billing_plan or "Weekly",
        "amount": shown if shown not in (None, "—") else "",
        "amount_display": shown or "—",
        "auto_charge": extra.get("auto_charge", child.auto_charge),
        "next_charge_date": extra.get("next_charge_date")
        or (child.next_charge_date.isoformat() if child.next_charge_date else ""),
        "charge_weekday": extra.get("charge_weekday", "" if child.charge_weekday is None else child.charge_weekday),
        "charge_month_day": extra.get("charge_month_day", "" if child.charge_month_day is None else child.charge_month_day),
        "auto_charge_label": extra.get("auto_charge_label") or plan_repeat_label(child),
        "billing_type": extra.get("type") or child.family.billing_type or "Private pay",
        "weekly_rate": extra.get("weekly_rate")
        or (f"{child.weekly_rate:.2f}" if child.weekly_rate is not None else ""),
        "is_primary": True,
        "scholarship_fund_id": extra.get("scholarship_fund_id") or "",
        "full_rate": extra.get("full_rate") or "",
        "parent_amount": extra.get("parent_amount") or "",
        "scholarship_name": extra.get("scholarship_name") or "",
        "scholarship_discount": extra.get("scholarship_discount") or "",
        "monthly_schedule": extra.get("monthly_schedule") or [],
    }
    return row


def sync_plan_from_child(child, plan=None, description=None, billing_kind=None, program_key=None):
    plan = plan or primary_billing_plan(child)
    if plan is None and (not getattr(child, "is_active", True) or getattr(child, "billing_cleared", False)):
        return None
    fields = {
        "billing_plan": child.billing_plan or "Weekly",
        "billing_amount": child.billing_amount,
        "weekly_rate": child.weekly_rate,
        "auto_charge": child.auto_charge,
        "next_charge_date": child.next_charge_date,
        "last_auto_charge_date": child.last_auto_charge_date,
        "charge_weekday": child.charge_weekday,
        "charge_month_day": child.charge_month_day,
        "sort_order": 1,
    }
    if description is not None:
        fields["description"] = (description or "").strip()
    if billing_kind is not None:
        fields["billing_kind"] = billing_kind
    if program_key is not None:
        fields["program_key"] = (program_key or "").strip()
    if plan:
        for name, value in fields.items():
            setattr(plan, name, value)
        plan.save()
        return plan
    fields.setdefault("description", "")
    fields.setdefault("billing_kind", billing_kind_from_type(child.family.billing_type))
    fields.setdefault("program_key", (program_key or "").strip())
    return PortalChildBillingPlan.objects.create(child=child, **fields)


def sync_child_from_plan(child, plan):
    child.billing_plan = plan.billing_plan or child.billing_plan
    child.billing_amount = plan.billing_amount
    child.weekly_rate = plan.weekly_rate
    child.auto_charge = plan.auto_charge
    child.next_charge_date = plan.next_charge_date
    child.last_auto_charge_date = plan.last_auto_charge_date
    child.charge_weekday = plan.charge_weekday
    child.charge_month_day = plan.charge_month_day
    child.save(
        update_fields=[
            "billing_plan",
            "billing_amount",
            "weekly_rate",
            "auto_charge",
            "next_charge_date",
            "last_auto_charge_date",
            "charge_weekday",
            "charge_month_day",
        ]
    )
    return child


def ensure_primary_billing_plan(child):
    plan = primary_billing_plan(child)
    if plan:
        return plan
    if not getattr(child, "is_active", True) or getattr(child, "billing_cleared", False):
        return None
    return sync_plan_from_child(child)


from .parent_services import get_billing_live

WEEKDAYS = (
    (0, "Monday"),
    (1, "Tuesday"),
    (2, "Wednesday"),
    (3, "Thursday"),
    (4, "Friday"),
    (5, "Saturday"),
    (6, "Sunday"),
)
MONTH_DAYS = [(0, "Last day of month")] + [(day, str(day)) for day in range(1, 32)]


def _parse_amount(value, allow_zero=False):
    try:
        amount = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, TypeError):
        raise ValueError("Enter a valid dollar amount.")
    if amount < 0 or (amount == 0 and not allow_zero):
        raise ValueError("Amount must be greater than zero.")
    return amount.quantize(Decimal("0.01"))


def attach_ledger_running_balances(ledger):
    """Running tuition total after each displayed row (newest first).

    Same math as the billing banner: charges minus payments/credits/discounts.
    Stripe processing fees stay in the Fee column and do not move the total.
    """
    if not ledger:
        return ledger
    running = Decimal("0")
    for row in reversed(ledger):
        try:
            delta = Decimal(str(row.get("signed_amount") or "0"))
        except (InvalidOperation, TypeError):
            delta = Decimal("0")
        running += delta
        row["running_balance"] = f"{running:.2f}"
        row["running_has_credit"] = running < 0
    return ledger


def prepare_billing_for_staff(family, permissions, unit=None):
    billing = get_billing_live(family)
    entries = list(PortalLedgerEntry.objects.filter(family=family).order_by("-date", "-created_at"))
    if entries:
        if unit:
            from .unit_visibility import filter_ledger_entries_for_unit

            entries = filter_ledger_entries_for_unit(entries, family, unit)
        from .processing_fees import display_ledger_paid_totals

        payments = list(family.payments.all())
        ledger = []
        for entry in entries:
            paid, fee, applied = display_ledger_paid_totals(entry, payments)
            if entry.entry_type in ("payment", "discount", "credit"):
                amount = f"{paid:.2f}" if entry.entry_type == "payment" else f"{applied:.2f}"
            else:
                amount = f"{entry.amount:.2f}"
            offline_payment = entry.entry_type == "payment" and is_offline_staff_payment(entry)
            method_label = ""
            if entry.entry_type == "payment":
                method_label = method_label_for_reference(payments, entry.reference_number)
                if not method_label:
                    matched = matching_in_person_payment(entry)
                    method_label = (matched.method_label if matched else "") or ""
            row = {
                "id": entry.pk,
                "date": entry.date.isoformat(),
                "child": entry.child_name,
                "type": entry.entry_type,
                "description": entry.description,
                "amount": amount,
                "fee": f"{fee:.2f}" if entry.entry_type == "payment" and fee else "",
                "applied": f"{applied:.2f}",
                "signed_amount": f"{(entry.amount or Decimal('0')):.2f}",
                "manual": entry.is_manual,
                "editable": entry.entry_type in EDITABLE_LEDGER_TYPES,
                "offline_payment": offline_payment,
                "payment_method": _offline_method_from_entry(entry) if offline_payment else "",
                "reference_number": entry.reference_number or "",
            }
            if entry.entry_type == "payment":
                attach_ledger_reference(
                    row,
                    entry.description,
                    entry.reference_number,
                    method_label,
                )
                if not row.get("payment_method"):
                    kind = (row.get("method") or "").strip().lower().replace(" ", "_")
                    if kind in OFFLINE_PAYMENT_LABELS:
                        row["payment_method"] = kind
                    elif offline_payment:
                        row["payment_method"] = _offline_method_from_entry(entry)
            elif entry.entry_type == "refund":
                attach_ledger_reference(
                    row,
                    entry.description,
                    entry.reference_number,
                    "Check",
                )
            ledger.append(row)
        billing["ledger"] = ledger
    if unit:
        from .unit_visibility import filter_billing_dict_for_unit

        billing = filter_billing_dict_for_unit(billing, family, unit)
    attach_ledger_running_balances(billing.get("ledger") or [])
    return prepare_billing_preview(billing, permissions)


def get_family_for_billing(family_slug, unit=None, family_id=None):
    from .member_admin import resolve_family

    return resolve_family(family_slug=family_slug, family_id=family_id, unit=unit)


@transaction.atomic
def post_charge(family, child_name, charge_type, amount, entry_date, description, is_manual=True, notify=True):
    amount = _parse_amount(amount)
    label = description.strip() or charge_type.replace("_", " ").title()
    entry = PortalLedgerEntry.objects.create(
        family=family,
        child_name=child_name,
        date=entry_date,
        entry_type="charge",
        description=label,
        amount=amount,
        is_manual=is_manual,
    )
    from .family_list import sync_family_balance_from_ledger

    sync_family_balance_from_ledger(family)
    if notify:
        from .email_templates import notify_charge_posted

        notify_charge_posted(family, entry)
    return entry


@transaction.atomic
def post_credit(family, child_name, amount, entry_date, reason):
    amount = _parse_amount(amount)
    PortalLedgerEntry.objects.create(
        family=family,
        child_name=child_name,
        date=entry_date,
        entry_type="credit",
        description=reason.strip(),
        amount=-amount,
        is_manual=True,
    )
    from .family_list import sync_family_balance_from_ledger

    sync_family_balance_from_ledger(family)


@transaction.atomic
def post_discount(family, child_name, amount, entry_date, description, is_manual=False):
    amount = _parse_amount(amount)
    PortalLedgerEntry.objects.create(
        family=family,
        child_name=child_name,
        date=entry_date,
        entry_type="discount",
        description=description.strip() or "Scholarship discount",
        amount=-amount,
        is_manual=is_manual,
    )
    from .family_list import sync_family_balance_from_ledger

    sync_family_balance_from_ledger(family)


def _scholarship_is_active(row, on_date):
    if (row.status or "").lower() != "active":
        return False
    if row.start_date and row.start_date > on_date:
        return False
    if row.end_date and row.end_date < on_date:
        return False
    return True


_SCHOLARSHIP_PLAN_COLUMN = None


def scholarship_billing_plan_column_exists():
    """True when migration 0040 has added billing_plan_id.

    Live can ship the multi-plan code before migrate; querying the FK then
    500s the Plans tab. Callers skip the column until it exists.
    """
    global _SCHOLARSHIP_PLAN_COLUMN
    if _SCHOLARSHIP_PLAN_COLUMN is not None:
        return _SCHOLARSHIP_PLAN_COLUMN
    table = PortalScholarshipAssignment._meta.db_table
    try:
        columns = {
            col.name
            for col in connection.introspection.get_table_description(connection.cursor(), table)
        }
        _SCHOLARSHIP_PLAN_COLUMN = "billing_plan_id" in columns
    except Exception:
        _SCHOLARSHIP_PLAN_COLUMN = False
    return _SCHOLARSHIP_PLAN_COLUMN


def scholarship_rows_for_child(child):
    if not child:
        return []
    qs = child.scholarships.select_related("fund")
    if scholarship_billing_plan_column_exists():
        qs = qs.select_related("billing_plan")
    else:
        qs = qs.defer("billing_plan")
    try:
        return list(qs.all())
    except Exception:
        return []


def scholarship_display_fields(assignment):
    """Template-safe scholarship fields. Missing fund/amounts must not 500."""
    empty = {
        "scholarship_fund_id": "",
        "full_rate": "",
        "parent_amount": "",
        "scholarship_name": "",
        "scholarship_discount": "",
    }
    if not assignment:
        return empty
    full = assignment.full_rate or Decimal("0")
    parent = assignment.parent_amount or Decimal("0")
    try:
        fund = assignment.fund
    except Exception:
        fund = None
    discount = full - parent
    return {
        "scholarship_fund_id": assignment.fund_id or "",
        "full_rate": f"{full:.2f}",
        "parent_amount": f"{parent:.2f}",
        "scholarship_name": fund.name if fund else "",
        "scholarship_discount": f"{discount:.2f}",
    }


def _assignment_plan_id(row):
    if not scholarship_billing_plan_column_exists():
        return None
    try:
        return row.billing_plan_id
    except Exception:
        return None


def active_scholarship_for_child(child, on_date=None):
    on_date = on_date or timezone.localdate()
    for row in scholarship_rows_for_child(child):
        if _scholarship_is_active(row, on_date):
            return row
    return None


def active_scholarship_for_plan(child, plan=None, on_date=None):
    """Return the scholarship that belongs to this plan only.

    A scholarship on after-care must not change before-care. Legacy rows with
    no billing_plan still apply to the primary plan only.
    """
    if not child:
        return None
    on_date = on_date or timezone.localdate()
    plan_row = plan if isinstance(plan, PortalChildBillingPlan) else None
    if plan_row is None:
        plan_row = primary_billing_plan(child)
        is_primary = True
    else:
        is_primary = plan_row.sort_order == 1 or plan_row == primary_billing_plan(child)
    plan_id = plan_row.pk if plan_row else None
    for row in scholarship_rows_for_child(child):
        if not _scholarship_is_active(row, on_date):
            continue
        assigned_plan_id = _assignment_plan_id(row)
        if assigned_plan_id:
            if plan_id and assigned_plan_id == plan_id:
                return row
            continue
        if is_primary:
            return row
    return None


def parent_copay_after_scholarship(scholarship, copay_amount):
    """Return (family_pays, discount) for a copay or tuition charge.

    The scholarship ratio (family portion / amount before scholarship) scales
    to this period's charge. Agency week amounts are never changed here.
    Preview and posting both use this formula so net amounts stay aligned.
    """
    copay = copay_amount or Decimal("0")
    if copay <= 0 or not scholarship or not scholarship.full_rate:
        return copay, Decimal("0")
    full = scholarship.full_rate
    parent = scholarship.parent_amount or Decimal("0")
    if full <= 0 or parent >= full:
        return copay, Decimal("0")
    family_pays = (copay * parent / full).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if family_pays < 0:
        family_pays = Decimal("0")
    if family_pays > copay:
        family_pays = copay
    return family_pays, copay - family_pays


def _preview_scholarship_discount(child, target, charge_date, charge_amount):
    """Discount posting would apply for this plan and charge date, or None."""
    if not charge_amount:
        return None
    scholarship = active_scholarship_for_plan(child, _plan_row_of(target), charge_date)
    if not scholarship:
        return None
    _family_pays, discount = parent_copay_after_scholarship(scholarship, charge_amount)
    if discount <= 0:
        return None
    return discount


def _scholarship_start_date(next_charge_date=None):
    """Scholarship must be active on the first charge date, even when that date is in the past."""
    today = timezone.localdate()
    if next_charge_date and next_charge_date < today:
        return next_charge_date
    return today


def _apply_plan_scholarship(
    child,
    scholarship_fund_id=None,
    scholarship_full_rate=None,
    scholarship_parent_amount=None,
    fallback_full_rate=None,
    full_rate_error="Enter the plan rate before the scholarship.",
    start_date=None,
    billing_plan=None,
):
    """Attach a scholarship to one billing plan. Empty fund means no change."""
    if scholarship_fund_id in (None, ""):
        return None
    full_rate = scholarship_full_rate if scholarship_full_rate not in (None, "") else fallback_full_rate
    if scholarship_parent_amount in (None, ""):
        raise ValueError("Enter how much the family pays after the scholarship.")
    if full_rate in (None, ""):
        raise ValueError(full_rate_error)
    return apply_scholarship_to_child_plan(
        child,
        scholarship_fund_id,
        full_rate,
        scholarship_parent_amount,
        start_date=start_date or timezone.localdate(),
        billing_plan=billing_plan,
    )


def _apply_four_cs_plan_scholarship(
    child,
    scholarship_fund_id=None,
    scholarship_full_rate=None,
    scholarship_parent_amount=None,
    fallback_full_rate=None,
    start_date=None,
    billing_plan=None,
):
    """Attach a scholarship to a 4Cs plan (copay only)."""
    return _apply_plan_scholarship(
        child,
        scholarship_fund_id=scholarship_fund_id,
        scholarship_full_rate=scholarship_full_rate,
        scholarship_parent_amount=scholarship_parent_amount,
        fallback_full_rate=fallback_full_rate,
        full_rate_error="Enter the parent copay before the scholarship.",
        start_date=start_date,
        billing_plan=billing_plan,
    )


def apply_scholarship_to_child_plan(child, fund_id, full_rate, parent_amount, start_date=None, billing_plan=None):
    fund = PortalScholarshipFund.objects.filter(pk=fund_id, is_active=True).first()
    if not fund:
        raise ValueError("Select a scholarship type. Add it first on the Scholarships page.")
    full = _parse_amount(full_rate)
    parent = _parse_amount(parent_amount, allow_zero=True)
    if parent > full:
        raise ValueError("Family portion cannot be more than the amount before the scholarship.")
    assignment = None
    if billing_plan is not None:
        assignment = child.scholarships.filter(billing_plan=billing_plan).select_related("fund").first()
        if assignment is None:
            assignment = child.scholarships.filter(billing_plan__isnull=True, status="Active").select_related("fund").first()
    else:
        assignment = (
            child.scholarships.filter(status="Active").select_related("fund").first()
            or child.scholarships.filter(fund=fund).first()
        )
    if assignment:
        assignment.fund = fund
        assignment.full_rate = full
        assignment.parent_amount = parent
        assignment.status = "Active"
        if start_date:
            assignment.start_date = start_date
        if billing_plan is not None:
            assignment.billing_plan = billing_plan
        assignment.save()
    else:
        assignment = PortalScholarshipAssignment.objects.create(
            child=child,
            billing_plan=billing_plan,
            fund=fund,
            full_rate=full,
            parent_amount=parent,
            start_date=start_date,
            status="Active",
        )
    return assignment


def _post_plan_scholarship_discount(child, scholarship, charge_date, charge_amount, note=""):
    """Credit only the scholarship that belongs to the plan just charged."""
    if not scholarship or not scholarship.full_rate or not charge_amount or charge_amount <= 0:
        return
    _family_pays, discount = parent_copay_after_scholarship(scholarship, charge_amount)
    if discount <= 0:
        return
    description = f"{scholarship.fund.name} scholarship"
    post_discount(child.family, child.name, discount, charge_date, description)


def staff_payment_method_label(method):
    key = (method or "").strip()
    if key in STAFF_PAYMENT_METHOD_LABELS:
        return STAFF_PAYMENT_METHOD_LABELS[key]
    return key or "Cash"


def staff_payment_note(method, note="", check_number="", money_order_number=""):
    """Return the human ledger note and the Check / money order number.

    The number is stored on ``reference_number`` and shown beside the payment.
    It is not written into the description.
    """
    note = (note or "").strip()
    key = (method or "").strip().lower().replace(" ", "_")
    if key == "check":
        return note, (check_number or money_order_number or "").strip()
    if key == "money_order":
        number = (money_order_number or check_number or "").strip()
        if not number:
            raise ValueError("Enter the money order number.")
        return note, number
    return note, ""


def datetime_for_entry_date(entry_date):
    """Aware local noon on ``entry_date`` so receipts and reports keep that calendar day."""
    if entry_date is None:
        return timezone.now()
    return timezone.make_aware(datetime.combine(entry_date, time(12, 0)))


def payment_effective_date(payment):
    """Calendar date this payment belongs on (local date of paid_at)."""
    when = getattr(payment, "paid_at", None) or getattr(payment, "created_at", None)
    if not when:
        return None
    return timezone.localtime(when).date()


@transaction.atomic
def post_payment(family, child_name, amount, entry_date, method_label, note="", reference_number=""):
    amount = _parse_amount(amount)
    if entry_date is None:
        entry_date = default_entry_date()
    description = note.strip() or f"In-person payment — {method_label}"
    reference = (reference_number or "").strip()
    PortalLedgerEntry.objects.create(
        family=family,
        child_name=child_name,
        date=entry_date,
        entry_type="payment",
        description=description,
        amount=-amount,
        is_manual=True,
        reference_number=reference,
    )
    from .family_list import sync_family_balance_from_ledger

    sync_family_balance_from_ledger(family)
    _record_in_person_receipt(
        family,
        amount,
        method_label,
        description,
        reference_number=reference,
        child_name=child_name,
        paid_at=datetime_for_entry_date(entry_date),
    )


OFFLINE_PAYMENT_LABELS = frozenset({"cash", "check", "money order", "money_order"})


def _payment_method_key(method_label="", description=""):
    from .payment_refs import payment_instrument_kind

    kind = payment_instrument_kind(method_label, description)
    if kind:
        return kind
    text = f"{method_label or ''} {description or ''}".lower()
    if "cash" in text:
        return "cash"
    return ""


def is_offline_staff_payment(entry):
    """True for staff-entered cash / check / money order ledger credits.

    Stripe card charges and parent portal card payments are not offline. Those
    stay on the ledger unless a dedicated refund/void path is used.
    """
    if not entry or getattr(entry, "entry_type", None) != "payment":
        return False
    if getattr(entry, "fee_amount", None):
        return False
    if not getattr(entry, "is_manual", False):
        return False
    method = _payment_method_key("", getattr(entry, "description", "") or "")
    if method in OFFLINE_PAYMENT_LABELS:
        return True
    payment = matching_in_person_payment(entry)
    if payment:
        if payment.stripe_session_id or payment.stripe_payment_intent_id:
            return False
        label = (payment.method_label or "").strip().lower().replace("_", " ")
        return label in {"cash", "check", "money order"} or not payment.method_label
    return True


def matching_in_person_payment(entry):
    if not entry or not getattr(entry, "family_id", None):
        return None
    qs = PortalPayment.objects.filter(
        family_id=entry.family_id,
        payment_kind="balance",
        status=PortalPayment.STATUS_PAID,
        amount=abs(entry.amount or Decimal("0")),
    )
    reference = (entry.reference_number or "").strip()
    if reference:
        match = qs.filter(reference_number=reference).first()
        if match:
            return match
    child = (entry.child_name or "").strip()
    dated = qs.filter(dropin_child=child)
    if entry.date:
        from django.db.models import Q

        dated = dated.filter(Q(paid_at__date=entry.date) | Q(paid_at__isnull=True))
    return dated.filter(stripe_session_id="", stripe_payment_intent_id="").first()


def _offline_method_from_entry(entry, payment=None):
    label = (getattr(payment, "method_label", None) or "") if payment else ""
    method = _payment_method_key(label, getattr(entry, "description", "") or "")
    if method in OFFLINE_PAYMENT_LABELS:
        return method
    if payment and not payment.stripe_session_id:
        return "cash"
    return "cash"


@transaction.atomic
def update_offline_payment(
    family,
    entry_id,
    *,
    payment_date=None,
    check_number="",
    money_order_number="",
    description=None,
):
    """Edit check / money order number and payment date on a staff cash/check/MO."""
    entry = PortalLedgerEntry.objects.filter(family=family, pk=entry_id).first()
    if not entry:
        raise ValueError("Ledger entry not found.")
    if not is_offline_staff_payment(entry):
        raise ValueError("Only cash, check, or money order payments can be edited this way.")
    payment = matching_in_person_payment(entry)
    method = _offline_method_from_entry(entry, payment)
    if method == "money_order":
        number = (money_order_number or check_number or "").strip()
        if not number:
            raise ValueError("Enter the money order number.")
        entry.reference_number = number
    elif method == "check":
        entry.reference_number = (check_number or money_order_number or "").strip()
    if payment_date is not None:
        entry.date = payment_date
    if description is not None:
        label = (description or "").strip()
        if label:
            if len(label) > 255:
                raise ValueError("Description is too long.")
            entry.description = label
    entry.save(update_fields=["date", "reference_number", "description"])
    if payment:
        payment.reference_number = entry.reference_number
        if payment_date is not None:
            payment.paid_at = datetime_for_entry_date(payment_date)
        payment.save(update_fields=["reference_number", "paid_at"])
    from .family_list import sync_family_balance_from_ledger

    sync_family_balance_from_ledger(family)
    return entry


def _next_in_person_receipt_no():
    today = timezone.localdate().strftime("%y%m%d")
    prefix = f"RCPT-{today}"
    count = PortalPayment.objects.filter(receipt_no__startswith=prefix).count() + 1
    return f"{prefix}-{count:03d}"


def _record_in_person_receipt(
    family, amount, method_label, description, reference_number="", child_name="", paid_at=None
):
    from .payment_refs import clean_in_person_method_label

    reference = (reference_number or "").strip()
    receipt_method = clean_in_person_method_label(method_label) or method_label
    if not receipt_method and description:
        receipt_method = description
    PortalPayment.objects.create(
        family=family,
        receipt_no=_next_in_person_receipt_no(),
        amount=amount,
        total_charged=amount,
        method_label=receipt_method,
        reference_number=reference,
        payment_kind="balance",
        dropin_child=child_name or "",
        status=PortalPayment.STATUS_PAID,
        paid_at=paid_at or timezone.now(),
        stripe_bank_status="not_stripe",
    )


class _DeletedCharge:
    def __init__(self, entry):
        self.child_name = entry.child_name
        self.description = entry.description
        self.date = entry.date
        self.amount = Decimal("0.00")


@transaction.atomic
def update_ledger_description(family, entry_id, description):
    entry = PortalLedgerEntry.objects.filter(family=family, pk=entry_id).first()
    if not entry:
        raise ValueError("Ledger entry not found.")
    if entry.entry_type not in EDITABLE_LEDGER_TYPES:
        raise ValueError("This description cannot be edited.")
    label = (description or "").strip()
    if not label:
        raise ValueError("Enter a description.")
    if len(label) > 255:
        raise ValueError("Description is too long.")
    entry.description = label
    entry.save(update_fields=["description"])
    return entry


@transaction.atomic
def update_ledger_amount(family, entry_id, amount, notify=True):
    entry = PortalLedgerEntry.objects.filter(family=family, pk=entry_id).first()
    if not entry:
        raise ValueError("Ledger entry not found.")
    if entry.entry_type not in ("charge", "membership", "credit", "discount"):
        raise ValueError("Only charge, membership, credit, and scholarship amounts can be edited.")
    previous = entry.amount
    parsed = _parse_amount(amount, allow_zero=True)
    new_amount = -parsed if entry.entry_type in ("credit", "discount") else parsed
    if new_amount == previous:
        return entry
    entry.amount = new_amount
    entry.save(update_fields=["amount"])
    from .family_list import sync_family_balance_from_ledger

    sync_family_balance_from_ledger(family)
    if notify and entry.entry_type in ("charge", "membership"):
        from .email_templates import notify_balance_updated

        notify_balance_updated(family, entry, previous_amount=previous)
    return entry


@transaction.atomic
def update_ledger_credit(family, entry_id, *, description=None, entry_date=None, amount=None):
    """Edit a staff-posted credit’s description, date, and amount, then recalc."""
    entry = PortalLedgerEntry.objects.filter(family=family, pk=entry_id).first()
    if not entry:
        raise ValueError("Ledger entry not found.")
    if entry.entry_type != "credit":
        raise ValueError("Only credits can be edited this way.")
    fields = []
    if description is not None:
        update_ledger_description(family, entry_id, description)
        entry.refresh_from_db()
    if entry_date is not None:
        entry.date = entry_date
        fields.append("date")
    if amount is not None and str(amount).strip() != "":
        parsed = _parse_amount(amount)
        new_amount = -parsed
        if new_amount != entry.amount:
            entry.amount = new_amount
            fields.append("amount")
    if fields:
        entry.save(update_fields=fields)
        if "amount" in fields:
            from .family_list import sync_family_balance_from_ledger

            sync_family_balance_from_ledger(family)
    return entry


@transaction.atomic
def delete_ledger_entry(family, entry_id, notify=False):
    entry = PortalLedgerEntry.objects.filter(family=family, pk=entry_id).first()
    if not entry:
        raise ValueError("Ledger entry not found.")
    if entry.entry_type not in ("payment", "credit", "discount", "charge", "membership"):
        raise ValueError("This entry cannot be deleted.")
    if entry.entry_type == "payment" and not is_offline_staff_payment(entry):
        raise ValueError("Card payments cannot be deleted here. Use a refund for Stripe charges.")
    snapshot = _DeletedCharge(entry) if entry.entry_type in ("charge", "membership") else None
    previous = entry.amount if entry.entry_type in ("charge", "membership") else None
    offline_payment = matching_in_person_payment(entry) if entry.entry_type == "payment" else None
    entry.delete()
    if offline_payment and not offline_payment.stripe_session_id and not offline_payment.stripe_payment_intent_id:
        offline_payment.delete()
    from .family_list import sync_family_balance_from_ledger

    sync_family_balance_from_ledger(family)
    if notify and snapshot is not None:
        from .email_templates import notify_balance_updated

        notify_balance_updated(family, snapshot, previous_amount=previous)


def default_entry_date():
    return timezone.localdate()


def _billing_type_matches(family_billing_type, filter_text):
    if not filter_text:
        return True
    return filter_text.lower() in (family_billing_type or "").lower()


def build_bulk_charge_preview(
    unit_slug=None,
    charge_mode="weekly_tuition",
    billing_filter="",
    custom_amount=None,
    custom_description="",
):
    rows = []
    families = PortalFamily.objects.select_related("unit").prefetch_related("children").filter(status="Active")
    if unit_slug:
        families = families.filter(unit__slug=unit_slug)

    if charge_mode == "weekly_tuition":
        for family in families:
            billing_type = family.billing_type or "Private pay"
            lowered = billing_type.lower()
            if "4cs" in lowered or "copay" in lowered:
                continue
            if not _billing_type_matches(billing_type, billing_filter):
                continue
            for child in family.children.filter(is_active=True):
                if not child.billing_amount or child.billing_amount <= 0:
                    continue
                rows.append(
                    {
                        "family_slug": family.slug,
                        "family_name": family.name,
                        "unit": family.unit.name,
                        "child_name": child.name,
                        "amount": child.billing_amount,
                        "amount_display": f"{child.billing_amount:.2f}",
                        "description": f"Weekly tuition — {child.name}",
                        "charge_type": "tuition",
                        "billing_type": billing_type,
                    }
                )
    elif charge_mode == "4cs_copay":
        profiles = PortalAgencyProfile.objects.select_related("child", "family", "family__unit", "unit")
        if unit_slug:
            profiles = profiles.filter(unit__slug=unit_slug)
        for profile in profiles:
            if profile.weekly_copay <= 0:
                continue
            family = profile.family
            if family.status != "Active":
                continue
            child_name = profile.child.name if profile.child else ""
            rows.append(
                {
                    "family_slug": family.slug,
                    "family_name": family.name,
                    "unit": profile.unit.name,
                    "child_name": child_name,
                    "amount": profile.weekly_copay,
                    "amount_display": f"{profile.weekly_copay:.2f}",
                    "description": f"Weekly 4Cs copay — {child_name or 'Child'}",
                    "charge_type": "4cs_copay",
                    "billing_type": family.billing_type or "4Cs copay",
                }
            )
    elif charge_mode == "custom":
        if not custom_amount:
            return []
        amount = _parse_amount(custom_amount)
        description = custom_description.strip() or "Charge"
        for family in families:
            billing_type = family.billing_type or ""
            if not _billing_type_matches(billing_type, billing_filter):
                continue
            rows.append(
                {
                    "family_slug": family.slug,
                    "family_name": family.name,
                    "unit": family.unit.name,
                    "child_name": "",
                    "amount": amount,
                    "amount_display": f"{amount:.2f}",
                    "description": description,
                    "charge_type": "manual",
                    "billing_type": billing_type or "—",
                }
            )
    return rows


@transaction.atomic
def post_bulk_charges(rows, entry_date):
    posted = 0
    for row in rows:
        family = PortalFamily.objects.filter(slug=row["family_slug"]).first()
        if not family:
            continue
        post_charge(
            family,
            row.get("child_name", ""),
            row.get("charge_type", "manual"),
            row["amount"],
            entry_date,
            row.get("description", ""),
        )
        posted += 1
    return posted


def get_org_ledger_live(limit=150, unit_slug=None):
    from .processing_fees import display_ledger_paid_totals

    qs = (
        PortalLedgerEntry.objects.select_related("family", "family__unit")
        .prefetch_related("family__payments")
        .order_by("-date", "-created_at")
    )
    if unit_slug:
        qs = qs.filter(family__unit__slug=unit_slug)
    entries = []
    for entry in qs[:limit]:
        credit_types = ("payment", "credit", "discount")
        payments = list(entry.family.payments.all()) if entry.family_id else []
        paid, fee, applied = display_ledger_paid_totals(entry, payments)
        display_amount = paid if entry.entry_type == "payment" else applied
        row = {
            "id": entry.pk,
            "date": entry.date.isoformat(),
            "family_slug": entry.family.slug,
            "family_name": entry.family.name,
            "unit": entry.family.unit.name,
            "child": entry.child_name or "—",
            "type": entry.entry_type,
            "description": entry.description,
            "amount": f"{display_amount:.2f}",
            "fee": f"{fee:.2f}" if entry.entry_type == "payment" and fee else "",
            "is_credit": entry.entry_type in credit_types,
            "manual": entry.is_manual,
        }
        if entry.entry_type == "payment":
            attach_ledger_reference(row, entry.description, entry.reference_number)
        elif entry.entry_type == "refund":
            attach_ledger_reference(row, entry.description, entry.reference_number, "Check")
        entries.append(row)
    return entries


def _parse_optional_int(value, minimum, maximum):
    if value in (None, ""):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if number < minimum or number > maximum:
        return None
    return number


def next_weekday_on_or_after(start, weekday):
    days_ahead = (weekday - start.weekday()) % 7
    return start + timedelta(days=days_ahead)


def month_day_in(year, month, month_day):
    last = calendar.monthrange(year, month)[1]
    if month_day == 0:
        return date(year, month, last)
    return date(year, month, min(month_day, last))


def next_month_day_on_or_after(start, month_day):
    candidate = month_day_in(start.year, start.month, month_day)
    if candidate >= start:
        return candidate
    month = start.month + 1
    year = start.year
    if month > 12:
        month = 1
        year += 1
    return month_day_in(year, month, month_day)


def first_plan_charge_date(start, plan, weekday=None, month_day=None):
    """Return the first charge date.

    An explicit start date is honored as-is so staff can post today's charge
    even when the repeat weekday or month-day is different. When no date is
    given, the next matching repeat day from today is used.
    """
    if start:
        return start
    start = timezone.localdate()
    label = (plan or "").lower()
    if "month" in label:
        return next_month_day_on_or_after(start, month_day if month_day is not None else start.day)
    if weekday is not None:
        return next_weekday_on_or_after(start, weekday)
    return start


def next_plan_charge_date(current, plan, weekday=None, month_day=None):
    if not current:
        return None
    after = current + timedelta(days=1)
    label = (plan or "").lower()
    if "month" in label:
        return next_month_day_on_or_after(after, month_day if month_day is not None else current.day)
    if "bi" in label:
        return current + timedelta(days=14)
    if weekday is not None:
        return next_weekday_on_or_after(after, weekday)
    return current + timedelta(days=7)


def plan_repeat_label(child):
    if not getattr(child, "auto_charge", False):
        return "Off"
    plan = (child.billing_plan or "").lower()
    weekday = getattr(child, "charge_weekday", None)
    month_day = getattr(child, "charge_month_day", None)
    next_date = child.next_charge_date.isoformat() if child.next_charge_date else ""
    if "month" in plan:
        if month_day == 0:
            repeat = "Monthly on the last day"
        elif month_day:
            repeat = f"Monthly on the {month_day}"
        else:
            repeat = "Monthly"
    elif weekday is not None and 0 <= weekday <= 6:
        day_name = WEEKDAYS[weekday][1]
        repeat = f"Every other {day_name}" if "bi" in plan else f"Every {day_name}"
    else:
        repeat = child.billing_plan or "Scheduled"
    if next_date:
        return f"{repeat} · next {next_date}"
    return repeat


def _assign_plan_amount(target, amount, plan_label=None, four_cs_profile=None):
    """Store the entered amount. Monthly plans treat that amount as the weekly rate."""
    if amount in (None, ""):
        return target
    parsed = _parse_amount(amount)
    target.billing_amount = parsed
    label = (plan_label or getattr(target, "billing_plan", "") or "").lower()
    if four_cs_profile and getattr(four_cs_profile, "weekly_copay", None) is not None:
        target.weekly_rate = four_cs_profile.weekly_copay
    elif "month" in label:
        target.weekly_rate = parsed
    return target


def _apply_plan_schedule(
    target,
    plan,
    amount=None,
    billing_type=None,
    auto_charge=None,
    next_charge_date=None,
    charge_weekday=None,
    charge_month_day=None,
    four_cs_profile=None,
):
    target.billing_plan = (plan or "").strip() or target.billing_plan
    billing_label = (billing_type or "").strip()
    if amount not in (None, "") and not four_cs_profile:
        _assign_plan_amount(target, amount, target.billing_plan)
    if four_cs_profile:
        from .agency_weeks import (
            FOUR_CS_WEEKLY_POST_WEEKDAY,
            cadence_key,
            next_thursday_on_or_after,
            next_unposted_parent_period,
            typical_parent_period_amount,
        )

        four_cs_cadence = cadence_key(target.billing_plan)
        four_cs_weekly = four_cs_cadence == "weekly"
        four_cs_biweekly = four_cs_cadence == "biweekly"
        target.billing_amount = typical_parent_period_amount(
            four_cs_profile,
            target.billing_plan,
            start_from=next_charge_date if four_cs_biweekly else None,
        )
        if four_cs_profile.weekly_copay is not None:
            target.weekly_rate = four_cs_profile.weekly_copay
        if four_cs_weekly and charge_weekday in (None, ""):
            charge_weekday = FOUR_CS_WEEKLY_POST_WEEKDAY
        if not next_charge_date:
            if four_cs_weekly:
                next_charge_date = next_thursday_on_or_after(timezone.localdate())
            elif four_cs_biweekly:
                next_charge_date = timezone.localdate()
            else:
                upcoming = next_unposted_parent_period(four_cs_profile, target.billing_plan)
                if upcoming:
                    next_charge_date = upcoming["start"]
    if auto_charge is not None:
        target.auto_charge = bool(auto_charge)
        if target.auto_charge and not target.billing_amount and not four_cs_profile:
            raise ValueError("Set a plan amount before turning on automatic charges.")
        if target.auto_charge:
            target.charge_weekday = _parse_optional_int(charge_weekday, 0, 6)
            target.charge_month_day = _parse_optional_int(charge_month_day, 0, 31)
            label = (target.billing_plan or "").lower()
            if four_cs_profile:
                target.next_charge_date = next_charge_date or timezone.localdate()
                if target.charge_weekday is None and target.next_charge_date:
                    target.charge_weekday = target.next_charge_date.weekday()
            elif "month" in label:
                target.charge_weekday = None
                if target.charge_month_day is None:
                    raise ValueError("Pick the day of the month this plan should repeat.")
                target.next_charge_date = first_plan_charge_date(
                    next_charge_date,
                    target.billing_plan,
                    weekday=target.charge_weekday,
                    month_day=target.charge_month_day,
                )
            else:
                target.charge_month_day = None
                if target.charge_weekday is None:
                    raise ValueError("Pick the weekday this plan should repeat.")
                target.next_charge_date = first_plan_charge_date(
                    next_charge_date,
                    target.billing_plan,
                    weekday=target.charge_weekday,
                    month_day=target.charge_month_day,
                )
        else:
            target.next_charge_date = None
            target.charge_weekday = None
            target.charge_month_day = None
    elif next_charge_date is not None:
        target.next_charge_date = next_charge_date
    return target


def _save_extra_billing_plan(
    child,
    family,
    existing=None,
    plan="Weekly",
    amount=None,
    billing_type=None,
    auto_charge=None,
    next_charge_date=None,
    charge_weekday=None,
    charge_month_day=None,
    description="",
    scholarship_fund_id=None,
    scholarship_full_rate=None,
    scholarship_parent_amount=None,
    program_key=None,
    skip_due_post=False,
):
    billing_label = (billing_type or "").strip()
    four_cs_profile = (
        agency_profile_for(child)
        if billing_label.lower() == "4cs" or "4cs" in billing_label.lower()
        else None
    )
    row = existing or PortalChildBillingPlan(
        child=child,
        sort_order=next_plan_sort_order(child),
    )
    if amount not in (None, "") and not four_cs_profile:
        _assign_plan_amount(row, amount, plan, four_cs_profile=four_cs_profile)
    _apply_plan_schedule(
        row,
        plan,
        amount=amount,
        billing_type=billing_type,
        auto_charge=auto_charge,
        next_charge_date=next_charge_date,
        charge_weekday=charge_weekday,
        charge_month_day=charge_month_day,
        four_cs_profile=four_cs_profile,
    )
    row.description = (description or "").strip()
    row.billing_kind = billing_kind_from_type(billing_label) or row.billing_kind or "private"
    from .billing_programs import infer_program_key

    row.program_key = infer_program_key(row.description, program_key=program_key) or (program_key or row.program_key or "")
    row.save()
    if four_cs_profile:
        _apply_four_cs_plan_scholarship(
            child,
            scholarship_fund_id=scholarship_fund_id,
            scholarship_full_rate=scholarship_full_rate,
            scholarship_parent_amount=scholarship_parent_amount,
            fallback_full_rate=row.billing_amount,
            start_date=_scholarship_start_date(row.next_charge_date or next_charge_date),
            billing_plan=row,
        )
    else:
        assignment = _apply_plan_scholarship(
            child,
            scholarship_fund_id=scholarship_fund_id,
            scholarship_full_rate=scholarship_full_rate,
            scholarship_parent_amount=scholarship_parent_amount,
            fallback_full_rate=row.billing_amount if row.billing_amount is not None else amount,
            start_date=_scholarship_start_date(row.next_charge_date or next_charge_date),
            billing_plan=row,
        )
        if assignment and row.billing_amount is None and assignment.full_rate is not None:
            _assign_plan_amount(row, assignment.full_rate, plan)
            row.save(update_fields=["billing_amount", "weekly_rate"])
    posted = []
    if (
        not skip_due_post
        and row.auto_charge
        and row.next_charge_date
        and row.next_charge_date <= timezone.localdate()
    ):
        posted = run_due_plan_charges(child=child, plan=row)
    return child, posted


@transaction.atomic
def update_child_billing_plan(
    family,
    child_name,
    plan,
    amount=None,
    billing_type=None,
    auto_charge=None,
    next_charge_date=None,
    charge_weekday=None,
    charge_month_day=None,
    scholarship_fund_id=None,
    scholarship_full_rate=None,
    scholarship_parent_amount=None,
    description=None,
    plan_id=None,
    create_new=False,
    program_key=None,
    skip_due_post=False,
):
    child = family.children.filter(name=child_name, is_active=True).first()
    if not child:
        raise ValueError("Child not found on this family account.")
    existing_plan = None
    if plan_id:
        existing_plan = child.billing_plans.filter(pk=plan_id).first()
        if not existing_plan:
            raise ValueError("Plan not found on this child.")
    is_extra = False
    if create_new:
        is_extra = child_has_saved_plan(child)
        if is_extra:
            ensure_primary_billing_plan(child)
            existing_plan = None
    elif existing_plan and existing_plan.sort_order != 1 and existing_plan != primary_billing_plan(child):
        is_extra = True
    if is_extra:
        return _save_extra_billing_plan(
            child,
            family,
            existing=existing_plan,
            plan=plan,
            amount=amount,
            billing_type=billing_type,
            auto_charge=auto_charge,
            next_charge_date=next_charge_date,
            charge_weekday=charge_weekday,
            charge_month_day=charge_month_day,
            description="" if description is None else description,
            scholarship_fund_id=scholarship_fund_id,
            scholarship_full_rate=scholarship_full_rate,
            scholarship_parent_amount=scholarship_parent_amount,
            program_key=program_key,
            skip_due_post=skip_due_post,
        )
    child.billing_plan = plan.strip() or child.billing_plan
    billing_label = (billing_type or "").strip()
    four_cs_profile = agency_profile_for(child) if billing_label.lower() == "4cs" or "4cs" in billing_label.lower() else None
    target_plan = existing_plan if existing_plan and existing_plan.sort_order == 1 else ensure_primary_billing_plan(child)
    if billing_label.lower() == "scholarship":
        parent_amount = scholarship_parent_amount if scholarship_parent_amount not in (None, "") else amount
        assignment = apply_scholarship_to_child_plan(
            child,
            scholarship_fund_id,
            scholarship_full_rate,
            parent_amount,
            start_date=_scholarship_start_date(next_charge_date),
            billing_plan=target_plan,
        )
        child.billing_amount = assignment.parent_amount
    elif not four_cs_profile:
        assignment = _apply_plan_scholarship(
            child,
            scholarship_fund_id=scholarship_fund_id,
            scholarship_full_rate=scholarship_full_rate,
            scholarship_parent_amount=scholarship_parent_amount,
            fallback_full_rate=amount if amount not in (None, "") else child.billing_amount,
            start_date=_scholarship_start_date(next_charge_date),
            billing_plan=target_plan,
        )
        # Keep the plan amount as full tuition before scholarship. Family-pays
        # lives on the scholarship assignment — do not replace the monthly/weekly rate.
        if amount not in (None, ""):
            _assign_plan_amount(child, amount, child.billing_plan)
        elif assignment and assignment.full_rate is not None:
            _assign_plan_amount(child, assignment.full_rate, child.billing_plan)
    elif amount not in (None, ""):
        _assign_plan_amount(child, amount, child.billing_plan)
    if four_cs_profile:
        from .agency_weeks import (
            FOUR_CS_WEEKLY_POST_WEEKDAY,
            cadence_key,
            next_thursday_on_or_after,
            next_unposted_parent_period,
            typical_parent_period_amount,
        )

        four_cs_cadence = cadence_key(child.billing_plan)
        four_cs_weekly = four_cs_cadence == "weekly"
        four_cs_biweekly = four_cs_cadence == "biweekly"
        child.billing_amount = typical_parent_period_amount(
            four_cs_profile,
            child.billing_plan,
            start_from=next_charge_date if four_cs_biweekly else None,
        )
        if four_cs_profile.weekly_copay is not None:
            child.weekly_rate = four_cs_profile.weekly_copay
        _apply_four_cs_plan_scholarship(
            child,
            scholarship_fund_id=scholarship_fund_id,
            scholarship_full_rate=scholarship_full_rate,
            scholarship_parent_amount=scholarship_parent_amount,
            fallback_full_rate=child.billing_amount,
            start_date=_scholarship_start_date(next_charge_date),
            billing_plan=target_plan,
        )
        if four_cs_weekly and charge_weekday in (None, ""):
            charge_weekday = FOUR_CS_WEEKLY_POST_WEEKDAY
        if not next_charge_date:
            if four_cs_weekly:
                next_charge_date = next_thursday_on_or_after(timezone.localdate())
            elif four_cs_biweekly:
                # Start from the day staff is saving — never the contract week
                # range, which can begin before the child or program starts.
                next_charge_date = timezone.localdate()
            else:
                upcoming = next_unposted_parent_period(four_cs_profile, child.billing_plan)
                if upcoming:
                    next_charge_date = upcoming["start"]
    if auto_charge is not None:
        child.auto_charge = bool(auto_charge)
        if child.auto_charge and not child.billing_amount and not four_cs_profile:
            raise ValueError("Set a plan amount before turning on automatic charges.")
        if child.auto_charge:
            child.charge_weekday = _parse_optional_int(charge_weekday, 0, 6)
            child.charge_month_day = _parse_optional_int(charge_month_day, 0, 31)
            label = (child.billing_plan or "").lower()
            if four_cs_profile:
                child.next_charge_date = next_charge_date or timezone.localdate()
                if child.charge_weekday is None and child.next_charge_date:
                    child.charge_weekday = child.next_charge_date.weekday()
            elif "month" in label:
                child.charge_weekday = None
                if child.charge_month_day is None:
                    raise ValueError("Pick the day of the month this plan should repeat.")
                child.next_charge_date = first_plan_charge_date(
                    next_charge_date,
                    child.billing_plan,
                    weekday=child.charge_weekday,
                    month_day=child.charge_month_day,
                )
            else:
                child.charge_month_day = None
                if child.charge_weekday is None:
                    raise ValueError("Pick the weekday this plan should repeat.")
                child.next_charge_date = first_plan_charge_date(
                    next_charge_date,
                    child.billing_plan,
                    weekday=child.charge_weekday,
                    month_day=child.charge_month_day,
                )
        else:
            child.next_charge_date = None
            child.charge_weekday = None
            child.charge_month_day = None
    elif next_charge_date is not None:
        child.next_charge_date = next_charge_date
    child.save(
        update_fields=[
            "billing_plan",
            "billing_amount",
            "weekly_rate",
            "auto_charge",
            "next_charge_date",
            "charge_weekday",
            "charge_month_day",
        ]
    )
    kind = billing_kind_from_type(billing_type) if billing_type else None
    note = description
    if note is None and existing_plan:
        note = existing_plan.description
    synced = sync_plan_from_child(
        child,
        plan=existing_plan if existing_plan and existing_plan.sort_order == 1 else None,
        description=note,
        billing_kind=kind,
        program_key=program_key,
    )
    if synced:
        from .billing_programs import infer_program_key

        key = infer_program_key(synced.description, program_key=program_key or synced.program_key)
        if key and synced.program_key != key:
            synced.program_key = key
            synced.save(update_fields=["program_key"])
    if billing_type:
        family.billing_type = billing_type.strip()
        family.save(update_fields=["billing_type"])
    posted = []
    if (
        not skip_due_post
        and child.auto_charge
        and child.next_charge_date
        and child.next_charge_date <= timezone.localdate()
    ):
        posted = run_due_plan_charges(child=child)
    return child, posted


_UNSET = object()


def _next_4cs_charge_date(
    plan, today, profile, scheduled=None, child=None, month_day=None, weekday=None
):
    from .agency_weeks import cadence_key, next_biweekly_charge_date, next_thursday_after

    key = cadence_key(plan)
    anchor = scheduled or today
    if key == "weekly":
        return next_thursday_after(anchor)
    if key == "biweekly":
        return next_biweekly_charge_date(anchor)
    return next_plan_charge_date(anchor, plan, weekday=weekday, month_day=month_day)


def _advance_4cs_schedule(target, child, today, scheduled, profile):
    target.next_charge_date = _next_4cs_charge_date(
        target.billing_plan,
        today,
        profile,
        scheduled=scheduled,
        child=child,
        month_day=getattr(target, "charge_month_day", None),
        weekday=getattr(target, "charge_weekday", None),
    )


def _4cs_period_for_plan(child, target, scheduled, exclude_week_ids=None):
    """Parent copay period for the service week/month being billed.

    Monthly plans use the month the charge date is scheduled to bill
    (November 30 → December). Older unposted months are returned separately.
    exclude_week_ids lets a read-only catch-up walk skip weeks that an
    earlier previewed period would have marked posted.
    """
    from .agency_weeks import (
        cadence_key,
        most_recent_thursday,
        parent_period_for_biweekly_from_date_child,
        parent_period_for_monthly_from_date_child,
        parent_period_for_weekly_thursday_post_child,
        week_monday_covered_by_thursday,
    )

    key = cadence_key(target.billing_plan)
    if key == "weekly":
        service_date = week_monday_covered_by_thursday(most_recent_thursday(scheduled))
        period = parent_period_for_weekly_thursday_post_child(
            child, target.billing_plan, scheduled, exclude_week_ids=exclude_week_ids
        )
        profile = agency_profile_covering(child, on_date=service_date)
        return period, profile, []
    if key == "biweekly":
        period = parent_period_for_biweekly_from_date_child(
            child, target.billing_plan, scheduled, exclude_week_ids=exclude_week_ids
        )
        service_date = period["start"] if period else scheduled
        return period, agency_profile_covering(child, on_date=service_date), []
    period, older = parent_period_for_monthly_from_date_child(
        child, target.billing_plan, scheduled, exclude_week_ids=exclude_week_ids
    )
    service_date = period["start"] if period else scheduled
    return period, agency_profile_covering(child, on_date=service_date), older


def _post_4cs_copay_period(locked, today, plan=None, period=_UNSET, profile=_UNSET):
    """Post a parent-copay period.

    Returns "posted", "zero_copay", or "skipped". A missing authorization
    week advances the schedule instead of clearing next_charge_date.

    The ledger date is the plan's first/next charge date — the date staff
    chose — not "today". Checking Post today sets that date to today before
    this runs. Weekly 4Cs copay still covers the school week after the most
    recent Thursday relative to that post date (Thursday posts next week).
    """
    from .agency_weeks import cadence_key, mark_parent_period_posted

    if not child_can_receive_recurring_charges(locked):
        return "skipped"
    target = plan or locked
    scheduled = target.next_charge_date or today
    if period is _UNSET:
        period, profile, _older = _4cs_period_for_plan(locked, target, scheduled)
    if not period:
        _advance_4cs_schedule(target, locked, today, scheduled, profile)
        return "skipped"
    charge_date = scheduled
    if target.last_auto_charge_date == charge_date:
        _advance_4cs_schedule(target, locked, today, scheduled, profile)
        return "skipped"
    amount = period["amount"]
    if amount > 0:
        numbers = period.get("week_numbers") or []
        spans = period.get("week_spans") or []
        post_charge(
            locked.family,
            locked.name,
            "4cs_copay",
            amount,
            charge_date,
            ledger_charge_description(
                locked,
                target.billing_plan,
                "4cs_copay",
                period["label"],
                week_numbers=numbers,
                month_date=(
                    period.get("month_date")
                    if cadence_key(target.billing_plan) == "monthly"
                    else None
                ),
                week_spans=spans,
            ),
            is_manual=False,
        )
        scholarship = active_scholarship_for_plan(locked, plan, charge_date)
        _post_plan_scholarship_discount(locked, scholarship, charge_date, amount)
    mark_parent_period_posted(period["weeks"], charge_date)
    target.last_auto_charge_date = charge_date
    _advance_4cs_schedule(target, locked, today, scheduled, profile)
    return "posted" if amount > 0 else "zero_copay"


def _post_regular_plan_charge(child, target, today):
    """Post one regular (non-4Cs) period for a child or extra plan. Returns True if posted."""
    if not child_can_receive_recurring_charges(child):
        return False
    from .agency_weeks import (
        cadence_key,
        monthly_charge_details,
        program_weeks_covering_charge,
        weekly_rate_for_plan,
    )

    charge_date = target.next_charge_date
    if not charge_date:
        return False
    if target.last_auto_charge_date == charge_date:
        target.next_charge_date = next_plan_charge_date(
            charge_date,
            target.billing_plan,
            weekday=target.charge_weekday,
            month_day=target.charge_month_day,
        )
        return False
    plan_row = target if isinstance(target, PortalChildBillingPlan) else None
    scholarship = active_scholarship_for_plan(child, plan_row, charge_date)
    monthly = cadence_key(target.billing_plan) == "monthly"
    period_label = None
    week_numbers = None
    week_spans = None
    if monthly:
        weekly = weekly_rate_for_plan(target)
        if not weekly:
            target.next_charge_date = next_plan_charge_date(
                charge_date,
                target.billing_plan,
                weekday=target.charge_weekday,
                month_day=target.charge_month_day,
            )
            return False
        details = monthly_charge_details(weekly, charge_date)
        amount = details["amount"]
        week_count = details["week_count"]
        week_numbers = details["week_numbers"]
        week_spans = [
            (week.week_start, week.week_end) for week in details.get("weeks") or []
        ]
        month_date = details.get("month_date")
        period_label = None
        if week_count == 0:
            target.last_auto_charge_date = charge_date
            target.next_charge_date = next_plan_charge_date(
                charge_date,
                target.billing_plan,
                weekday=target.charge_weekday,
                month_day=target.charge_month_day,
            )
            return False
        post_charge(
            child.family,
            child.name,
            "tuition",
            amount,
            charge_date,
            ledger_charge_description(
                child,
                target.billing_plan,
                "tuition",
                period_label=period_label,
                week_numbers=week_numbers,
                month_date=month_date,
                week_spans=week_spans,
            ),
            is_manual=False,
        )
        _post_plan_scholarship_discount(child, scholarship, charge_date, amount)
    else:
        amount = target.billing_amount
        if scholarship and scholarship.full_rate and (
            not amount or amount == scholarship.parent_amount
        ):
            amount = scholarship.full_rate
        if not amount:
            target.next_charge_date = next_plan_charge_date(
                charge_date,
                target.billing_plan,
                weekday=target.charge_weekday,
                month_day=target.charge_month_day,
            )
            return False
        weeks = program_weeks_covering_charge(charge_date, target.billing_plan)
        week_numbers = [week.week_number for week in weeks if getattr(week, "week_number", None)]
        week_spans = [(week.week_start, week.week_end) for week in weeks]
        post_charge(
            child.family,
            child.name,
            "tuition",
            amount,
            charge_date,
            ledger_charge_description(
                child,
                target.billing_plan,
                "tuition",
                week_numbers=week_numbers,
                week_spans=week_spans,
            ),
            is_manual=False,
        )
        _post_plan_scholarship_discount(child, scholarship, charge_date, amount)
    target.last_auto_charge_date = charge_date
    target.next_charge_date = next_plan_charge_date(
        charge_date,
        target.billing_plan,
        weekday=target.charge_weekday,
        month_day=target.charge_month_day,
    )
    return True


class _MutableChargeTarget:
    """Date-state copy of a child or extra plan used for dry-run period walking."""

    def __init__(self, target):
        self._source = target
        self.billing_plan = target.billing_plan
        self.next_charge_date = target.next_charge_date
        self.last_auto_charge_date = target.last_auto_charge_date
        self.charge_weekday = getattr(target, "charge_weekday", None)
        self.charge_month_day = getattr(target, "charge_month_day", None)
        self.billing_amount = getattr(target, "billing_amount", None)
        self.weekly_rate = getattr(target, "weekly_rate", None)
        self.description = getattr(target, "description", "") or ""
        self.program_key = getattr(target, "program_key", "") or ""
        self.billing_kind = getattr(target, "billing_kind", "") or ""
        self.sort_order = getattr(target, "sort_order", 1)
        self._preview_posted_week_ids = set()


def _plan_row_of(target):
    if isinstance(target, PortalChildBillingPlan):
        return target
    source = getattr(target, "_source", None)
    if isinstance(source, PortalChildBillingPlan):
        return source
    return None


def _label_source(child, target):
    plan_row = _plan_row_of(target)
    if plan_row is not None:
        return plan_row
    return primary_billing_plan(child) or target


def _uses_4cs_for(child, target):
    plan_row = _plan_row_of(target)
    if plan_row is not None:
        return plan_uses_4cs_copay(child, plan_row)
    return plan_uses_4cs_copay(child, primary_billing_plan(child))


def _review_weeks_payload(period):
    """Stable contract-week ids and parent amounts for unique review totals."""
    payload = []
    for week in period.get("weeks") or []:
        pk = getattr(week, "pk", None)
        if not pk:
            continue
        amount = getattr(week, "parent_amount", None) or Decimal("0")
        payload.append({"id": int(pk), "amount": f"{Decimal(amount):.2f}"})
    return payload


_REVIEW_RELATED_NOTE_RE = re.compile(
    r"(?:^|\s)Related billing plan\(s\) [\d, ]+ reference the same unposted contract weeks\."
)
_REVIEW_FULL_OVERLAP_NOTE = (
    "Amount is $0.00 because these contract weeks are already "
    "included in the Needs review total for another billing plan "
    "on this member."
)
_REVIEW_PARTIAL_OVERLAP_NOTE = (
    "This row includes only the remaining unique contract weeks; "
    "overlapping weeks are already included in the Needs review total "
    "for another billing plan on this member."
)
_REVIEW_ALLOCATION_NOTES = (_REVIEW_FULL_OVERLAP_NOTE, _REVIEW_PARTIAL_OVERLAP_NOTE)


def _older_unposted_review_row(child, target, period):
    reason = (
        "Older unposted 4Cs month needs administrator review and was not "
        "substituted for this scheduled charge. Amount shown is the gross "
        "copay estimate — not a confirmed net family obligation. "
        "Scholarship is not applied until this period is reviewed and posted."
    )
    return _charge_result_row(
        **_identity_kwargs(child, target),
        family=child.family.name,
        child=child.name,
        program=_plan_program_label(_label_source(child, target)),
        plan=target.billing_plan,
        cadence="monthly",
        status="review",
        amount=period.get("amount"),
        copay=period.get("amount"),
        amount_kind="gross_estimate",
        service_period=period.get("label") or "",
        description=period.get("label") or "",
        review_weeks=_review_weeks_payload(period),
        reason=reason,
        review_base_reason=reason,
        posting_date="",
    )


def _strip_review_allocation_notes(reason):
    text = reason or ""
    text = _REVIEW_RELATED_NOTE_RE.sub("", text)
    for note in _REVIEW_ALLOCATION_NOTES:
        text = text.replace(note, "")
    return " ".join(text.split())


def _review_base_reason(row):
    stored = (row.get("review_base_reason") or "").strip()
    if stored:
        return _strip_review_allocation_notes(stored)
    return _strip_review_allocation_notes(row.get("reason") or "")


def _related_review_plan_note(related_ids):
    others = ", ".join(str(item) for item in related_ids)
    return (
        f"Related billing plan(s) {others} reference the same "
        "unposted contract weeks."
    )


def allocate_unique_review_amounts(rows):
    """Count each contract-week once when summing older 4Cs review estimates.

    Overlapping monthly 4Cs plans on the same child keep a detail row per
    plan so staff can see every related billing plan. Amounts use unique
    week ids in the current row set, not names, month labels, or cadence.
    Allocation notes are rebuilt from review_base_reason on every call.
    Rows without review_weeks are left unchanged.
    """
    counted = set()
    week_plans = {}
    for row in rows or []:
        if row.get("status") != "review":
            continue
        plan_id = row.get("plan_id")
        for week in row.get("review_weeks") or []:
            week_id = week.get("id")
            if not week_id:
                continue
            week_plans.setdefault(week_id, set())
            if plan_id:
                week_plans[week_id].add(plan_id)
    for row in rows or []:
        if row.get("status") != "review":
            continue
        weeks = row.get("review_weeks") or []
        if not weeks:
            continue
        unique = Decimal("0.00")
        related = set()
        new_ids = []
        overlap_ids = []
        for week in weeks:
            week_id = week.get("id")
            if not week_id:
                continue
            related.update(week_plans.get(week_id) or [])
            if week_id in counted:
                overlap_ids.append(week_id)
                continue
            counted.add(week_id)
            new_ids.append(week_id)
            try:
                unique += Decimal(str(week.get("amount") or "0"))
            except (InvalidOperation, TypeError, ValueError):
                continue
        unique = unique.quantize(Decimal("0.01"))
        row["amount"] = f"{unique:.2f}"
        row["copay"] = f"{unique:.2f}"
        if row.get("final_amount") not in (None, ""):
            row["final_amount"] = f"{unique:.2f}"
        plan_id = row.get("plan_id")
        related_ids = [item for item in sorted(related) if item != plan_id]
        row["related_plan_ids"] = related_ids
        base = _review_base_reason(row)
        row["review_base_reason"] = base
        notes = []
        if related_ids:
            notes.append(_related_review_plan_note(related_ids))
        if overlap_ids and not new_ids:
            notes.append(_REVIEW_FULL_OVERLAP_NOTE)
        elif overlap_ids and new_ids:
            notes.append(_REVIEW_PARTIAL_OVERLAP_NOTE)
        row["reason"] = " ".join(part for part in (base, *notes) if part)
    return rows


def _4cs_period_row(child, target, period, profile, status, posting_date):
    from .agency_weeks import cadence_key
    from .billing_programs import infer_program_key, program_label

    labeled = _label_source(child, target)
    program = program_label(
        infer_program_key(
            getattr(labeled, "description", ""),
            program_key=getattr(labeled, "program_key", ""),
        )
    ) or _plan_program_label(labeled)
    base = {
        **_identity_kwargs(child, target),
        "family": child.family.name,
        "child": child.name,
        "program": program,
        "plan": target.billing_plan,
        "cadence": cadence_key(target.billing_plan) or target.billing_plan,
        "posting_date": posting_date.isoformat() if posting_date else "",
    }
    if not period:
        reason = (
            "No 4Cs contract covers this service week. Schedule advanced to the next charge date."
            if profile is None
            else "No unposted 4Cs parent period for this scheduled date. Schedule advanced."
        )
        return _charge_result_row(**base, status="skipped", reason=reason)
    amount = period["amount"]
    service = period.get("label") or ""
    discount = None
    if status in {"would_post", "posted", "zero_copay"} and amount:
        discount = _preview_scholarship_discount(child, target, posting_date, amount)
    if status == "zero_copay" or (status in {"would_post", "posted"} and amount == 0):
        return _charge_result_row(
            **base,
            status="zero_copay",
            amount=amount,
            copay=amount,
            discount=discount,
            description=service,
            service_period=service,
            reason="Zero copay period — no family charge.",
        )
    if status == "skipped":
        return _charge_result_row(
            **base,
            status="skipped",
            duplicate=True,
            reason="Already posted for this charge date.",
            service_period=service,
            description=service,
        )
    return _charge_result_row(
        **base,
        status=status,
        amount=amount,
        copay=amount,
        discount=discount,
        description=service,
        service_period=service,
    )


def _advance_regular_preview(state, preview, posting_date):
    if not posting_date:
        return
    reason = preview.get("reason") or ""
    if preview.get("status") == "skipped" and (
        reason.startswith("No next charge") or "Plan amount is zero" in reason
    ):
        return
    if preview.get("status") == "would_post" or "No open program weeks" in reason:
        state.last_auto_charge_date = posting_date
    state.next_charge_date = next_plan_charge_date(
        posting_date,
        state.billing_plan,
        weekday=state.charge_weekday,
        month_day=state.charge_month_day,
    )


def _walk_due_periods(
    child, target, today, max_periods, persist=False, shared_preview_week_ids=None
):
    """Preview or post every period this source/mode is allowed to process.

    shared_preview_week_ids is a mutable set of contract-week ids already
    consumed by an earlier dry-run target on the same child. Posting marks
    parent_posted on those weeks globally, so preview must share the set
    across primary and additional 4Cs plans. The set is never written.
    """
    state = target if persist else _MutableChargeTarget(target)
    if not persist and shared_preview_week_ids is not None:
        state._preview_posted_week_ids = shared_preview_week_ids
    plan_arg = _plan_row_of(target)
    uses_4cs = _uses_4cs_for(child, target)
    items = []
    periods = 0
    older_emitted = False

    if not uses_4cs and not getattr(state, "billing_amount", None):
        items.append(
            _charge_result_row(
                family=child.family.name,
                child=child.name,
                program=_plan_program_label(plan_arg or child),
                plan=state.billing_plan,
                status="skipped",
                reason="Plan amount is zero.",
            )
        )
        return items

    while state.next_charge_date and state.next_charge_date <= today and periods < max_periods:
        posting_date = state.next_charge_date
        if uses_4cs:
            exclude_ids = None if persist else getattr(state, "_preview_posted_week_ids", None)
            period, profile, older = _4cs_period_for_plan(
                child, state, posting_date, exclude_week_ids=exclude_ids
            )
            if not older_emitted:
                for old in older:
                    items.append(_older_unposted_review_row(child, state, old))
                older_emitted = True
            if persist:
                status = _post_4cs_copay_period(
                    child, today, plan=plan_arg, period=period, profile=profile
                )
            else:
                if not period:
                    status = "skipped"
                    _advance_4cs_schedule(state, child, today, posting_date, profile)
                elif state.last_auto_charge_date == posting_date:
                    status = "skipped"
                    _advance_4cs_schedule(state, child, today, posting_date, profile)
                elif period["amount"] == 0:
                    status = "zero_copay"
                    state.last_auto_charge_date = posting_date
                    _advance_4cs_schedule(state, child, today, posting_date, profile)
                    _consume_preview_contract_weeks(state, period)
                else:
                    status = "would_post"
                    state.last_auto_charge_date = posting_date
                    _advance_4cs_schedule(state, child, today, posting_date, profile)
                    _consume_preview_contract_weeks(state, period)
            items.append(
                _4cs_period_row(child, state, period, profile, status, posting_date)
            )
            periods += 1
            continue
        preview = _preview_regular_plan_charge(child, state, today)
        preview["posting_date"] = posting_date.isoformat() if posting_date else ""
        if persist:
            did_post = _post_regular_plan_charge(child, state, today)
            if did_post:
                preview["status"] = "posted"
        else:
            _advance_regular_preview(state, preview, posting_date)
        items.append(preview)
        periods += 1
    for item in items:
        attach_charge_identity(item, child, target)
    return items


def _run_due_extra_plan(plan, today, max_periods=8):
    child = plan.child
    if not child_can_receive_recurring_charges(child) or not plan_program_is_billable(plan):
        return []
    items = _walk_due_periods(child, plan, today, max_periods, persist=True)
    plan.save(update_fields=["last_auto_charge_date", "next_charge_date", "billing_amount", "weekly_rate"])
    return items


def family_can_receive_recurring_charges(family):
    if family is None:
        return False
    if getattr(family, "is_suspended", False):
        return False
    return (family.status or "") == "Active"


def child_can_receive_recurring_charges(child):
    if child is None or not getattr(child, "is_active", False):
        return False
    if getattr(child, "billing_cleared", False):
        return False
    return family_can_receive_recurring_charges(child.family)


def plan_program_is_billable(plan):
    from .billing_programs import infer_program_key
    from .member_admin import _matching_child_applications

    child = plan.child
    if not child_can_receive_recurring_charges(child):
        return False
    key = infer_program_key(plan.description, program_key=plan.program_key)
    if not key:
        return True
    apps = [app for app in _matching_child_applications(child) if app.program == key]
    if not apps:
        return True
    return any(app.is_active for app in apps)


def _plan_identity_pk(child, target=None):
    plan = _plan_row_of(target) if target is not None else None
    if plan is None and isinstance(target, PortalChildBillingPlan):
        plan = target
    if plan is None and child is not None:
        plan = primary_billing_plan(child)
    return getattr(plan, "pk", None)


def _identity_kwargs(child, target=None):
    """Stable database ids for preview/execution rows. Names stay for display."""
    family = getattr(child, "family", None) if child is not None else None
    return {
        "family_id": getattr(family, "pk", None),
        "child_id": getattr(child, "pk", None),
        "plan_id": _plan_identity_pk(child, target),
    }


def attach_charge_identity(item, child, target=None):
    for key, value in _identity_kwargs(child, target).items():
        if value is not None:
            item[key] = value
    return item


def _add_preview_week_ids(consumed, period):
    """Record contract-week ids a dry-run would mark posted, without writing."""
    if consumed is None or not period:
        return
    for week in period.get("weeks") or []:
        pk = getattr(week, "pk", None)
        if pk:
            consumed.add(pk)


def _consume_preview_contract_weeks(state, period):
    """Record weeks a dry-run period would mark posted, without writing."""
    _add_preview_week_ids(getattr(state, "_preview_posted_week_ids", None), period)


def _preview_week_ids_for_child(consumed_by_child, child):
    """Shared in-memory posted-week set for every 4Cs target on this child."""
    if consumed_by_child is None or child is None or not getattr(child, "pk", None):
        return None
    return consumed_by_child.setdefault(child.pk, set())


def _charge_result_row(**kwargs):
    amount = kwargs.get("amount")
    discount = kwargs.get("discount")
    copay = kwargs.get("copay")
    return {
        "family": kwargs.get("family") or "",
        "child": kwargs.get("child") or "",
        "family_id": kwargs.get("family_id"),
        "child_id": kwargs.get("child_id"),
        "plan_id": kwargs.get("plan_id"),
        "program": kwargs.get("program") or "",
        "plan": kwargs.get("plan") or "",
        "cadence": kwargs.get("cadence") or "",
        "service_period": kwargs.get("service_period") or "",
        "description": kwargs.get("description") or "",
        "amount": f"{amount:.2f}" if amount not in (None, "") else "",
        "discount": f"{discount:.2f}" if discount not in (None, "") else "",
        "copay": f"{copay:.2f}" if copay not in (None, "") else "",
        "amount_kind": kwargs.get("amount_kind") or "",
        "duplicate": bool(kwargs.get("duplicate")),
        "status": kwargs.get("status") or "",
        "reason": kwargs.get("reason") or "",
        "review_base_reason": kwargs.get("review_base_reason")
        if kwargs.get("review_base_reason") is not None
        else (kwargs.get("reason") or ""),
        "review_weeks": list(kwargs.get("review_weeks") or []),
        "related_plan_ids": list(kwargs.get("related_plan_ids") or []),
        "posting_date": (
            kwargs.get("posting_date").isoformat()
            if hasattr(kwargs.get("posting_date"), "isoformat")
            else (kwargs.get("posting_date") or "")
        ),
    }


def _plan_program_label(plan_or_child):
    from .billing_programs import infer_program_key, program_label

    description = getattr(plan_or_child, "description", "") or ""
    key = infer_program_key(description, program_key=getattr(plan_or_child, "program_key", ""))
    return program_label(key) if key else (description or "Primary plan")


def _preview_regular_plan_charge(child, target, today):
    from .agency_weeks import (
        cadence_key,
        monthly_charge_details,
        program_weeks_covering_charge,
        weekly_rate_for_plan,
    )
    from .billing_programs import infer_program_key, program_label

    charge_date = target.next_charge_date
    cadence = cadence_key(target.billing_plan)
    labeled = _label_source(child, target)
    program = program_label(
        infer_program_key(getattr(labeled, "description", ""), program_key=getattr(labeled, "program_key", ""))
    ) or _plan_program_label(labeled)
    base = {
        **_identity_kwargs(child, target),
        "family": child.family.name,
        "child": child.name,
        "program": program,
        "plan": target.billing_plan,
        "cadence": cadence or target.billing_plan,
        "posting_date": charge_date.isoformat() if charge_date else "",
    }
    if not charge_date:
        return _charge_result_row(**base, status="skipped", reason="No next charge date.")
    if target.last_auto_charge_date == charge_date:
        return _charge_result_row(
            **base,
            status="skipped",
            duplicate=True,
            reason="Already posted for this charge date.",
            service_period=charge_date.isoformat(),
        )
    scholarship = active_scholarship_for_plan(child, _plan_row_of(target), charge_date)
    monthly = cadence == "monthly"
    if monthly:
        weekly = weekly_rate_for_plan(target)
        if not weekly:
            return _charge_result_row(**base, status="skipped", reason="Monthly plan is missing a weekly rate.")
        details = monthly_charge_details(weekly, charge_date)
        if details["week_count"] == 0:
            return _charge_result_row(
                **base,
                status="skipped",
                reason="No open program weeks in this month.",
                service_period=details.get("charge_name") or "",
                description=details.get("charge_name") or "",
            )
        discount = None
        if scholarship:
            _family_pays, discount = parent_copay_after_scholarship(scholarship, details["amount"])
            if discount <= 0:
                discount = None
        return _charge_result_row(
            **base,
            status="would_post",
            amount=details["amount"],
            discount=discount,
            description=details.get("charge_name") or "",
            service_period=details.get("charge_name") or "",
        )
    amount = target.billing_amount
    if scholarship and scholarship.full_rate and (not amount or amount == scholarship.parent_amount):
        amount = scholarship.full_rate
    if not amount:
        return _charge_result_row(**base, status="skipped", reason="Plan amount is zero.")
    weeks = program_weeks_covering_charge(charge_date, target.billing_plan)
    week_numbers = [week.week_number for week in weeks if getattr(week, "week_number", None)]
    week_spans = [(week.week_start, week.week_end) for week in weeks]
    description = ledger_charge_description(
        child,
        target.billing_plan,
        "tuition",
        week_numbers=week_numbers,
        week_spans=week_spans,
    )
    discount = None
    if scholarship:
        _family_pays, discount = parent_copay_after_scholarship(scholarship, amount)
        if discount <= 0:
            discount = None
    period = ", ".join(f"CC WK {n}" for n in week_numbers) if week_numbers else charge_date.isoformat()
    return _charge_result_row(
        **base,
        status="would_post",
        amount=amount,
        discount=discount,
        description=description,
        service_period=period,
    )


def _preview_4cs_plan_charge(child, target, today, exclude_week_ids=None):
    scheduled = target.next_charge_date or today
    period, profile, _older = _4cs_period_for_plan(
        child, target, scheduled, exclude_week_ids=exclude_week_ids
    )
    if target.last_auto_charge_date == scheduled:
        status = "skipped"
    elif period and period["amount"] == 0:
        status = "zero_copay"
    elif period:
        status = "would_post"
    else:
        status = "skipped"
    if status in {"would_post", "zero_copay"}:
        _add_preview_week_ids(exclude_week_ids, period)
    return _4cs_period_row(child, target, period, profile, status, scheduled)


def preview_plan_charge(child, target, today=None, exclude_week_ids=None):
    """Read-only preview of the next period for one child or extra plan."""
    today = today or timezone.localdate()
    if _uses_4cs_for(child, target):
        return _preview_4cs_plan_charge(
            child, target, today, exclude_week_ids=exclude_week_ids
        )
    return _preview_regular_plan_charge(child, target, today)


def preview_due_plan_charges(
    today=None, child=None, source="command", shared_preview_week_ids=None
):
    """Structured dry-run of primary and extra plans. Does not write.

    Lists every period the selected source/mode would post, matching
    run_due_plan_charges_detailed max_periods.

    shared_preview_week_ids is an optional child-pk → set map so a later
    additional 4Cs plan (or future estimate) does not reuse contract weeks
    an earlier target on the same child would have marked parent_posted.
    """
    today = today or timezone.localdate()
    max_periods, stale_days = _scheduler_limits(source)
    consumed_by_child = (
        shared_preview_week_ids if shared_preview_week_ids is not None else {}
    )
    items = []
    for due_child in due_plan_charge_children(today=today, child=child):
        primary = primary_billing_plan(due_child)
        if primary and not plan_program_is_billable(primary):
            items.append(
                _charge_result_row(
                    **_identity_kwargs(due_child, primary),
                    family=due_child.family.name,
                    child=due_child.name,
                    plan=due_child.billing_plan,
                    status="skipped",
                    reason="Program is inactive or not billable.",
                )
            )
            continue
        if _due_date_is_stale(due_child.next_charge_date, today, stale_days):
            items.append(
                attach_charge_identity(
                    _stale_due_row(
                        family=due_child.family.name,
                        child=due_child.name,
                        plan=due_child.billing_plan,
                        program=_plan_program_label(primary or due_child),
                    ),
                    due_child,
                    primary,
                )
            )
            continue
        try:
            items.extend(
                _walk_due_periods(
                    due_child,
                    due_child,
                    today,
                    max_periods,
                    persist=False,
                    shared_preview_week_ids=_preview_week_ids_for_child(
                        consumed_by_child, due_child
                    ),
                )
            )
        except Exception as exc:
            from .billing_scheduler import public_plan_exception_reason

            items.append(
                _charge_result_row(
                    **_identity_kwargs(due_child, primary),
                    family=due_child.family.name,
                    child=due_child.name,
                    plan=due_child.billing_plan,
                    status="error",
                    reason=public_plan_exception_reason(exc),
                )
            )
    extra = _due_extra_plans(today=today, child=child)
    for extra_plan in extra:
        if not plan_program_is_billable(extra_plan):
            items.append(
                _charge_result_row(
                    **_identity_kwargs(extra_plan.child, extra_plan),
                    family=extra_plan.child.family.name,
                    child=extra_plan.child.name,
                    program=_plan_program_label(extra_plan),
                    plan=extra_plan.billing_plan,
                    status="skipped",
                    reason="Program is inactive or not billable.",
                )
            )
            continue
        if _due_date_is_stale(extra_plan.next_charge_date, today, stale_days):
            items.append(
                attach_charge_identity(
                    _stale_due_row(
                        family=extra_plan.child.family.name,
                        child=extra_plan.child.name,
                        plan=extra_plan.billing_plan,
                        program=_plan_program_label(extra_plan),
                    ),
                    extra_plan.child,
                    extra_plan,
                )
            )
            continue
        try:
            items.extend(
                _walk_due_periods(
                    extra_plan.child,
                    extra_plan,
                    today,
                    max_periods,
                    persist=False,
                    shared_preview_week_ids=_preview_week_ids_for_child(
                        consumed_by_child, extra_plan.child
                    ),
                )
            )
        except Exception as exc:
            from .billing_scheduler import public_plan_exception_reason

            items.append(
                _charge_result_row(
                    **_identity_kwargs(extra_plan.child, extra_plan),
                    family=extra_plan.child.family.name,
                    child=extra_plan.child.name,
                    program=_plan_program_label(extra_plan),
                    plan=extra_plan.billing_plan,
                    status="error",
                    reason=public_plan_exception_reason(exc),
                )
            )
    allocate_unique_review_amounts(items)
    return items


def due_plan_charge_children(today=None, child=None):
    """Active children whose automatic plan charges are due. Does not post."""
    from django.db.models import Exists, OuterRef, Q

    today = today or timezone.localdate()
    has_4cs = Exists(PortalAgencyProfile.objects.filter(child_id=OuterRef("pk")))
    due = PortalChild.objects.select_related("family").filter(
        is_active=True,
        billing_cleared=False,
        auto_charge=True,
        next_charge_date__isnull=False,
        next_charge_date__lte=today,
        family__status="Active",
        family__is_suspended=False,
    ).filter(Q(billing_amount__gt=0) | has_4cs)
    if child is not None:
        due = due.filter(pk=child.pk)
    return list(due)


def _due_extra_plans(today=None, child=None):
    from django.db.models import Exists, OuterRef, Q

    today = today or timezone.localdate()
    has_4cs = Exists(PortalAgencyProfile.objects.filter(child_id=OuterRef("child_id")))
    extra = PortalChildBillingPlan.objects.select_related("child", "child__family").filter(
        auto_charge=True,
        next_charge_date__isnull=False,
        next_charge_date__lte=today,
        child__is_active=True,
        child__billing_cleared=False,
        child__family__status="Active",
        child__family__is_suspended=False,
    ).filter(Q(billing_amount__gt=0) | has_4cs)
    if child is not None:
        extra = extra.filter(child=child)
    primary_ids = []
    for due_child in due_plan_charge_children(today=today, child=child):
        primary = primary_billing_plan(due_child)
        if primary:
            primary_ids.append(primary.pk)
    if primary_ids:
        extra = extra.exclude(pk__in=primary_ids)
    else:
        extra = extra.exclude(sort_order=1)
    return list(extra)


SCHEDULER_STALE_DAYS = 8
SCHEDULER_MAX_PERIODS = 1
ADMIN_MAX_PERIODS = 8


def _scheduler_limits(source):
    if source == "scheduler":
        return SCHEDULER_MAX_PERIODS, SCHEDULER_STALE_DAYS
    return ADMIN_MAX_PERIODS, None


def _due_date_is_stale(next_charge_date, today, stale_days):
    if not next_charge_date or stale_days is None:
        return False
    return next_charge_date < today - timedelta(days=stale_days)


def _stale_due_row(family="", child="", plan="", program=""):
    return _charge_result_row(
        family=family,
        child=child,
        program=program,
        plan=plan,
        status="skipped",
        reason=(
            "Next charge date is more than 8 days overdue. Review this plan on "
            "Member billing, then use Post due charges or the management command."
        ),
    )


def run_due_plan_charges(today=None, child=None, plan=None, source="command"):
    """Post due child plan charges and advance each next charge date.

    Call this from the scheduled management command, plan-save, or the
    Member billing POST. GET/page-load paths must not invoke it.
    """
    return run_due_plan_charges_detailed(
        today=today, child=child, plan=plan, source=source
    )["posted_children"]


def run_due_plan_charges_detailed(today=None, child=None, plan=None, source="command"):
    today = today or timezone.localdate()
    posted = []
    items = []
    only_child = child
    only_plan = plan
    max_periods, stale_days = _scheduler_limits(source)

    def _record_error(target_child, target_plan, exc):
        from .billing_scheduler import public_plan_exception_reason

        items.append(
            _charge_result_row(
                family=getattr(getattr(target_child, "family", None), "name", ""),
                child=getattr(target_child, "name", ""),
                program=_plan_program_label(target_plan or target_child),
                plan=getattr(target_plan or target_child, "billing_plan", ""),
                status="error",
                reason=public_plan_exception_reason(exc),
            )
        )

    if only_plan is not None:
        try:
            with transaction.atomic():
                locked_plan = (
                    PortalChildBillingPlan.objects.select_for_update()
                    .select_related("child", "child__family")
                    .filter(
                        pk=only_plan.pk,
                        auto_charge=True,
                        next_charge_date__lte=today,
                        child__is_active=True,
                        child__billing_cleared=False,
                        child__family__status="Active",
                        child__family__is_suspended=False,
                    )
                    .first()
                )
                if not locked_plan:
                    items.append(
                        _charge_result_row(
                            status="skipped",
                            reason="Plan is not due, inactive, suspended, or already processed.",
                        )
                    )
                elif not plan_program_is_billable(locked_plan):
                    items.append(
                        _charge_result_row(
                            family=locked_plan.child.family.name,
                            child=locked_plan.child.name,
                            program=_plan_program_label(locked_plan),
                            plan=locked_plan.billing_plan,
                            status="skipped",
                            reason="Program is inactive or not billable.",
                        )
                    )
                elif _due_date_is_stale(locked_plan.next_charge_date, today, stale_days):
                    items.append(
                        _stale_due_row(
                            family=locked_plan.child.family.name,
                            child=locked_plan.child.name,
                            plan=locked_plan.billing_plan,
                            program=_plan_program_label(locked_plan),
                        )
                    )
                else:
                    walked = _run_due_extra_plan(
                        locked_plan, today, max_periods=max_periods
                    )
                    items.extend(walked)
                    if any(row.get("status") == "posted" for row in walked):
                        posted.append(locked_plan.child)
        except Exception as exc:
            _record_error(getattr(only_plan, "child", None), only_plan, exc)
            if only_child is not None or only_plan is not None:
                raise
        return {"posted_children": posted, "items": items}

    due = due_plan_charge_children(today=today, child=only_child)
    for due_child in due:
        try:
            with transaction.atomic():
                locked = (
                    PortalChild.objects.select_for_update()
                    .select_related("family")
                    .filter(
                        pk=due_child.pk,
                        is_active=True,
                        billing_cleared=False,
                        auto_charge=True,
                        next_charge_date__lte=today,
                        family__status="Active",
                        family__is_suspended=False,
                    )
                    .first()
                )
                if not locked:
                    continue
                primary = primary_billing_plan(locked)
                if primary and not plan_program_is_billable(primary):
                    items.append(
                        _charge_result_row(
                            family=locked.family.name,
                            child=locked.name,
                            program=_plan_program_label(primary),
                            plan=locked.billing_plan,
                            status="skipped",
                            reason="Program is inactive or not billable.",
                        )
                    )
                    continue
                if _due_date_is_stale(locked.next_charge_date, today, stale_days):
                    items.append(
                        _stale_due_row(
                            family=locked.family.name,
                            child=locked.name,
                            plan=locked.billing_plan,
                            program=_plan_program_label(primary or locked),
                        )
                    )
                    continue
                walked = _walk_due_periods(
                    locked, locked, today, max_periods, persist=True
                )
                items.extend(walked)
                if any(row.get("status") == "posted" for row in walked):
                    posted.append(locked)
                locked.save(update_fields=["last_auto_charge_date", "next_charge_date"])
                if primary:
                    primary.next_charge_date = locked.next_charge_date
                    primary.last_auto_charge_date = locked.last_auto_charge_date
                    primary.billing_amount = locked.billing_amount
                    primary.weekly_rate = locked.weekly_rate
                    primary.auto_charge = locked.auto_charge
                    primary.billing_plan = locked.billing_plan
                    primary.charge_weekday = locked.charge_weekday
                    primary.charge_month_day = locked.charge_month_day
                    primary.save(
                        update_fields=[
                            "next_charge_date",
                            "last_auto_charge_date",
                            "billing_amount",
                            "weekly_rate",
                            "auto_charge",
                            "billing_plan",
                            "charge_weekday",
                            "charge_month_day",
                        ]
                    )
        except Exception as exc:
            _record_error(due_child, primary_billing_plan(due_child), exc)
            if only_child is not None:
                raise
            continue
    for extra_plan in _due_extra_plans(today=today, child=only_child):
        try:
            with transaction.atomic():
                locked_plan = (
                    PortalChildBillingPlan.objects.select_for_update()
                    .select_related("child", "child__family")
                    .filter(
                        pk=extra_plan.pk,
                        auto_charge=True,
                        next_charge_date__lte=today,
                        child__is_active=True,
                        child__billing_cleared=False,
                        child__family__status="Active",
                        child__family__is_suspended=False,
                    )
                    .first()
                )
                if not locked_plan:
                    continue
                if not plan_program_is_billable(locked_plan):
                    items.append(
                        _charge_result_row(
                            family=locked_plan.child.family.name,
                            child=locked_plan.child.name,
                            program=_plan_program_label(locked_plan),
                            plan=locked_plan.billing_plan,
                            status="skipped",
                            reason="Program is inactive or not billable.",
                        )
                    )
                    continue
                if _due_date_is_stale(locked_plan.next_charge_date, today, stale_days):
                    items.append(
                        _stale_due_row(
                            family=locked_plan.child.family.name,
                            child=locked_plan.child.name,
                            plan=locked_plan.billing_plan,
                            program=_plan_program_label(locked_plan),
                        )
                    )
                    continue
                walked = _run_due_extra_plan(
                    locked_plan, today, max_periods=max_periods
                )
                items.extend(walked)
                if any(row.get("status") == "posted" for row in walked):
                    posted.append(locked_plan.child)
        except Exception as exc:
            _record_error(extra_plan.child, extra_plan, exc)
            if only_child is not None:
                raise
            continue
    return {"posted_children": posted, "items": items}


def _scheduled_row(child, plan_label, repeat, amount, next_charge_date, description=""):
    label = plan_label
    note = (description or "").strip()
    if note:
        label = f"{note} · {plan_label}" if plan_label else note
    return {
        "family_slug": child.family.slug,
        "family_name": child.family.name,
        "unit": child.family.unit.name if child.family.unit_id else "",
        "child_name": child.name,
        "plan": label,
        "repeat": repeat,
        "amount": f"{amount:.2f}" if amount is not None else "—",
        "next_charge_date": next_charge_date.isoformat() if next_charge_date else "",
    }


def get_scheduled_plan_charges(limit=None):
    children = (
        PortalChild.objects.select_related("family", "family__unit")
        .filter(
            is_active=True,
            billing_cleared=False,
            auto_charge=True,
            next_charge_date__isnull=False,
            family__status="Active",
            family__is_suspended=False,
        )
        .order_by("next_charge_date", "family__name", "name")
    )
    if limit:
        children = children[:limit]
    rows = []
    for child in children:
        primary = primary_billing_plan(child)
        rows.append(
            _scheduled_row(
                child,
                child.billing_plan,
                plan_repeat_label(child),
                effective_plan_amount(child, primary),
                child.next_charge_date,
                primary.description if primary else "",
            )
        )
    extras = (
        PortalChildBillingPlan.objects.select_related("child", "child__family", "child__family__unit")
        .filter(
            auto_charge=True,
            next_charge_date__isnull=False,
            child__is_active=True,
            child__billing_cleared=False,
            child__family__status="Active",
            child__family__is_suspended=False,
            sort_order__gt=1,
        )
        .order_by("next_charge_date", "child__family__name", "child__name")
    )
    if limit:
        extras = extras[:limit]
    for plan in extras:
        rows.append(
            _scheduled_row(
                plan.child,
                plan.billing_plan,
                plan_repeat_label(plan),
                effective_plan_amount(plan.child, plan),
                plan.next_charge_date,
                plan.description,
            )
        )
    rows.sort(key=lambda row: (row["next_charge_date"] or "", row["family_name"], row["child_name"], row["plan"]))
    if limit:
        return rows[:limit]
    return rows


@transaction.atomic
def delete_child_billing_plan(family, child_name, plan_id):
    child = family.children.filter(name=child_name, is_active=True).first()
    if not child:
        raise ValueError("Child not found on this family account.")
    plan = child.billing_plans.filter(pk=plan_id).first()
    if not plan:
        raise ValueError("Plan not found on this child.")
    was_primary = plan.sort_order == 1 or plan == primary_billing_plan(child)
    plan.delete()
    if was_primary:
        nxt = child.billing_plans.order_by("sort_order", "pk").first()
        if nxt:
            nxt.sort_order = 1
            nxt.save(update_fields=["sort_order"])
            sync_child_from_plan(child, nxt)
        else:
            child.auto_charge = False
            child.next_charge_date = None
            child.charge_weekday = None
            child.charge_month_day = None
            child.save(
                update_fields=["auto_charge", "next_charge_date", "charge_weekday", "charge_month_day"]
            )
    return child


def get_refundable_payments(family):
    from .models import PortalPayment

    payments = PortalPayment.objects.filter(family=family, status=PortalPayment.STATUS_PAID).order_by("-paid_at")
    rows = []
    for payment in payments:
        remaining = (payment.amount or Decimal("0")) - (payment.refunded_amount or Decimal("0"))
        if remaining <= 0:
            continue
        rows.append(
            {
                "id": payment.pk,
                "receipt_no": payment.receipt_no,
                "date": timezone.localtime(payment.paid_at).strftime("%b %d, %Y") if payment.paid_at else "",
                "amount": f"{payment.amount:.2f}",
                "charged": f"{(payment.total_charged or payment.amount):.2f}",
                "refunded": f"{(payment.refunded_amount or Decimal('0')):.2f}",
                "remaining": f"{remaining:.2f}",
                "method": payment.method_label or "Card",
                "can_refund_card": bool(payment.stripe_session_id or payment.stripe_payment_intent_id),
            }
        )
    return rows


@transaction.atomic
def refund_family_payment(family, payment_id, amount, reason=""):
    from .models import PortalPayment
    from .stripe_services import refund_stripe_payment

    payment = PortalPayment.objects.select_related("family").filter(pk=payment_id, family=family).first()
    if not payment:
        raise ValueError("Payment not found on this family account.")
    amount = _parse_amount(amount)
    remaining = (payment.amount or Decimal("0")) - (payment.refunded_amount or Decimal("0"))
    if amount > remaining:
        raise ValueError(f"Refund cannot exceed the remaining ${remaining:.2f}.")
    if payment.stripe_session_id or payment.stripe_payment_intent_id:
        refund_stripe_payment(payment, amount)
    payment.refunded_amount = (payment.refunded_amount or Decimal("0")) + amount
    payment.save(update_fields=["refunded_amount"])
    note = reason.strip() or f"Refund of {payment.receipt_no or 'card payment'}"
    PortalLedgerEntry.objects.create(
        family=family,
        child_name="",
        date=timezone.localdate(),
        entry_type="refund",
        description=note,
        amount=amount,
        is_manual=False,
    )
    from .family_list import sync_family_balance_from_ledger

    sync_family_balance_from_ledger(family)
    return payment


@transaction.atomic
def post_check_refund(family, amount, check_number, entry_date=None, reason="", child_name=""):
    """Post a QuickBooks check refund. Does not go through Stripe."""
    amount = _parse_amount(amount)
    number = (check_number or "").strip()
    if not number:
        raise ValueError("Enter the QuickBooks check number.")
    if entry_date is None:
        entry_date = default_entry_date()
    note = (reason or "").strip() or "Check refund"
    PortalLedgerEntry.objects.create(
        family=family,
        child_name=(child_name or "").strip(),
        date=entry_date,
        entry_type="refund",
        description=note,
        amount=amount,
        is_manual=True,
        reference_number=number,
    )
    from .family_list import sync_family_balance_from_ledger

    sync_family_balance_from_ledger(family)
