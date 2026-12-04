from datetime import date, datetime, time

from django.utils.dateparse import parse_date, parse_time

from .care_program import (
    attendance_care_values,
    attendance_session_label,
    filter_children_by_care,
    persist_attendance_care,
    record_attendance_session,
)
from .models import AttendanceRecord, PortalChild, PortalFamily, PortalProgram, PortalUnit
from .unit_visibility import (
    child_belongs_to_unit,
    children_for_unit,
    families_qs_for_unit,
)


DEFAULT_UNIT_SLUG = "school-18"


def portal_is_live():
    from django.conf import settings

    return not getattr(settings, "PORTAL_PREVIEW_MODE", False)


def parse_time_input(value):
    if not value:
        return datetime.now().time().replace(second=0, microsecond=0)
    if isinstance(value, time):
        return value
    parsed = parse_time(value)
    if parsed:
        return parsed
    return datetime.now().time().replace(second=0, microsecond=0)


def format_time_display(value):
    if not value:
        return ""
    if isinstance(value, str):
        return value
    hour = value.hour
    minute = value.minute
    ap = "AM" if hour < 12 else "PM"
    hour12 = hour % 12 or 12
    return f"{hour12}:{minute:02d} {ap}"


def get_attendance_date(request):
    raw = request.GET.get("date") or request.POST.get("date")
    if raw:
        parsed = parse_date(raw)
        if parsed:
            return parsed
    return date.today()


def get_unit(slug=DEFAULT_UNIT_SLUG):
    return PortalUnit.objects.filter(slug=slug, is_active=True).first()


def get_active_program(unit):
    if not unit:
        return None
    return PortalProgram.objects.filter(unit=unit, is_active=True).order_by("id").first()


def ensure_portal_seeded():
    from portal.models import PortalFamily

    return PortalChild.objects.exists() or PortalFamily.objects.exists()


def record_for_row(record):
    if not record:
        return {
            "status": AttendanceRecord.STATUS_EXPECTED,
            "check_in": "",
            "check_out": "",
            "method": "",
            "note": "",
            "has_check_in": False,
            "has_check_out": False,
        }
    return {
        "status": record.status,
        "check_in": format_time_display(record.check_in_time),
        "check_out": format_time_display(record.check_out_time),
        "method": record.method or "",
        "note": record.note or "",
        "has_check_in": bool(record.check_in_time),
        "has_check_out": bool(record.check_out_time),
    }


def child_can_check_out(record_data):
    return record_data["has_check_in"] and not record_data["has_check_out"]


def build_roster(unit, program, attendance_date, care="all"):
    if not unit:
        return []

    children = filter_children_by_care(
        list(children_for_unit(unit, active_only=True).order_by("name")),
        care,
    )
    records = {}
    if program:
        records = {
            record.child_id: record
            for record in AttendanceRecord.objects.filter(
                program=program,
                date=attendance_date,
                child__in=children,
                care__in=attendance_care_values(care),
            )
        }

    roster = []
    for child in children:
        record = records.get(child.id)
        row_data = record_for_row(record)
        roster.append(
            {
                "id": child.id,
                "child": child.name,
                "family": child.family.name,
                "grade": child.grade,
                "unit": unit.name if unit else "",
                "unit_slug": unit.slug if unit else "",
                "status": row_data["status"],
                "check_in": row_data["check_in"],
                "check_out": row_data["check_out"],
                "method": row_data["method"],
                "note": child.note or row_data["note"],
                "can_check_in": True,
                "can_check_out": child_can_check_out(row_data),
                "is_complete": row_data["has_check_in"] and row_data["has_check_out"],
            }
        )
    return roster


def compute_summary(roster, enrolled_total=None):
    present = sum(1 for row in roster if row["status"] == AttendanceRecord.STATUS_PRESENT)
    absent = sum(1 for row in roster if row["status"] == AttendanceRecord.STATUS_ABSENT)
    expected = sum(1 for row in roster if row["status"] == AttendanceRecord.STATUS_EXPECTED)
    checked_out = sum(1 for row in roster if row["check_out"])
    enrolled = enrolled_total if enrolled_total is not None else len(roster)
    return {
        "enrolled": enrolled,
        "present": present,
        "not_arrived": expected,
        "checked_out": checked_out,
        "absent": absent,
    }


def build_session_context(unit, program, attendance_date, roster):
    from django.utils.formats import date_format

    date_display = date_format(attendance_date, "l, F j, Y")
    return {
        "date_display": date_display,
        "date_value": attendance_date.isoformat(),
        "program": program.name if program else "",
        "unit": unit.name if unit else "",
        "program_start_time": program.start_time.strftime("%H:%M") if program else "15:00",
        "program_end_time": program.end_time.strftime("%H:%M") if program else "18:00",
        "program_start_display": format_time_display(program.start_time) if program else "3:00 PM",
        "program_end_display": format_time_display(program.end_time) if program else "6:00 PM",
        "summary": compute_summary(roster),
    }


def get_or_create_record(child, program, attendance_date, care="after"):
    session = persist_attendance_care(care)
    record = (
        AttendanceRecord.objects.filter(
            child=child,
            program=program,
            date=attendance_date,
            care__in=attendance_care_values(session),
        )
        .order_by("-care")
        .first()
    )
    if record:
        return record
    record, _ = AttendanceRecord.objects.get_or_create(
        child=child,
        program=program,
        date=attendance_date,
        care=session,
        defaults={"status": AttendanceRecord.STATUS_EXPECTED},
    )
    return record


def set_session_present(child, program, attendance_date, care, present, method="Staff"):
    """Mark or clear one session (before-care or after-care) without touching the other."""
    if present:
        record = get_or_create_record(child, program, attendance_date, care=care)
        record.status = AttendanceRecord.STATUS_PRESENT
        record.care = persist_attendance_care(care)
        if not record.check_in_time:
            record.check_in_time = datetime.now().time().replace(second=0, microsecond=0)
        record.method = record.method or method or "Staff"
        record.save()
        return record
    AttendanceRecord.objects.filter(
        child=child,
        program=program,
        date=attendance_date,
        care__in=attendance_care_values(care),
    ).delete()
    return None


def check_in_child(child_id, program, attendance_date, check_in_time, method="Staff", note="", care="after"):
    child = PortalChild.objects.select_related("family", "unit").get(pk=child_id, is_active=True)
    if program and not child_belongs_to_unit(child, program.unit):
        raise ValueError("This child is not enrolled at this program site.")
    record = get_or_create_record(child, program, attendance_date, care=care)
    record.status = AttendanceRecord.STATUS_PRESENT
    record.care = persist_attendance_care(care)
    record.check_in_time = check_in_time
    record.check_out_time = None
    record.method = method or "Staff"
    if note:
        record.note = note
    record.save()
    return record


def check_out_child(child_id, program, attendance_date, check_out_time, care="after"):
    child = PortalChild.objects.select_related("family", "unit").get(pk=child_id, is_active=True)
    if program and not child_belongs_to_unit(child, program.unit):
        raise ValueError("This child is not enrolled at this program site.")
    record = get_or_create_record(child, program, attendance_date, care=care)
    if not record.check_in_time:
        raise ValueError("Child must be checked in before check out.")
    record.check_out_time = check_out_time
    record.save()
    return record


def mark_absent(child_id, program, attendance_date, note="", care="after"):
    child = PortalChild.objects.select_related("family", "unit").get(pk=child_id, is_active=True)
    if program and not child_belongs_to_unit(child, program.unit):
        raise ValueError("This child is not enrolled at this program site.")
    record = get_or_create_record(child, program, attendance_date, care=care)
    record.status = AttendanceRecord.STATUS_ABSENT
    record.care = persist_attendance_care(care)
    record.check_in_time = None
    record.check_out_time = None
    record.method = ""
    if note:
        record.note = note
    record.save()
    return record


def undo_absent(child_id, program, attendance_date, care="after"):
    child = PortalChild.objects.select_related("family", "unit").get(pk=child_id, is_active=True)
    if program and not child_belongs_to_unit(child, program.unit):
        raise ValueError("This child is not enrolled at this program site.")
    record = get_or_create_record(child, program, attendance_date, care=care)
    record.status = AttendanceRecord.STATUS_EXPECTED
    record.care = persist_attendance_care(care)
    record.check_in_time = None
    record.check_out_time = None
    record.method = ""
    record.save()
    return record


def delete_attendance_records(child, attendance_date, care="after"):
    """Delete one session (or both) for a child on one day. Does not touch the child."""
    qs = AttendanceRecord.objects.filter(child=child, date=attendance_date)
    raw = (care or "").strip().lower()
    if raw not in {"both", "all"}:
        qs = qs.filter(care__in=attendance_care_values(care))
    records = list(qs.select_related("program", "child"))
    summaries = []
    for record in records:
        session = record_attendance_session(record)
        summaries.append(
            {
                "child_name": record.child.name,
                "date": record.date,
                "care": session,
                "session_label": attendance_session_label(session),
                "status": record.status,
            }
        )
    qs.delete()
    return summaries


def families_for_staff(unit, inactive=False):
    from .family_list import live_family_child_rows, prefetch_family_table_queryset

    families = prefetch_family_table_queryset(families_qs_for_unit(unit).order_by("name"))
    return live_family_child_rows(families, staff_unit=unit, inactive=inactive)


def attendance_redirect(request, attendance_date, extra_query=""):
    from django.shortcuts import redirect
    from django.urls import reverse

    from .staff_auth import get_portal_auth

    if get_portal_auth(request) == "admin":
        url = reverse("portal_admin_page", kwargs={"page": "attendance"})
    else:
        url = reverse("portal_staff_page", kwargs={"page": "attendance"})
    query = f"date={attendance_date.isoformat()}"
    unit = (request.POST.get("unit") or request.GET.get("unit") or "").strip()
    if unit:
        query = f"{query}&unit={unit}"
    care = (request.POST.get("care") or request.GET.get("care") or "").strip()
    if care:
        query = f"{query}&care={care}"
    if extra_query:
        query = f"{query}&{extra_query}"
    return redirect(f"{url}?{query}")
