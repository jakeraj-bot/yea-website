"""Administrator read-only recurring billing preview and exception review.

Uses preview_scheduled_billing() and the existing plan-charge calculators.
Never writes ledger rows, plans, billing-run records, scheduler locks, or
4Cs posting flags.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from .agency_weeks import cadence_key, typical_parent_period_amount
from .billing_programs import PROGRAM_KEY_CHOICES, infer_program_key, program_label
from .billing_scheduler import preview_scheduled_billing
from .billing_services import (
    _plan_program_label,
    _plan_row_of,
    active_scholarship_for_plan,
    agency_profile_covering,
    plan_uses_4cs_copay,
    preview_plan_charge,
    primary_billing_plan,
)
from .member_admin import is_placeholder_unit
from .models import PortalAgencyProfile, PortalChild, PortalChildBillingPlan, PortalFamily
from .unit_visibility import unit_label_for_child

PAGE_SIZE = 25
MODE_COMMAND = "command"
MODE_SCHEDULER = "scheduler"
VALID_MODES = (MODE_COMMAND, MODE_SCHEDULER)

CADENCE_LABELS = {
    "weekly": "Weekly",
    "biweekly": "Biweekly",
    "monthly": "Monthly",
}

BILLING_TYPE_LABELS = {
    "4cs": "4Cs copay",
    "scholarship": "Scholarship",
    "private": "Private pay",
}

STATUS_LABELS = {
    "would_post": "Would post",
    "zero_copay": "Zero copay",
    "skipped": "Skipped",
    "review": "Needs review",
    "error": "Error",
    "posted": "Posted",
}

DUE_LABELS = {
    "due": "Currently due",
    "future": "Future scheduled",
}

EXCEPTION_LABELS = {
    "no_plan": "No appropriate billing plan",
    "auto_off": "Automatic billing is not configured",
    "missing_next_date": "Missing next charge date",
    "overdue": "Overdue billing plan",
    "missing_4cs_auth": "Missing 4Cs authorization",
    "expired_4cs_auth": "Expired 4Cs authorization",
    "zero_copay": "Legitimate zero-dollar copay",
    "auth_plan_mismatch": "4Cs authorization does not match billing plan",
    "excluded_suspended": "Suspended — excluded from billing",
    "excluded_withdrawn": "Withdrawn or inactive — excluded from billing",
}

EXCEPTION_SEVERITY = {
    "no_plan": "error",
    "auto_off": "warning",
    "missing_next_date": "warning",
    "overdue": "warning",
    "missing_4cs_auth": "error",
    "expired_4cs_auth": "warning",
    "zero_copay": "info",
    "auth_plan_mismatch": "error",
    "excluded_suspended": "info",
    "excluded_withdrawn": "info",
}


def parse_preview_mode(raw):
    value = (raw or "").strip().lower()
    if value in {"scheduler", "unattended", "auto"}:
        return MODE_SCHEDULER
    return MODE_COMMAND


def paginate_rows(rows, page, page_size=PAGE_SIZE):
    items = list(rows or [])
    total = len(items)
    try:
        page_number = int(page or 1)
    except (TypeError, ValueError):
        page_number = 1
    if page_number < 1:
        page_number = 1
    pages = max(1, (total + page_size - 1) // page_size) if page_size else 1
    if page_number > pages:
        page_number = pages
    start = (page_number - 1) * page_size
    end = start + page_size
    page_rows = items[start:end]
    return {
        "rows": page_rows,
        "page": page_number,
        "pages": pages,
        "total": total,
        "page_size": page_size,
        "has_previous": page_number > 1,
        "has_next": page_number < pages,
        "previous_page": page_number - 1 if page_number > 1 else None,
        "next_page": page_number + 1 if page_number < pages else None,
        "start_index": start + 1 if total else 0,
        "end_index": min(end, total),
        "truncated": False,
    }


def querystring(params, **overrides):
    merged = {key: value for key, value in (params or {}).items() if value not in (None, "")}
    for key, value in overrides.items():
        if value in (None, ""):
            merged.pop(key, None)
        else:
            merged[key] = value
    return urlencode(merged)


def _money(value):
    if value in (None, ""):
        return Decimal("0.00")
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.00")


def _money_text(value):
    if value in (None, ""):
        return ""
    return f"{_money(value):.2f}"


def _net_amount(item):
    amount = _money(item.get("amount"))
    discount = _money(item.get("discount"))
    return (amount - discount).quantize(Decimal("0.01"))


def _cadence_label(value):
    key = cadence_key(value) if value else ""
    return CADENCE_LABELS.get(key, value or "—")


def _billing_type_label(child, plan=None):
    if plan is not None:
        kind = (plan.billing_kind or "").lower()
        if kind in BILLING_TYPE_LABELS:
            return BILLING_TYPE_LABELS[kind]
        if plan_uses_4cs_copay(child, plan):
            return BILLING_TYPE_LABELS["4cs"]
    family_type = (getattr(getattr(child, "family", None), "billing_type", "") or "").strip()
    return family_type or "Private pay"


def _child_index():
    children = (
        PortalChild.objects.select_related("family", "family__unit", "unit")
        .prefetch_related("billing_plans", "agency_profiles")
        .all()
    )
    return {(child.family.name, child.name): child for child in children}


def _matching_plan(child, item):
    plans = list(child.billing_plans.all())
    if not plans:
        return primary_billing_plan(child)
    program = (item.get("program") or "").strip().lower()
    cadence = cadence_key(item.get("cadence") or item.get("plan") or "")
    ranked = []
    for plan in plans:
        label = (_plan_program_label(plan) or "").strip().lower()
        score = 0
        if program and (program == label or program in label or label in program):
            score += 3
        if cadence and cadence_key(plan.billing_plan) == cadence:
            score += 1
        ranked.append((score, plan.sort_order, plan.pk, plan))
    ranked.sort(key=lambda row: (-row[0], row[1], row[2]))
    if ranked and ranked[0][0] > 0:
        return ranked[0][3]
    return primary_billing_plan(child) or plans[0]


def _enrich_item(item, *, child=None, plan=None, due_kind="due", today=None):
    row = dict(item)
    if child is not None and plan is None:
        plan = _matching_plan(child, item)
    unit_name, unit_slug = ("", "")
    school = ""
    family_slug = ""
    billing_type = row.get("billing_type") or ""
    plan_role = "primary"
    original = row.get("original_amount") or ""
    next_date = row.get("posting_date") or row.get("next_charge_date") or ""
    program_key = ""
    if child is not None:
        unit_name, unit_slug = unit_label_for_child(child)
        school = (child.school or "").strip() or unit_name
        family_slug = child.family.slug
        billing_type = _billing_type_label(child, plan)
        primary = primary_billing_plan(child)
        if plan is not None and primary is not None and plan.pk != primary.pk:
            plan_role = "additional"
        if plan is not None:
            original = _money_text(plan.billing_amount)
            if not next_date and plan.next_charge_date:
                next_date = plan.next_charge_date.isoformat()
            program_key = infer_program_key(plan.description, program_key=plan.program_key)
        elif child.next_charge_date and not next_date:
            next_date = child.next_charge_date.isoformat()
        if plan_uses_4cs_copay(child, plan):
            covering = agency_profile_covering(child, on_date=today)
            if covering is not None:
                copay = covering.weekly_copay
                if copay is None:
                    copay = typical_parent_period_amount(covering, (plan.billing_plan if plan else child.billing_plan) or "Weekly")
                if original in (None, "") and copay is not None:
                    original = _money_text(copay)
    if not row.get("copay") and plan is not None and child is not None and plan_uses_4cs_copay(child, plan):
        row["copay"] = row.get("amount") or original
    net = _net_amount(row)
    cadence = cadence_key(row.get("cadence") or row.get("plan") or "")
    status = row.get("status") or ""
    row.update(
        {
            "family_slug": family_slug or row.get("family_slug") or "",
            "unit": unit_name or row.get("unit") or "",
            "unit_slug": unit_slug or row.get("unit_slug") or "",
            "school": school or row.get("school") or unit_name,
            "billing_type": billing_type,
            "plan_role": plan_role,
            "plan_role_label": "Additional plan" if plan_role == "additional" else "Primary plan",
            "original_amount": original,
            "next_charge_date": next_date,
            "due_kind": due_kind,
            "due_label": DUE_LABELS.get(due_kind, due_kind),
            "cadence_key": cadence,
            "cadence_label": CADENCE_LABELS.get(cadence, row.get("cadence") or row.get("plan") or "—"),
            "status_label": STATUS_LABELS.get(status, status or "—"),
            "duplicate_label": "Duplicate prevented" if row.get("duplicate") else "Not a duplicate",
            "final_amount": f"{net:.2f}",
            "program_key": program_key or infer_program_key(row.get("program") or ""),
            "program_label": row.get("program") or program_label(program_key) or "—",
        }
    )
    return row


def _future_targets(today):
    has_4cs = Exists(PortalAgencyProfile.objects.filter(child_id=OuterRef("pk")))
    children = list(
        PortalChild.objects.select_related("family", "family__unit", "unit")
        .prefetch_related("billing_plans", "agency_profiles")
        .filter(
            is_active=True,
            billing_cleared=False,
            auto_charge=True,
            next_charge_date__isnull=False,
            next_charge_date__gt=today,
            family__status="Active",
            family__is_suspended=False,
        )
        .filter(Q(billing_amount__gt=0) | has_4cs)
        .order_by("next_charge_date", "family__name", "name")
    )
    extra_has_4cs = Exists(PortalAgencyProfile.objects.filter(child_id=OuterRef("child_id")))
    extras = list(
        PortalChildBillingPlan.objects.select_related("child", "child__family", "child__family__unit", "child__unit")
        .prefetch_related("child__agency_profiles", "child__billing_plans")
        .filter(
            auto_charge=True,
            next_charge_date__isnull=False,
            next_charge_date__gt=today,
            child__is_active=True,
            child__billing_cleared=False,
            child__family__status="Active",
            child__family__is_suspended=False,
        )
        .filter(Q(billing_amount__gt=0) | extra_has_4cs)
        .order_by("next_charge_date", "child__family__name", "child__name")
    )
    primary_ids = set()
    targets = []
    for child in children:
        primary = primary_billing_plan(child)
        if primary:
            primary_ids.add(primary.pk)
        targets.append((child, primary or child))
    for plan in extras:
        if plan.pk in primary_ids:
            continue
        targets.append((plan.child, plan))
    return targets


def _filter_rows(rows, filters):
    filters = filters or {}
    unit = (filters.get("unit") or "").strip()
    program = (filters.get("program") or "").strip()
    cadence = (filters.get("cadence") or "").strip()
    billing_type = (filters.get("billing_type") or "").strip().lower()
    status = (filters.get("status") or "").strip().lower()
    filtered = []
    for row in rows:
        if unit and row.get("unit_slug") != unit:
            continue
        if program:
            key = row.get("program_key") or ""
            label = (row.get("program_label") or row.get("program") or "").strip()
            if program != key and program.lower() != label.lower():
                continue
        if cadence and row.get("cadence_key") != cadence:
            continue
        if billing_type and billing_type != (row.get("billing_type") or "").strip().lower():
            continue
        if status:
            if status in DUE_LABELS:
                if row.get("due_kind") != status:
                    continue
            elif status == "duplicate":
                if not row.get("duplicate"):
                    continue
            elif (row.get("status") or "").lower() != status:
                continue
        filtered.append(row)
    return filtered


def _cadence_totals(rows):
    totals = {
        "weekly": {"count": 0, "amount": Decimal("0.00")},
        "biweekly": {"count": 0, "amount": Decimal("0.00")},
        "monthly": {"count": 0, "amount": Decimal("0.00")},
    }
    due_amount = Decimal("0.00")
    future_amount = Decimal("0.00")
    for row in rows:
        cadence = row.get("cadence_key") or "weekly"
        if cadence not in totals:
            cadence = "weekly"
        amount = _money(row.get("final_amount"))
        totals[cadence]["count"] += 1
        totals[cadence]["amount"] += amount
        if row.get("due_kind") == "future":
            future_amount += amount
        else:
            due_amount += amount
    return {
        "weekly_count": totals["weekly"]["count"],
        "weekly_amount": f"{totals['weekly']['amount']:.2f}",
        "biweekly_count": totals["biweekly"]["count"],
        "biweekly_amount": f"{totals['biweekly']['amount']:.2f}",
        "monthly_count": totals["monthly"]["count"],
        "monthly_amount": f"{totals['monthly']['amount']:.2f}",
        "due_amount": f"{due_amount:.2f}",
        "future_amount": f"{future_amount:.2f}",
        "all_amount": f"{(due_amount + future_amount):.2f}",
        "all_count": len(rows),
    }


def build_recurring_billing_preview(today=None, mode=MODE_COMMAND, filters=None, page=1, page_size=PAGE_SIZE):
    """Structured dry-run for the Member billing page. Does not write."""
    today = today or timezone.localdate()
    mode = parse_preview_mode(mode)
    preview = preview_scheduled_billing(today=today, trigger=mode)
    children = _child_index()
    due_rows = []
    due_keys = set()
    for item in preview.items:
        child = children.get((item.get("family") or "", item.get("child") or ""))
        plan = _matching_plan(child, item) if child is not None else None
        row = _enrich_item(item, child=child, plan=plan, due_kind="due", today=today)
        due_rows.append(row)
        due_keys.add((row.get("family"), row.get("child"), row.get("program_label"), row.get("cadence_key"), row.get("plan_role")))

    future_rows = []
    for child, target in _future_targets(today):
        item = preview_plan_charge(child, target, today=today)
        plan = _plan_row_of(target) or (target if isinstance(target, PortalChildBillingPlan) else primary_billing_plan(child))
        row = _enrich_item(item, child=child, plan=plan, due_kind="future", today=today)
        key = (row.get("family"), row.get("child"), row.get("program_label"), row.get("cadence_key"), row.get("plan_role"))
        if key in due_keys:
            continue
        future_rows.append(row)

    all_rows = due_rows + future_rows
    all_rows.sort(
        key=lambda row: (
            0 if row.get("due_kind") == "due" else 1,
            row.get("next_charge_date") or "",
            row.get("family") or "",
            row.get("child") or "",
            row.get("program_label") or "",
        )
    )
    filtered = _filter_rows(all_rows, filters)
    paged = paginate_rows(filtered, page, page_size=page_size)
    counts = {
        "due": sum(1 for row in filtered if row.get("due_kind") == "due"),
        "future": sum(1 for row in filtered if row.get("due_kind") == "future"),
        "would_post": sum(1 for row in filtered if row.get("status") == "would_post"),
        "zero_copay": sum(1 for row in filtered if row.get("status") == "zero_copay"),
        "skipped": sum(1 for row in filtered if row.get("status") == "skipped"),
        "review": sum(1 for row in filtered if row.get("status") == "review"),
        "error": sum(1 for row in filtered if row.get("status") == "error"),
        "duplicate": sum(1 for row in filtered if row.get("duplicate")),
    }
    return {
        "mode": mode,
        "mode_label": (
            "Unattended scheduler"
            if mode == MODE_SCHEDULER
            else "Manual due-charge execution"
        ),
        "mode_note": (
            "Matches unattended posting: one period per plan, skip next charge dates more than 8 days overdue."
            if mode == MODE_SCHEDULER
            else "Matches Post due charges and the management command: up to 8 overdue periods, no 8-day skip."
        ),
        "today": today.isoformat(),
        "is_preview": True,
        "rows": paged["rows"],
        "page": paged,
        "unfiltered_count": len(all_rows),
        "filtered_count": len(filtered),
        "due_count": counts["due"],
        "future_count": counts["future"],
        "would_post_count": counts["would_post"],
        "zero_copay_count": counts["zero_copay"],
        "skipped_count": counts["skipped"],
        "review_count": counts["review"],
        "error_count": counts["error"],
        "duplicate_count": counts["duplicate"],
        "totals": _cadence_totals(filtered),
        "status_counts": counts,
        "units": sorted({(row.get("unit_slug"), row.get("unit")) for row in all_rows if row.get("unit_slug")}),
        "programs": PROGRAM_KEY_CHOICES,
        "cadences": list(CADENCE_LABELS.items()),
        "billing_types": sorted({row.get("billing_type") for row in all_rows if row.get("billing_type")}),
        "statuses": [
            ("due", "Currently due"),
            ("future", "Future scheduled"),
            ("would_post", "Would post"),
            ("zero_copay", "Zero copay"),
            ("skipped", "Skipped"),
            ("review", "Needs review"),
            ("error", "Error"),
            ("duplicate", "Duplicate prevented"),
        ],
        "preview_items": preview.items,
        "trigger": preview.trigger,
    }


def _child_has_appropriate_plan(child, today):
    plans = list(child.billing_plans.all())
    if not plans:
        cadence = (child.billing_plan or "").strip()
        if not cadence:
            return False
        if plan_uses_4cs_copay(child):
            return True
        if active_scholarship_for_plan(child, None, today):
            return True
        return bool(child.billing_amount and child.billing_amount > 0)
    for plan in plans:
        if not (plan.billing_plan or "").strip():
            continue
        if plan_uses_4cs_copay(child, plan):
            return True
        if active_scholarship_for_plan(child, plan, today):
            return True
        if plan.billing_amount and plan.billing_amount > 0:
            return True
    return False


def _exception_row(child, kind, reason, plan=None, today=None):
    unit_name, unit_slug = unit_label_for_child(child)
    school = (child.school or "").strip() or unit_name
    covering = agency_profile_covering(child, on_date=today)
    copay = ""
    if covering is not None and covering.weekly_copay is not None:
        copay = _money_text(covering.weekly_copay)
    amount = ""
    if plan is not None and plan.billing_amount is not None:
        amount = _money_text(plan.billing_amount)
    elif child.billing_amount is not None:
        amount = _money_text(child.billing_amount)
    family_status = "Suspended" if child.family.is_suspended else (child.family.status or "Active")
    return {
        "kind": kind,
        "kind_label": EXCEPTION_LABELS.get(kind, kind),
        "severity": EXCEPTION_SEVERITY.get(kind, "warning"),
        "family": child.family.name,
        "family_slug": child.family.slug,
        "child": child.name,
        "unit": unit_name,
        "unit_slug": unit_slug,
        "school": school,
        "program": _plan_program_label(plan or child),
        "billing_type": _billing_type_label(child, plan),
        "plan": (plan.billing_plan if plan is not None else child.billing_plan) or "—",
        "amount": amount,
        "copay": copay,
        "next_charge_date": (
            (plan.next_charge_date if plan is not None else child.next_charge_date).isoformat()
            if (plan.next_charge_date if plan is not None else child.next_charge_date)
            else ""
        ),
        "auto_charge": "On" if (plan.auto_charge if plan is not None else child.auto_charge) else "Off",
        "family_status": family_status,
        "reason": reason,
        "legitimate_zero_copay": kind == "zero_copay",
    }


def _plan_exception_rows(child, plan, today):
    rows = []
    uses_4cs = plan_uses_4cs_copay(child, plan)
    covering = agency_profile_covering(child, on_date=today)
    profiles = list(child.agency_profiles.all())
    if uses_4cs:
        if not profiles:
            rows.append(
                _exception_row(
                    child,
                    "missing_4cs_auth",
                    "This 4Cs plan has no authorization on file.",
                    plan=plan,
                    today=today,
                )
            )
        elif covering is None:
            rows.append(
                _exception_row(
                    child,
                    "expired_4cs_auth",
                    "No 4Cs authorization covers today. Expired or future-dated contracts are not used for billing.",
                    plan=plan,
                    today=today,
                )
            )
        else:
            cadence = plan.billing_plan or "Weekly"
            if cadence_key(cadence) == "weekly" and covering.weekly_copay is not None:
                expected = covering.weekly_copay
            else:
                expected = typical_parent_period_amount(covering, cadence)
            stored = plan.billing_amount
            if expected is not None and expected == 0:
                if stored not in (None, Decimal("0"), Decimal("0.00")) and stored != 0:
                    rows.append(
                        _exception_row(
                            child,
                            "auth_plan_mismatch",
                            (
                                f"Current 4Cs authorization copay is $0.00 but this plan still shows "
                                f"${stored:.2f}. A renewed zero-dollar copay should copy onto the 4Cs plan."
                            ),
                            plan=plan,
                            today=today,
                        )
                    )
                else:
                    rows.append(
                        _exception_row(
                            child,
                            "zero_copay",
                            "Current 4Cs authorization has a $0.00 copay. No parent charge is expected.",
                            plan=plan,
                            today=today,
                        )
                    )
            elif expected is not None and stored is not None and stored != expected:
                rows.append(
                    _exception_row(
                        child,
                        "auth_plan_mismatch",
                        (
                            f"Current 4Cs authorization copay is ${expected:.2f} but this plan is "
                            f"${stored:.2f}."
                        ),
                        plan=plan,
                        today=today,
                    )
                )
    if not plan.auto_charge:
        rows.append(
            _exception_row(
                child,
                "auto_off",
                "This plan exists but automatic billing is off, so the scheduler will not post it.",
                plan=plan,
                today=today,
            )
        )
    elif plan.next_charge_date is None:
        rows.append(
            _exception_row(
                child,
                "missing_next_date",
                "Automatic billing is on but this plan has no next charge date.",
                plan=plan,
                today=today,
            )
        )
    elif plan.next_charge_date < today:
        rows.append(
            _exception_row(
                child,
                "overdue",
                f"Next charge date {plan.next_charge_date.isoformat()} is overdue.",
                plan=plan,
                today=today,
            )
        )
    return rows


def build_billing_exceptions(today=None, filters=None, page=1, page_size=PAGE_SIZE):
    """Read-only review of billing configurations that may need attention."""
    today = today or timezone.localdate()
    children = (
        PortalChild.objects.select_related("family", "family__unit", "unit")
        .prefetch_related("billing_plans", "agency_profiles")
        .exclude(family__slug="practice")
        .order_by("family__name", "name")
    )
    rows = []
    for child in children:
        unit = child.unit or child.family.unit
        if is_placeholder_unit(unit):
            continue
        family = child.family
        withdrawn = (not child.is_active) or child.billing_cleared or (family.status or "").lower() == "withdrawn"
        suspended = family.is_suspended or (family.status or "").lower() == "suspended"
        if withdrawn:
            rows.append(
                _exception_row(
                    child,
                    "excluded_withdrawn",
                    "This member is withdrawn, inactive, or billing-cleared and is excluded from recurring billing.",
                    today=today,
                )
            )
            continue
        if suspended:
            rows.append(
                _exception_row(
                    child,
                    "excluded_suspended",
                    "This family is suspended. Recurring charges are not posted until the account is unsuspended.",
                    today=today,
                )
            )
            continue
        if (family.status or "Active") != "Active":
            continue
        plans = list(child.billing_plans.all())
        if not _child_has_appropriate_plan(child, today):
            rows.append(
                _exception_row(
                    child,
                    "no_plan",
                    "Active member has no private-pay, scholarship, or 4Cs billing plan that can be billed.",
                    today=today,
                )
            )
            continue
        if plans:
            for plan in plans:
                rows.extend(_plan_exception_rows(child, plan, today))
        else:
            placeholder = type(
                "PlanLike",
                (),
                {
                    "billing_plan": child.billing_plan,
                    "billing_amount": child.billing_amount,
                    "auto_charge": child.auto_charge,
                    "next_charge_date": child.next_charge_date,
                    "description": "",
                    "program_key": "",
                    "billing_kind": "",
                    "sort_order": 1,
                    "pk": None,
                },
            )()
            rows.extend(_plan_exception_rows(child, placeholder, today))
    filters = filters or {}
    unit = (filters.get("unit") or "").strip()
    kind = (filters.get("kind") or "").strip()
    filtered = []
    for row in rows:
        if unit and row.get("unit_slug") != unit:
            continue
        if kind and row.get("kind") != kind:
            continue
        filtered.append(row)
    paged = paginate_rows(filtered, page, page_size=page_size)
    kind_counts = {}
    for row in filtered:
        kind_counts[row["kind"]] = kind_counts.get(row["kind"], 0) + 1
    return {
        "rows": paged["rows"],
        "page": paged,
        "unfiltered_count": len(rows),
        "filtered_count": len(filtered),
        "kind_counts": kind_counts,
        "attention_count": sum(
            1
            for row in filtered
            if row.get("severity") in {"error", "warning"}
        ),
        "zero_copay_count": kind_counts.get("zero_copay", 0),
        "excluded_count": kind_counts.get("excluded_suspended", 0) + kind_counts.get("excluded_withdrawn", 0),
        "kinds": [(key, EXCEPTION_LABELS[key]) for key in EXCEPTION_LABELS],
        "today": today.isoformat(),
    }


def operational_billing_snapshot():
    """Comparable snapshot of records a preview must never change."""
    from .models import (
        PortalAgencyContractWeek,
        PortalBillingRun,
        PortalBillingSchedulerLock,
        PortalLedgerEntry,
    )

    return {
        "ledger": list(
            PortalLedgerEntry.objects.order_by("pk").values_list(
                "pk", "entry_type", "amount", "description", "date"
            )
        ),
        "plans": list(
            PortalChildBillingPlan.objects.order_by("pk").values_list(
                "pk",
                "next_charge_date",
                "last_auto_charge_date",
                "billing_amount",
                "auto_charge",
            )
        ),
        "children": list(
            PortalChild.objects.order_by("pk").values_list(
                "pk", "next_charge_date", "last_auto_charge_date", "auto_charge", "billing_amount"
            )
        ),
        "runs": PortalBillingRun.objects.count(),
        "locks": list(
            PortalBillingSchedulerLock.objects.values_list("pk", "holder", "acquired_at", "expires_at")
        ),
        "weeks": list(
            PortalAgencyContractWeek.objects.order_by("pk").values_list(
                "pk", "parent_posted", "parent_posted_on", "received"
            )
        ),
        "profiles": list(
            PortalAgencyProfile.objects.order_by("pk").values_list(
                "pk", "weekly_copay", "auth_start", "auth_end"
            )
        ),
        "families": list(
            PortalFamily.objects.order_by("pk").values_list("pk", "balance", "status", "is_suspended")
        ),
    }
