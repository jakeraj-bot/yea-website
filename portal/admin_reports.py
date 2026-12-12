"""Organization-wide admin reports: billing, plans, 4Cs, and scholarships."""

from decimal import Decimal

from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_date

from enrollment.models import EnrollmentApplication

from .member_admin import is_placeholder_unit
from .models import (
    PortalAgencyProfile,
    PortalChild,
    PortalFamily,
    PortalLedgerEntry,
    PortalPayment,
    PortalScholarshipAssignment,
    PortalUnit,
)


def _money(value):
    if value is None:
        return "0.00"
    return f"{Decimal(value).quantize(Decimal('0.01')):.2f}"


def _payment_calendar_date(payment):
    """Local calendar date the payment belongs on (receipts and reports)."""
    when = payment.paid_at or payment.created_at
    if not when:
        return None
    return timezone.localtime(when).date()


def _child_school(child):
    if child.school:
        return child.school
    first = (child.name or "").split()[0].casefold()
    family = getattr(child, "family", None)
    if not family:
        return ""
    apps = list(family.enrollment_applications.all())
    for app in apps:
        if (app.student_first_name or "").casefold() == first:
            return (app.student_school or "") or ""
    return ""


def _active_children():
    from .enrollment_counts import visible_member_children_qs

    return (
        visible_member_children_qs(active_only=True)
        .prefetch_related("scholarships__fund", "family__enrollment_applications", "billing_plans")
        .order_by("family__name", "name")
    )


def _visible_units():
    return [unit for unit in PortalUnit.objects.filter(is_active=True).order_by("name") if not is_placeholder_unit(unit)]


def unit_options():
    return [(unit.slug, unit.name) for unit in _visible_units()]


def _filter_unit(queryset, unit_slug, family_field="family__unit"):
    if not unit_slug:
        return queryset
    return queryset.filter(**{f"{family_field}__slug": unit_slug})


def _name_match(row_name, family_name, query):
    if not query:
        return True
    needle = query.lower()
    return needle in (row_name or "").lower() or needle in (family_name or "").lower()


def billing_plan_rows(filters=None):
    filters = filters or {}
    query = (filters.get("q") or "").strip()
    school = (filters.get("school") or "").strip()
    billing = (filters.get("billing") or "").strip()
    plan = (filters.get("plan") or "").strip()
    unit = (filters.get("unit") or "").strip()
    rows = []
    schools = set()
    billings = set()
    plans = set()
    for child in _active_children():
        from .unit_visibility import child_effective_unit, unit_label_for_child

        child_unit = child_effective_unit(child)
        if is_placeholder_unit(child_unit or child.family.unit):
            continue
        child_school = _child_school(child)
        billing_type = (child.family.billing_type or "Private pay").strip() or "Private pay"
        plan_name = (child.billing_plan or "").strip() or "—"
        unit_name, unit_slug = unit_label_for_child(child)
        if child_school:
            schools.add(child_school)
        billings.add(billing_type)
        child_plans = list(child.billing_plans.all())
        if not child_plans:
            child_plans = [None]
        for stored in child_plans:
            row_plan = (stored.billing_plan if stored else plan_name) or "—"
            row_amount = stored.billing_amount if stored else child.billing_amount
            row_auto = stored.auto_charge if stored else child.auto_charge
            row_next = stored.next_charge_date if stored else child.next_charge_date
            row_desc = (stored.description if stored else "") or ""
            if row_plan != "—":
                plans.add(row_plan)
            if unit and unit_slug != unit:
                continue
            if query and not _name_match(child.name, child.family.name, query):
                continue
            if school and child_school.lower() != school.lower():
                continue
            if billing and billing_type.lower() != billing.lower():
                continue
            if plan and plan.lower() not in row_plan.lower() and plan.lower() not in row_desc.lower():
                continue
            assignment = _active_assignment(child)
            display_plan = f"{row_desc} · {row_plan}" if row_desc else row_plan
            rows.append(
                {
                    "child": child.name,
                    "family": child.family.name,
                    "family_slug": child.family.slug,
                    "family_id": child.family_id,
                    "unit": unit_name or child.family.unit.name,
                    "school": child_school or "—",
                    "billing": billing_type,
                    "plan": display_plan,
                    "description": row_desc or "—",
                    "amount": _money(row_amount) if row_amount is not None else "—",
                    "auto_charge": "On" if row_auto else "Off",
                    "next_charge": row_next.isoformat() if row_next else "—",
                    "scholarship": assignment.fund.name if assignment else "—",
                    "status": "Suspended" if child.family.is_suspended else child.family.status,
                }
            )
    return {
        "rows": rows,
        "schools": sorted(schools),
        "billing_types": sorted(billings),
        "payment_plans": sorted(plans),
    }


def missing_billing_plan_rows(filters=None):
    filters = filters or {}
    query = (filters.get("q") or "").strip()
    unit = (filters.get("unit") or "").strip()
    rows = []
    for child in _active_children():
        from .unit_visibility import child_effective_unit, unit_label_for_child

        child_unit = child_effective_unit(child)
        if is_placeholder_unit(child_unit or child.family.unit):
            continue
        unit_name, unit_slug = unit_label_for_child(child)
        if unit and unit_slug != unit:
            continue
        if query and not _name_match(child.name, child.family.name, query):
            continue
        stored_plans = list(child.billing_plans.all())
        if stored_plans:
            if any((row.billing_plan or "").strip() and row.billing_amount and row.billing_amount > 0 for row in stored_plans):
                continue
            plan = (stored_plans[0].billing_plan or "").strip()
            missing_plan = not any((row.billing_plan or "").strip() for row in stored_plans)
            missing_amount = True
        else:
            plan = (child.billing_plan or "").strip()
            missing_plan = not plan
            missing_amount = child.billing_amount is None or child.billing_amount <= 0
        if not missing_plan and not missing_amount:
            continue
        reasons = []
        if missing_plan:
            reasons.append("No plan")
        if missing_amount:
            reasons.append("No amount")
        rows.append(
            {
                "child": child.name,
                "family": child.family.name,
                "family_slug": child.family.slug,
                "family_id": child.family_id,
                "unit": unit_name or child.family.unit.name,
                "school": _child_school(child) or "—",
                "billing": (child.family.billing_type or "Private pay").strip() or "Private pay",
                "plan": plan or "—",
                "amount": _money(child.billing_amount) if child.billing_amount is not None else "—",
                "reason": " · ".join(reasons),
                "status": "Suspended" if child.family.is_suspended else child.family.status,
            }
        )
    return rows


def ledger_report_rows(filters=None):
    filters = filters or {}
    query = (filters.get("q") or "").strip()
    unit = (filters.get("unit") or "").strip()
    entry_type = (filters.get("entry_type") or "").strip()
    start = parse_date(filters.get("start") or "")
    end = parse_date(filters.get("end") or "")
    entries = PortalLedgerEntry.objects.select_related("family", "family__unit").order_by("-date", "-created_at")
    if entry_type:
        entries = entries.filter(entry_type=entry_type)
    if start:
        entries = entries.filter(date__gte=start)
    if end:
        entries = entries.filter(date__lte=end)
    if query:
        entries = entries.filter(
            Q(family__name__icontains=query)
            | Q(child_name__icontains=query)
            | Q(description__icontains=query)
            | Q(reference_number__icontains=query)
        )
    rows = []
    charges = Decimal("0")
    credits = Decimal("0")
    parents_paid = Decimal("0")
    processing_fees = Decimal("0")
    unit_obj = PortalUnit.objects.filter(slug=unit, is_active=True).first() if unit else None
    from .processing_fees import display_ledger_paid_totals
    from .unit_visibility import ledger_entry_visible_to_unit

    payments_by_family = {}
    for entry in entries:
        if is_placeholder_unit(entry.family.unit):
            continue
        if unit_obj and not ledger_entry_visible_to_unit(entry, entry.family, unit_obj):
            continue
        amount = entry.amount or Decimal("0")
        family_payments = payments_by_family.get(entry.family_id)
        if family_payments is None:
            family_payments = list(entry.family.payments.all())
            payments_by_family[entry.family_id] = family_payments
        paid, fee, applied = display_ledger_paid_totals(entry, family_payments)
        if entry.entry_type == "charge":
            charges += amount
        elif entry.entry_type in ("payment", "credit", "discount", "refund"):
            credits += applied
        if entry.entry_type == "payment":
            parents_paid += paid
            processing_fees += fee
        if entry.entry_type == "payment" and fee:
            display_amount = _money(-paid) if amount < 0 else _money(paid)
        else:
            display_amount = _money(amount)
        row = {
            "date": entry.date.isoformat(),
            "family": entry.family.name,
            "family_slug": entry.family.slug,
            "family_id": entry.family_id,
            "unit": entry.family.unit.name,
            "child": entry.child_name or "—",
            "type": entry.entry_type,
            "description": entry.description,
            "amount": display_amount,
            "fee": _money(fee) if entry.entry_type == "payment" and fee else "",
            "reference_display": "",
        }
        if entry.entry_type == "payment":
            from .payment_refs import attach_ledger_reference

            attach_ledger_reference(row, entry.description, entry.reference_number)
        elif entry.entry_type == "refund":
            from .payment_refs import attach_ledger_reference

            attach_ledger_reference(row, entry.description, entry.reference_number, "Check")
        rows.append(row)
    return {
        "rows": rows,
        "total_charges": _money(charges),
        "total_credits": _money(credits),
        "total_paid": _money(parents_paid),
        "total_fees": _money(processing_fees),
        "net": _money(charges - credits),
    }


def payment_report_rows(filters=None):
    filters = filters or {}
    query = (filters.get("q") or "").strip()
    unit = (filters.get("unit") or "").strip()
    start = parse_date(filters.get("start") or "")
    end = parse_date(filters.get("end") or "")
    rows = []
    seen_keys = set()
    from django.db.models import Prefetch

    from .processing_fees import payment_charged_totals

    payments = PortalPayment.objects.select_related("family", "family__unit").prefetch_related(
        Prefetch("family__children", queryset=PortalChild.objects.filter(is_active=True))
    ).order_by("-paid_at", "-created_at")
    if unit:
        payments = payments.filter(family__unit__slug=unit)
    if query:
        payments = payments.filter(
            Q(family__name__icontains=query)
            | Q(family__primary_contact__icontains=query)
            | Q(dropin_child__icontains=query)
            | Q(method_label__icontains=query)
            | Q(reference_number__icontains=query)
        )
    if start:
        payments = payments.filter(Q(paid_at__date__gte=start) | Q(paid_at__isnull=True, created_at__date__gte=start))
    if end:
        payments = payments.filter(Q(paid_at__date__lte=end) | Q(paid_at__isnull=True, created_at__date__lte=end))
    payments = list(payments)
    for payment in payments:
        if is_placeholder_unit(payment.family.unit):
            continue
        paid_on = _payment_calendar_date(payment)
        children = [child.name for child in payment.family.children.all() if child.is_active]
        child = payment.dropin_child or (" · ".join(children) if children else "—")
        if _is_waiting_for_card(payment):
            # Started Stripe checkout only — the card was never charged.
            continue
        _tuition, fee, charged = payment_charged_totals(payment)
        key = (payment.family_id, paid_on.isoformat() if paid_on else "", _money(payment.amount))
        seen_keys.add(key)
        from .payment_refs import clean_in_person_method_label, display_payment_reference

        raw_method = payment.method_label or (
            "Card" if payment.stripe_session_id or payment.stripe_payment_intent_id else "Recorded"
        )
        method = clean_in_person_method_label(raw_method) or raw_method
        ref = display_payment_reference(raw_method, payment.reference_number, raw_method)
        if payment.status == PortalPayment.STATUS_FAILED:
            status = "Failed"
        else:
            status = "Paid"
        rows.append(
            {
                "date": paid_on.isoformat() if paid_on else "—",
                "child": child,
                "family": payment.family.name,
                "family_slug": payment.family.slug,
                "family_id": payment.family_id,
                "unit": payment.family.unit.name,
                "paid_by": payment.family.primary_contact or payment.family.name,
                "amount": _money(charged),
                "fee": _money(fee) if fee else "",
                "method": method,
                "reference_display": ref["reference_display"],
                "status": status,
            }
        )

    ledger = PortalLedgerEntry.objects.filter(entry_type="payment").select_related("family", "family__unit").order_by("-date", "-created_at")
    if unit:
        ledger = ledger.filter(family__unit__slug=unit)
    if start:
        ledger = ledger.filter(date__gte=start)
    if end:
        ledger = ledger.filter(date__lte=end)
    if query:
        ledger = ledger.filter(
            Q(family__name__icontains=query)
            | Q(child_name__icontains=query)
            | Q(description__icontains=query)
            | Q(reference_number__icontains=query)
            | Q(family__primary_contact__icontains=query)
        )
    for entry in ledger:
        if is_placeholder_unit(entry.family.unit):
            continue
        from .processing_fees import ledger_paid_totals

        paid, fee, applied = ledger_paid_totals(entry)
        key = (entry.family_id, entry.date.isoformat(), _money(applied))
        if key in seen_keys:
            continue
        from .payment_refs import display_payment_reference

        ref = display_payment_reference(entry.description, entry.reference_number)
        if ref["reference_number"]:
            method = "Money order" if ref["reference_label"].startswith("Money order") else "Check"
            if ref["reference_label"].startswith("Check/MO"):
                method = "Check / money order"
        else:
            method = entry.description or "In-person / ledger"
        rows.append(
            {
                "date": entry.date.isoformat(),
                "child": entry.child_name or "—",
                "family": entry.family.name,
                "family_slug": entry.family.slug,
                "family_id": entry.family_id,
                "unit": entry.family.unit.name,
                "paid_by": entry.family.primary_contact or entry.family.name,
                "amount": _money(paid),
                "fee": _money(fee) if fee else "",
                "method": method,
                "reference_display": ref["reference_display"],
                "status": "Paid",
            }
        )
    rows.sort(key=lambda row: row["date"], reverse=True)
    total = sum((Decimal(row["amount"]) for row in rows), Decimal("0"))
    return {"rows": rows, "total_payments": _money(total)}


SETTLEMENT_STATUS_CHOICES = [
    ("waiting_for_card", "Unfinished card checkout (not paid)"),
    ("received_by_stripe", "Stripe received — waiting to become available"),
    ("waiting_for_bank", "Available in Stripe — waiting for bank payout"),
    ("in_transit", "On the way to the bank"),
    ("in_bank", "Paid out to bank"),
    ("unknown", "Bank status unavailable"),
]

# Payments already assigned to a Stripe payout (arrived or still in transit).
PAYOUT_GROUP_STATUSES = {"in_bank", "in_transit"}


def _is_stripe_card_payment(payment):
    """True when this portal payment was made through Stripe, not cash/check/money order."""
    return bool(
        (payment.stripe_session_id or "").strip()
        or (payment.stripe_payment_intent_id or "").strip()
        or (payment.stripe_charge_id or "").strip()
    )


def _stripe_identity_keys(payment):
    """Stripe ids that uniquely identify one card charge — not family+amount+date."""
    keys = set()
    for raw in (payment.stripe_session_id, payment.stripe_payment_intent_id, payment.stripe_charge_id):
        value = (raw or "").strip()
        if value:
            keys.add(value)
    return keys


def _payment_already_paid_out(payment):
    return bool((payment.stripe_payout_id or "").strip()) or payment.stripe_bank_status in PAYOUT_GROUP_STATUSES


def _is_waiting_for_card(payment):
    """Checkout started but the card has not been charged / marked paid yet."""
    if _payment_already_paid_out(payment):
        return False
    return payment.status == PortalPayment.STATUS_PENDING


def _effective_bank_status(payment):
    """Display status from stored settlement fields, without writing them."""
    if payment.stripe_bank_status:
        return payment.stripe_bank_status
    if _is_waiting_for_card(payment):
        return "waiting_for_card"
    return ""


def _show_unfinished_checkouts(filters):
    """Unfinished card checkouts stay off payment reports unless staff asks."""
    filters = filters or {}
    if (filters.get("unfinished") or "").strip().lower() in {"1", "yes", "on", "true"}:
        return True
    return (filters.get("status") or "").strip() == "waiting_for_card"


def _settlement_payment_row(payment):
    from .processing_fees import payment_charged_totals
    from .stripe_services import bank_status_label

    paid_on = _payment_calendar_date(payment) or timezone.localdate()
    children = [child.name for child in payment.family.children.all() if child.is_active]
    child = payment.dropin_child or (" · ".join(children) if children else "—")
    _tuition, fee, charged = payment_charged_totals(payment)
    if _payment_already_paid_out(payment):
        card_status = "Paid"
    elif payment.status == PortalPayment.STATUS_PENDING:
        card_status = "Waiting for card"
    elif payment.status == PortalPayment.STATUS_FAILED:
        card_status = "Failed"
    else:
        card_status = "Paid"
    payout_id = (payment.stripe_payout_id or "").strip()
    bank_code = _effective_bank_status(payment)
    return {
        "date": paid_on.isoformat(),
        "child": child,
        "family": payment.family.name,
        "family_slug": payment.family.slug,
        "family_id": payment.family_id,
        "unit": payment.family.unit.name,
        "paid_by": payment.family.primary_contact or payment.family.name,
        "amount": _money(charged),
        "fee": _money(fee) if fee else "",
        "method": payment.method_label or ("Card" if payment.stripe_session_id else "Recorded"),
        "status": card_status,
        "bank_status": bank_status_label(bank_code),
        "bank_date": payment.stripe_bank_date.isoformat() if payment.stripe_bank_date else "—",
        "payout_id": payout_id,
        "payout_descriptor": (payment.stripe_payout_descriptor or "").strip(),
        "payout_amount": _money(payment.stripe_payout_amount) if payment.stripe_payout_amount is not None else "",
        "payout_status": bank_code,
        "payout_sort_date": payment.stripe_bank_date.isoformat() if payment.stripe_bank_date else "",
        "stripe_session_id": (payment.stripe_session_id or "").strip(),
        "stripe_payment_intent_id": (payment.stripe_payment_intent_id or "").strip(),
        "stripe_charge_id": (payment.stripe_charge_id or "").strip(),
        "waiting_for_card": _is_waiting_for_card(payment),
    }


def _payment_in_payout_section(row):
    """True when this payment belongs under a Stripe payout heading."""
    if row.get("payout_id"):
        return True
    return row.get("payout_status") in PAYOUT_GROUP_STATUSES


def _payout_group_key(row):
    if row.get("payout_id"):
        return ("id", row["payout_id"])
    date = row.get("payout_sort_date") or row.get("bank_date") or row.get("date") or "unknown"
    return ("date", date)


def _payout_group_header(key, rows):
    first = rows[0]
    payout_id = first.get("payout_id") or ""
    date = first.get("payout_sort_date") or first.get("bank_date") or "—"
    if date == "—":
        date = ""
    descriptor = next((row.get("payout_descriptor") for row in rows if row.get("payout_descriptor")), "")
    payout_amount = next((row.get("payout_amount") for row in rows if row.get("payout_amount")), "")
    member_total = _money(sum((Decimal(row["amount"]) for row in rows), Decimal("0")))
    status = first.get("bank_status") or "Paid out to bank"
    kind, ident = key
    if kind == "id":
        title_bits = ["Stripe payout"]
        if date:
            title_bits.append(date)
        title = " · ".join(title_bits)
    else:
        title = f"Bank payout · {ident}" if ident and ident != "unknown" else "Bank payout"
    return {
        "key": f"{kind}:{ident}",
        "title": title,
        "payout_id": payout_id,
        "date": date or "—",
        "amount": payout_amount or member_total,
        "member_total": member_total,
        "descriptor": descriptor,
        "status": status,
        "rows": rows,
    }


def stripe_settlement_rows(filters=None):
    filters = filters or {}
    query = (filters.get("q") or "").strip()
    unit = (filters.get("unit") or "").strip()
    start = parse_date(filters.get("start") or "")
    end = parse_date(filters.get("end") or "")
    status_filter = (filters.get("status") or "").strip()
    from django.db.models import Prefetch

    payments = [
        payment
        for payment in PortalPayment.objects.select_related("family", "family__unit")
        .prefetch_related(Prefetch("family__children", queryset=PortalChild.objects.filter(is_active=True)))
        .order_by("-paid_at", "-created_at")
        if not is_placeholder_unit(payment.family.unit)
    ]
    stripe_payments = [payment for payment in payments if _is_stripe_card_payment(payment)]
    claimed_ids = set()
    for payment in stripe_payments:
        if payment.status == PortalPayment.STATUS_PAID or _payment_already_paid_out(payment):
            claimed_ids |= _stripe_identity_keys(payment)

    pending_rows = []
    waiting_for_card_rows = []
    grouped = {}
    seen_waiting_ids = set()
    for payment in stripe_payments:
        if unit and payment.family.unit.slug != unit:
            continue
        paid_on = _payment_calendar_date(payment) or timezone.localdate()
        if start and paid_on < start:
            continue
        if end and paid_on > end:
            continue
        row = _settlement_payment_row(payment)
        if query:
            haystack = " ".join(
                [
                    row["family"],
                    row["paid_by"],
                    row["child"],
                    row["bank_status"],
                    row["method"],
                    row["unit"],
                    row["payout_id"],
                    row["payout_descriptor"],
                ]
            ).lower()
            if query.lower() not in haystack:
                continue
        if status_filter and _effective_bank_status(payment) != status_filter:
            continue
        identity = _stripe_identity_keys(payment)
        if _is_waiting_for_card(payment):
            if identity and identity & claimed_ids:
                continue
            if identity and identity & seen_waiting_ids:
                continue
            seen_waiting_ids |= identity
            waiting_for_card_rows.append(row)
            continue
        if _payment_in_payout_section(row):
            grouped.setdefault(_payout_group_key(row), []).append(row)
        else:
            pending_rows.append(row)

    payout_groups = []
    for key, group_rows in grouped.items():
        group_rows.sort(key=lambda item: item["date"], reverse=True)
        payout_groups.append(_payout_group_header(key, group_rows))
    payout_groups.sort(key=lambda group: (group["date"] or "", group["payout_id"] or ""), reverse=True)

    waiting_to_receive = sum((Decimal(row["amount"]) for row in pending_rows), Decimal("0"))
    waiting_for_card = sum((Decimal(row["amount"]) for row in waiting_for_card_rows), Decimal("0"))
    show_unfinished = _show_unfinished_checkouts(filters)

    rows = []
    for row in pending_rows:
        row["section"] = "Not paid out yet"
        rows.append(row)
    if show_unfinished:
        for row in waiting_for_card_rows:
            row["section"] = "Unfinished checkout"
            rows.append(row)
    for group in payout_groups:
        for row in group["rows"]:
            row["section"] = group["title"]
            if group["payout_id"]:
                row["section"] = f"{group['title']} ({group['payout_id']})"
            rows.append(row)
    return {
        "rows": rows,
        "pending_rows": pending_rows,
        "waiting_for_card_rows": waiting_for_card_rows,
        "remaining_rows": [],
        "payout_groups": payout_groups,
        "statuses": SETTLEMENT_STATUS_CHOICES,
        "waiting_to_receive_total": _money(waiting_to_receive),
        "waiting_for_card_total": _money(waiting_for_card),
        "show_unfinished_checkouts": show_unfinished,
    }


def _family_row_status(family):
    if family.is_suspended:
        return "Suspended"
    return (family.status or "Active").strip() or "Active"


def _ledger_paid_for_child(entries, child_name):
    from .family_list import _child_name_key

    paid = Decimal("0")
    needle = _child_name_key(child_name)
    for entry in entries:
        if entry.entry_type != "payment":
            continue
        name = _child_name_key(entry.child_name)
        if name != needle:
            continue
        amount = entry.amount or Decimal("0")
        paid += abs(amount)
    return paid


def _account_balance_description(unpaid, balance):
    """Open ledger charge wording from the billing profile, or credit if overpaid."""
    from .owed_weeks import remaining_charge_descriptions

    if balance < 0:
        return f"Credit ${abs(balance):.2f}"
    if balance == 0:
        return ""
    return remaining_charge_descriptions(unpaid)


def _account_balance_notes(child):
    plan = (child.billing_plan or "").strip()
    billing = (child.family.billing_type or "").strip()
    bits = [bit for bit in (plan, billing if billing and billing.lower() != "private pay" else "") if bit]
    return " · ".join(bits)


def _account_balance_paid_map(child_ids):
    from .models import PortalAccountBalancePaidMark

    if not child_ids:
        return {}
    return {
        mark.child_id: mark.is_paid
        for mark in PortalAccountBalancePaidMark.objects.filter(child_id__in=child_ids)
    }


def set_account_balance_paid(child, is_paid, updated_by=""):
    """Staff roster check-off. Does not add or delete ledger payments."""
    from .models import PortalAccountBalancePaidMark

    mark, _created = PortalAccountBalancePaidMark.objects.get_or_create(
        child=child,
        defaults={"family": child.family, "is_paid": bool(is_paid), "updated_by": updated_by or ""},
    )
    mark.family = child.family
    mark.is_paid = bool(is_paid)
    mark.updated_by = updated_by or mark.updated_by
    mark.save()
    return mark


def balance_report_rows(filters=None):
    """Account Balance report: one row per approved child, matching the printed PDF."""
    filters = filters or {}
    query = (filters.get("q") or "").strip()
    unit = (filters.get("unit") or "").strip()
    owes = (filters.get("owes") or "").strip().lower()
    if "status" in filters:
        status = (filters.get("status") or "").strip()
    else:
        status = "Active"
    from .enrollment_counts import visible_member_children_qs
    from .family_list import _child_name_key, child_balance_from_map, child_balance_maps
    from .owed_weeks import unpaid_charges_by_child
    from .unit_visibility import child_unit_slug_q, child_unit_slugs_q, unit_label_for_child

    children = visible_member_children_qs(active_only=False).order_by("name")
    allowed_slugs = filters.get("allowed_unit_slugs")
    if allowed_slugs is not None:
        allowed_slugs = [slug for slug in allowed_slugs if slug]
        if unit and unit not in allowed_slugs:
            unit = ""
        if unit:
            children = children.filter(child_unit_slug_q(unit))
        elif allowed_slugs:
            children = children.filter(child_unit_slugs_q(allowed_slugs))
        else:
            children = children.none()
    elif unit:
        children = children.filter(child_unit_slug_q(unit))
    if query:
        children = children.filter(
            Q(name__icontains=query) | Q(family__name__icontains=query) | Q(family__primary_contact__icontains=query)
        )
    child_list = [child for child in children if not is_placeholder_unit(child.family.unit)]
    paid_marks = _account_balance_paid_map([child.pk for child in child_list])
    maps = child_balance_maps([child.family_id for child in child_list])
    family_ids = list({child.family_id for child in child_list})
    entries_by_family = {}
    unpaid_by_family = {}
    if family_ids:
        for entry in PortalLedgerEntry.objects.filter(family_id__in=family_ids).order_by("date", "created_at", "pk"):
            entries_by_family.setdefault(entry.family_id, []).append(entry)
        unpaid_by_family = {
            family_id: unpaid_charges_by_child(entries)
            for family_id, entries in entries_by_family.items()
        }
    rows = []
    statuses = set()
    outstanding = Decimal("0")
    selected_unit_name = ""
    for child in child_list:
        row_status = _family_row_status(child.family)
        if not child.is_active:
            statuses.add("Inactive")
        statuses.add(row_status)
        wanted = status.lower() if status else ""
        if wanted == "inactive":
            if child.is_active:
                continue
        elif wanted == "waitlist":
            if row_status.lower() != "waitlist":
                continue
        elif wanted == "active":
            if not child.is_active or row_status.lower() != "active":
                continue
        elif wanted:
            if row_status.lower() != wanted:
                continue
        balance = child_balance_from_map(maps.get(child.family_id, {}), child.name)
        if owes == "yes" and balance <= 0:
            continue
        if owes == "no" and balance > 0:
            continue
        if owes == "credit" and balance >= 0:
            continue
        entries = entries_by_family.get(child.family_id, [])
        unpaid = unpaid_by_family.get(child.family_id, {}).get(_child_name_key(child.name), [])
        paid_total = _ledger_paid_for_child(entries, child.name)
        unit_name, _slug = unit_label_for_child(child)
        if unit and not selected_unit_name:
            selected_unit_name = unit_name or child.family.unit.name
        if balance > 0:
            outstanding += balance
        rows.append(
            {
                "row_num": 0,
                "child": child.name,
                "family": child.family.name,
                "family_slug": child.family.slug,
                "family_id": child.family_id,
                "unit": unit_name or child.family.unit.name,
                "billing": (child.family.billing_type or "Private pay").strip() or "Private pay",
                "balance": _money(balance),
                "amount_owe": _money(balance),
                "description": _account_balance_description(unpaid, balance),
                "paid_amount": _money(paid_total) if paid_total > 0 else "",
                "paid_checked": bool(paid_marks.get(child.pk)),
                "paid": "Yes" if paid_marks.get(child.pk) else "",
                "child_id": child.pk,
                "notes": _account_balance_notes(child),
            }
        )
    rows.sort(key=lambda row: row["child"].casefold())
    for index, row in enumerate(rows, start=1):
        row["row_num"] = str(index)
    if status:
        statuses.add(status)
    statuses.add("Active")
    statuses.add("Inactive")
    return {
        "rows": rows,
        "outstanding": _money(outstanding),
        "statuses": sorted(statuses),
        "selected_unit_name": selected_unit_name or ("All units" if not unit else ""),
        "selected_status": status or "All",
        "report_date": timezone.localdate(),
    }

def inactive_children_report_rows(filters=None, *, unit=None):
    """Children marked inactive, with remaining tuition. Waitlist-only kids stay off."""
    from .family_list import child_balance_from_map, child_balance_maps, child_is_unapproved_only
    from .unit_visibility import child_unit_q, child_unit_slug_q, unit_label_for_child

    filters = filters or {}
    query = (filters.get("q") or "").strip()
    unit_slug = (filters.get("unit") or "").strip()
    owes = (filters.get("owes") or "").strip().lower()
    children = (
        PortalChild.objects.filter(is_active=False)
        .exclude(family__slug="practice")
        .select_related("family", "family__unit", "unit")
        .prefetch_related("family__enrollment_applications")
        .order_by("name")
    )
    if unit is not None:
        children = children.filter(child_unit_q(unit))
    elif unit_slug:
        children = children.filter(child_unit_slug_q(unit_slug))
    if query:
        children = children.filter(
            Q(name__icontains=query) | Q(family__name__icontains=query) | Q(family__primary_contact__icontains=query)
        )
    child_list = []
    for child in children:
        if is_placeholder_unit(child.family.unit):
            continue
        apps = list(child.family.enrollment_applications.all())
        if child_is_unapproved_only(child, apps):
            continue
        child_list.append(child)
    maps = child_balance_maps([child.family_id for child in child_list])
    rows = []
    outstanding = Decimal("0")
    for child in child_list:
        balance = child_balance_from_map(maps.get(child.family_id, {}), child.name)
        if owes == "yes" and balance <= 0:
            continue
        if owes == "no" and balance > 0:
            continue
        unit_name, _slug = unit_label_for_child(child)
        outstanding += balance if balance > 0 else Decimal("0")
        rows.append(
            {
                "child": child.name,
                "family": child.family.name,
                "family_slug": child.family.slug,
                "family_id": child.family_id,
                "unit": unit_name or child.family.unit.name,
                "status": "Inactive",
                "balance": _money(balance),
            }
        )
    rows.sort(key=lambda row: (-Decimal(row["balance"]), row["child"].casefold()))
    return {
        "rows": rows,
        "outstanding": _money(outstanding),
        "count": len(rows),
    }


def four_cs_member_rows(filters=None):
    from .member_report import four_cs_roster_rows

    return four_cs_roster_rows(filters)


def scholarship_report_rows(filters=None):
    filters = filters or {}
    query = (filters.get("q") or "").strip()
    fund = (filters.get("fund") or "").strip()
    status = (filters.get("status") or "").strip()
    assignments = PortalScholarshipAssignment.objects.select_related(
        "child", "child__family", "child__family__unit", "child__unit", "fund"
    ).order_by("fund__name", "child__family__name", "child__name")
    if fund:
        assignments = assignments.filter(fund_id=fund)
    if status:
        assignments = assignments.filter(status__iexact=status)
    if query:
        assignments = assignments.filter(
            Q(child__name__icontains=query) | Q(child__family__name__icontains=query) | Q(fund__name__icontains=query)
        )
    rows = []
    for row in assignments:
        from .unit_visibility import child_effective_unit, unit_label_for_child

        child_unit = child_effective_unit(row.child)
        if is_placeholder_unit(child_unit or row.child.family.unit):
            continue
        discount = (row.full_rate or Decimal("0")) - (row.parent_amount or Decimal("0"))
        unit_name, _slug = unit_label_for_child(row.child)
        rows.append(
            {
                "child": row.child.name,
                "family": row.child.family.name,
                "family_slug": row.child.family.slug,
                "family_id": row.child.family_id,
                "unit": unit_name or row.child.family.unit.name,
                "fund": row.fund.name,
                "full_rate": _money(row.full_rate),
                "discount": _money(discount),
                "family_pays": _money(row.parent_amount),
                "start": row.start_date.isoformat() if row.start_date else "—",
                "end": row.end_date.isoformat() if row.end_date else "—",
                "status": row.status,
            }
        )
    return rows


def scheduled_charge_rows(filters=None):
    filters = filters or {}
    query = (filters.get("q") or "").strip()
    unit = (filters.get("unit") or "").strip()
    from .billing_services import plan_repeat_label

    from .enrollment_counts import visible_member_children_qs

    children = (
        visible_member_children_qs(active_only=True)
        .filter(auto_charge=True)
        .order_by("next_charge_date", "family__name", "name")
    )
    if unit:
        from .unit_visibility import child_unit_slug_q

        children = children.filter(child_unit_slug_q(unit))
    rows = []
    for child in children:
        if is_placeholder_unit(child.family.unit):
            continue
        if query and not _name_match(child.name, child.family.name, query):
            continue
        from .unit_visibility import unit_label_for_child

        unit_name, _slug = unit_label_for_child(child)
        rows.append(
            {
                "child": child.name,
                "family": child.family.name,
                "family_slug": child.family.slug,
                "family_id": child.family_id,
                "unit": unit_name or child.family.unit.name,
                "plan": child.billing_plan or "—",
                "amount": _money(child.billing_amount) if child.billing_amount is not None else "—",
                "repeat": plan_repeat_label(child),
                "next_charge": child.next_charge_date.isoformat() if child.next_charge_date else "—",
            }
        )
    return rows


def application_pipeline_rows(filters=None):
    filters = filters or {}
    query = (filters.get("q") or "").strip()
    status = (filters.get("status") or "").strip()
    apps = EnrollmentApplication.objects.select_related("portal_family", "portal_family__unit").order_by("-submitted_at")
    if status:
        apps = apps.filter(status=status)
    if query:
        apps = apps.filter(
            Q(student_first_name__icontains=query)
            | Q(student_last_name__icontains=query)
            | Q(family_name__icontains=query)
            | Q(primary_email__icontains=query)
        )
    rows = []
    for app in apps:
        unit_name = ""
        if app.portal_family_id and app.portal_family.unit_id:
            unit_name = app.portal_family.unit.name
        rows.append(
            {
                "child": f"{app.student_first_name} {app.student_last_name}".strip(),
                "family": app.family_name or (app.portal_family.name if app.portal_family_id else "—"),
                "family_slug": app.portal_family.slug if app.portal_family_id else "",
                "family_id": app.portal_family_id or "",
                "unit": unit_name or app.program_location or "—",
                "program": app.get_program_display() if hasattr(app, "get_program_display") else (app.program or "—"),
                "payment": app.get_payment_method_display() if hasattr(app, "get_payment_method_display") else "—",
                "status": app.get_status_display() if hasattr(app, "get_status_display") else app.status,
                "submitted": app.submitted_at.date().isoformat() if app.submitted_at else "—",
            }
        )
    return rows


def _active_assignment(child, on_date=None):
    from django.utils import timezone

    on_date = on_date or timezone.localdate()
    for row in child.scholarships.all():
        if (row.status or "").lower() != "active":
            continue
        if row.start_date and row.start_date > on_date:
            continue
        if row.end_date and row.end_date < on_date:
            continue
        return row
    return None


LEDGER_TYPES = [
    ("charge", "Charge"),
    ("payment", "Payment"),
    ("credit", "Credit"),
    ("discount", "Discount"),
    ("refund", "Refund"),
]


ADMIN_DATA_REPORTS = {
    "ledger": {
        "title": "Billing ledger",
        "lead": "Every charge, payment, credit, and discount posted across all units.",
        "columns": [
            ("date", "Date"),
            ("family", "Family"),
            ("unit", "Unit"),
            ("child", "Child"),
            ("type", "Type"),
            ("description", "Description"),
            ("reference_display", "Check # / Money order #"),
            ("amount", "Amount"),
            ("fee", "Processing fee"),
        ],
        "filename": "billing-ledger.csv",
        "filters": ("q", "unit", "entry_type", "start", "end"),
    },
    "balances": {
        "title": "Account Balance",
        "lead": "Printed Account Balance roster: child's name, amount owe, unpaid ledger descriptions from that member's billing profile, a Paid checkbox, and notes. Amount Owe is the live billing running balance (charges − payments − credits; Stripe fees do not inflate). Description lists the open weekly/monthly/4Cs copay (and membership) lines still on that ledger. Check Paid when staff collected that line — it does not delete ledger payments. Choose Unit (School 18 / School 26 / All), Members (Active / Inactive / All), and Balance (With balance / Without balance / Credit / All). Active including $0 is the default roster; With balance is outstanding only. Unapproved applications are left off.",
        "columns": [
            ("row_num", "#"),
            ("child", "Child's Name"),
            ("amount_owe", "Amount Owe"),
            ("description", "Description"),
            ("paid", "Paid"),
            ("notes", "Notes"),
        ],
        "filename": "account-balance.csv",
        "filters": ("q", "unit", "status", "owes"),
        "print_header": True,
    },
    "inactive-children": {
        "title": "Inactive children",
        "lead": "Children marked inactive — accounts stay on file. Remaining balance is that child's live tuition (charges minus payments; Stripe fees do not count as still owed).",
        "columns": [
            ("child", "Child"),
            ("family", "Family"),
            ("unit", "Unit"),
            ("status", "Status"),
            ("balance", "Remaining balance"),
        ],
        "filename": "inactive-children.csv",
        "filters": ("q", "unit", "owes"),
        "child_link": "profile",
    },
    "payments": {
        "title": "Who paid what",
        "lead": "Payments that were received — who paid, which child, how much, and on what day. A card checkout that was started but never finished is not a payment.",
        "columns": [
            ("date", "Date"),
            ("child", "Child"),
            ("family", "Family"),
            ("paid_by", "Paid by"),
            ("unit", "Unit"),
            ("amount", "Amount"),
            ("fee", "Processing fee"),
            ("method", "Method"),
            ("reference_display", "Check # / Money order #"),
            ("status", "Status"),
        ],
        "filename": "payments-who-paid.csv",
        "filters": ("q", "unit", "start", "end"),
    },
    "stripe-settlement": {
        "title": "Stripe & bank payouts",
        "lead": "Only Stripe card payments that actually charged the card. Succeeded charges not paid out to the bank yet are at the top, then each Stripe payout. Unfinished card checkouts are not payments.",
        "columns": [
            ("family", "Family"),
            ("child", "Child"),
            ("paid_by", "Paid by"),
            ("amount", "Amount"),
            ("fee", "Processing fee"),
            ("method", "Method"),
            ("date", "Date paid"),
            ("unit", "Unit"),
            ("status", "Card / payment"),
            ("bank_status", "Bank / Stripe"),
            ("bank_date", "Expected in bank"),
        ],
        "filename": "stripe-bank-payouts.csv",
        "filters": ("q", "unit", "status", "start", "end", "unfinished"),
        "layout": "payout_sections",
    },
    "plans": {
        "title": "Billing plans",
        "lead": "Every child's plan. Filter by name, school, payment type, or plan.",
        "columns": [
            ("child", "Child"),
            ("family", "Family"),
            ("unit", "Unit"),
            ("school", "School"),
            ("billing", "Payment type"),
            ("plan", "Plan"),
            ("description", "Description"),
            ("amount", "Amount"),
            ("auto_charge", "Auto charge"),
            ("next_charge", "Next charge"),
            ("scholarship", "Scholarship"),
            ("status", "Status"),
        ],
        "filename": "billing-plans.csv",
        "filters": ("q", "school", "billing", "plan", "unit"),
    },
    "missing-plans": {
        "title": "Missing billing plans",
        "lead": "Active children with no billing plan or no weekly amount.",
        "columns": [
            ("child", "Child"),
            ("family", "Family"),
            ("unit", "Unit"),
            ("school", "School"),
            ("billing", "Payment type"),
            ("plan", "Plan"),
            ("amount", "Amount"),
            ("reason", "Missing"),
            ("status", "Status"),
        ],
        "filename": "missing-billing-plans.csv",
        "filters": ("q", "unit"),
    },
    "four-cs": {
        "title": "4Cs members & agencies",
        "lead": "Every 4Cs child with agency, daily amount, copay, and authorization. Waiting means no agency is on file yet.",
        "columns": [
            ("child", "Child"),
            ("family", "Family"),
            ("unit", "Unit"),
            ("school", "School"),
            ("agency", "Agency"),
            ("agency_created", "Agency created"),
            ("auth_number", "Authorization"),
            ("auth_start", "Auth start"),
            ("auth_end", "Auth end"),
            ("daily_agency", "4Cs daily"),
            ("daily_copay", "4Cs copay"),
            ("weekly_copay", "Weekly copay"),
            ("weekly_agency_rate", "Agency rate"),
            ("agency_balance", "Agency balance"),
        ],
        "filename": "4cs-members.csv",
        "filters": ("q", "unit", "agency", "agency_status"),
    },
    "member-information": {
        "title": "Member information",
        "lead": "Enrollment roster with school, grade, program, billing, payment plan, and 4Cs details. Filter any column.",
        "columns": [
            ("child", "Child"),
            ("family", "Family"),
            ("status", "Status"),
            ("unit", "Unit"),
            ("school", "School"),
            ("grade", "Grade"),
            ("program", "Program type"),
            ("billing", "Billing type"),
            ("plan", "Payment plan"),
            ("four_cs", "4Cs member"),
            ("four_cs_daily", "4Cs daily"),
            ("four_cs_copay", "4Cs copay"),
            ("four_cs_agency", "4Cs agency"),
            ("four_cs_agency_created", "Agency created"),
            ("contact", "Contact"),
        ],
        "filename": "member-information.csv",
        "filters": ("q", "school", "grade", "unit", "program", "billing", "plan", "four_cs", "agency_status", "status"),
    },
    "scholarships": {
        "title": "Scholarship assignments",
        "lead": "Scholarship types assigned to children, with full rate and family portion.",
        "columns": [
            ("child", "Child"),
            ("family", "Family"),
            ("unit", "Unit"),
            ("fund", "Scholarship"),
            ("full_rate", "Full rate"),
            ("discount", "Discount"),
            ("family_pays", "Family pays"),
            ("start", "Start"),
            ("end", "End"),
            ("status", "Status"),
        ],
        "filename": "scholarship-assignments.csv",
        "filters": ("q", "fund", "status"),
    },
    "scheduled": {
        "title": "Scheduled plan charges",
        "lead": "Children with automatic billing and the next charge date.",
        "columns": [
            ("child", "Child"),
            ("family", "Family"),
            ("unit", "Unit"),
            ("plan", "Plan"),
            ("amount", "Amount"),
            ("repeat", "Repeat"),
            ("next_charge", "Next charge"),
        ],
        "filename": "scheduled-charges.csv",
        "filters": ("q", "unit"),
    },
    "applications": {
        "title": "Application pipeline",
        "lead": "Enrollment applications by status, program, and payment type.",
        "columns": [
            ("child", "Child"),
            ("family", "Family"),
            ("unit", "Unit / location"),
            ("program", "Program"),
            ("payment", "Payment type"),
            ("status", "Status"),
            ("submitted", "Submitted"),
        ],
        "filename": "application-pipeline.csv",
        "filters": ("q", "status"),
    },
}


def build_admin_report(slug, filters=None):
    filters = filters or {}
    spec = ADMIN_DATA_REPORTS.get(slug)
    if not spec:
        return None
    extra = {}
    if slug == "ledger":
        data = ledger_report_rows(filters)
        rows = data["rows"]
        extra["summary"] = (
            f"{len(rows)} entries · charges ${data['total_charges']} · "
            f"parents paid ${data['total_paid']} · processing fees ${data['total_fees']} · "
            f"credits ${data['total_credits']} · net ${data['net']}"
        )
        extra["entry_types"] = LEDGER_TYPES
    elif slug == "balances":
        data = balance_report_rows(filters)
        rows = data["rows"]
        extra["summary"] = f"Total: ${data['outstanding']} · {len(rows)} children · {data.get('selected_status') or 'All'}"
        extra["statuses"] = data["statuses"]
        extra["outstanding"] = data["outstanding"]
        extra["selected_unit_name"] = data.get("selected_unit_name") or ""
        extra["selected_status"] = data.get("selected_status") or "All"
        extra["report_date"] = data.get("report_date")
        extra["print_title"] = "Account Balance"
        extra["print_header"] = True
        extra["status_choices"] = [
            ("Active", "Active"),
            ("Inactive", "Inactive"),
        ]
        extra["owes_choices"] = [
            ("yes", "With balance"),
            ("no", "Without balance"),
            ("credit", "Credit"),
        ]
        from .family_list import unit_balance_summary

        allowed_slugs = filters.get("allowed_unit_slugs")
        extra["unit_balances"] = unit_balance_summary(
            unit_slugs=allowed_slugs if allowed_slugs is not None else None
        )
    elif slug == "inactive-children":
        data = inactive_children_report_rows(filters)
        rows = data["rows"]
        extra["summary"] = f"{data['count']} inactive children · ${data['outstanding']} remaining"
        extra["outstanding"] = data["outstanding"]
        extra["child_link"] = "profile"
    elif slug == "payments":
        data = payment_report_rows(filters)
        rows = data["rows"]
        extra["summary"] = f"{len(rows)} payments · ${data['total_payments']} collected"
    elif slug == "stripe-settlement":
        data = stripe_settlement_rows(filters)
        rows = data["rows"]
        pending_count = len(data["pending_rows"])
        waiting_card_count = len(data.get("waiting_for_card_rows") or [])
        payout_count = len(data["payout_groups"])
        extra["waiting_to_receive_total"] = data.get("waiting_to_receive_total") or "0.00"
        extra["waiting_for_card_total"] = data.get("waiting_for_card_total") or "0.00"
        extra["show_unfinished_checkouts"] = bool(data.get("show_unfinished_checkouts"))
        paid_count = pending_count + sum(len(group.get("rows") or []) for group in data.get("payout_groups") or [])
        extra["summary"] = (
            f"Waiting to receive ${extra['waiting_to_receive_total']} · "
            f"{pending_count} not paid out yet · "
            f"{payout_count} bank payout{'' if payout_count == 1 else 's'} · "
            f"{paid_count} Stripe payments"
        )
        if extra["show_unfinished_checkouts"]:
            extra["summary"] += f" · {waiting_card_count} unfinished checkouts (not paid)"
        extra["statuses"] = [value for value, _label in data["statuses"]]
        extra["status_choices"] = data["statuses"]
        extra["pending_rows"] = data["pending_rows"]
        extra["waiting_for_card_rows"] = data.get("waiting_for_card_rows") or []
        extra["remaining_rows"] = data.get("remaining_rows") or []
        extra["payout_groups"] = data["payout_groups"]
        extra["layout"] = "payout_sections"
    elif slug == "plans":
        data = billing_plan_rows(filters)
        rows = data["rows"]
        extra["summary"] = f"{len(rows)} children"
        extra["schools"] = data["schools"]
        extra["billing_types"] = data["billing_types"]
        extra["payment_plans"] = data["payment_plans"]
    elif slug == "missing-plans":
        rows = missing_billing_plan_rows(filters)
        extra["summary"] = f"{len(rows)} children need a plan or amount"
    elif slug == "four-cs":
        data = four_cs_member_rows(filters)
        rows = data["rows"]
        extra["summary"] = f"{len(rows)} 4Cs members"
        extra["agencies"] = data["agencies"]
        extra["agency_status_choices"] = [("yes", "Agency on file"), ("waiting", "Waiting for agency"), ("no", "Not 4Cs")]
    elif slug == "member-information":
        from .member_report import member_information_report_data

        data = member_information_report_data(filters)
        rows = data["rows"]
        extra["summary"] = f"{len(rows)} children"
        extra["schools"] = data["schools"]
        extra["grades"] = data["grades"]
        extra["programs"] = data["programs"]
        extra["billing_types"] = data["billing_types"]
        extra["payment_plans"] = data["payment_plans"]
        extra["statuses"] = data["statuses"]
        extra["four_cs_choices"] = [("yes", "Yes"), ("no", "No")]
        extra["agency_status_choices"] = [("yes", "Agency on file"), ("waiting", "Waiting for agency"), ("no", "Not 4Cs")]
    elif slug == "scholarships":
        rows = scholarship_report_rows(filters)
        extra["summary"] = f"{len(rows)} assignments"
        extra["funds"] = list(
            PortalScholarshipAssignment.objects.select_related("fund")
            .values_list("fund_id", "fund__name")
            .distinct()
            .order_by("fund__name")
        )
        extra["statuses"] = sorted({row["status"] for row in rows})
    elif slug == "scheduled":
        rows = scheduled_charge_rows(filters)
        extra["summary"] = f"{len(rows)} scheduled plans"
    elif slug == "applications":
        rows = application_pipeline_rows(filters)
        extra["summary"] = f"{len(rows)} applications"
        extra["statuses"] = list(
            EnrollmentApplication.objects.values_list("status", flat=True).distinct().order_by("status")
        )
    else:
        return None
    extra["units"] = unit_options()
    if filters.get("allowed_unit_slugs") is not None:
        allowed = {slug for slug in (filters.get("allowed_unit_slugs") or []) if slug}
        extra["units"] = [(slug, name) for slug, name in extra["units"] if slug in allowed]
    extra.setdefault("layout", spec.get("layout") or "table")
    extra.setdefault("child_link", spec.get("child_link") or "")
    extra.setdefault("pending_rows", [])
    extra.setdefault("waiting_for_card_rows", [])
    extra.setdefault("remaining_rows", [])
    extra.setdefault("payout_groups", [])
    extra.setdefault("waiting_to_receive_total", "0.00")
    extra.setdefault("waiting_for_card_total", "0.00")
    extra.setdefault("show_unfinished_checkouts", False)
    for row in rows:
        row["display"] = [{"key": key, "value": row.get(key, "")} for key, _label in spec["columns"]]
    for group in extra.get("payout_groups") or []:
        for row in group.get("rows") or []:
            if "display" not in row:
                row["display"] = [{"key": key, "value": row.get(key, "")} for key, _label in spec["columns"]]
    for row in extra.get("waiting_for_card_rows") or []:
        if "display" not in row:
            row["display"] = [{"key": key, "value": row.get(key, "")} for key, _label in spec["columns"]]
    return {
        "slug": slug,
        "title": spec["title"],
        "lead": spec["lead"],
        "columns": spec["columns"],
        "filename": spec["filename"],
        "filters": spec["filters"],
        "rows": rows,
        **extra,
    }
