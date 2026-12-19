from django.conf import settings
from django.contrib import messages
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from datetime import date, timedelta

from .report_sheets import (
    parse_sheet_date,
    signout_blank_context,
)

from .attendance_service import (
    attendance_redirect,
    build_roster,
    build_session_context,
    check_in_child,
    check_out_child,
    families_for_staff,
    get_active_program,
    get_attendance_date,
    get_unit,
    mark_absent,
    parse_time_input,
    portal_is_live,
    undo_absent,
)
from .demo_data import (
    ADMIN_AGENCIES,
    ADMIN_ALERTS,
    ADMIN_COMMUNICATIONS,
    ADMIN_DASHBOARD,
    ADMIN_ENROLLMENT_BY_UNIT,
    ADMIN_REPORTS,
    AGENCY_BILLING,
    AGENCY_UNIT_DATA,
    ATTENDANCE_ROSTER,
    ATTENDANCE_SESSION,
    BILLING_CHARGE_TYPES,
    CHECKIN_MODES,
    build_preview_payment_receipt,
    calculate_card_processing_fee,
    enrich_receipt_for_print,
    count_unread_messages,
    count_unread_support_tickets,
    DASHBOARD_ALERTS,
    FAMILIES,
    FAMILIES_BILLING,
    FAMILY_DETAILS,
    ADMIN_MEMBER_FAMILIES,
    FEE_RULES,
    get_incident,
    get_incident_roster_children,
    get_incidents_by_child_for_family,
    get_incidents_for_child,
    get_incidents_for_family,
    get_message_thread,
    get_staff_compliance_by_unit,
    get_support_ticket,
    get_support_tickets,
    INCIDENTS,
    INCIDENT_SEVERITY_OPTIONS,
    INCIDENT_TYPES,
    build_lesson_plan_preview,
    LESSON_PLANNER_SAMPLE,
    LESSON_PLANNER_TOPICS,
    MESSAGE_CATEGORIES,
    MESSAGE_THREADS,
    MEDICAL_ALERT_TYPES,
    MEDICAL_REPORT_META,
    MEDICAL_REPORT_ROWS,
    NEWSLETTER_TEMPLATES,
    NEWSLETTERS,
    NJ_LICENSING_FORMS,
    PARENT_ANNOUNCEMENTS,
    PARENT_PAYMENT_PREVIEWS,
    PARENT_ACCOUNT,
    PARENT_DROP_IN,
    PARENT_RECEIPTS,
    POLICIES_PER_CHILD,
    PORTAL_STAFF_ROLES,
    PORTAL_STAFF_USERS,
    prepare_billing_preview,
    get_family_policies,
    get_member_policy_summaries,
    PROGRAM_ROSTER,
    PROGRAMS,
    SAMPLE_APPLICATION,
    SCHOLARSHIP_ASSIGNMENTS,
    SCHOLARSHIP_CHILD_OPTIONS,
    SCHOLARSHIP_FUNDS,
    STAFF_APPLICATION_DETAILS,
    STAFF_APPLICATIONS,
    enrich_demo_application,
    STAFF_BILLING_PERMISSIONS,
    ADMIN_BILLING_PERMISSIONS,
    ABSENCE_CHARGE_ALERTS,
    STAFF_COMPLIANCE,
    STAFF_COMPLIANCE_CPR_REQUIRED_PER_UNIT,
    STAFF_PROGRAMS_SCHOOL_18,
    STAFF_REPORTS,
    STRIPE_PROCESSING_FEE,
    SUPPORT_TICKET_CATEGORIES,
    TAX_STATEMENT_ELIGIBILITY,
    TAX_STATEMENT_SETTINGS,
    UNITS,
)
from .live_services import (
    LIVE_FEATURE_LABELS,
    STILL_DEMO_LABELS,
    count_messages_unread_live,
    count_support_unread_live,
    family_meta_live,
    family_profile_live,
    get_announcements_live,
    get_incident_children_live,
    get_incident_live,
    get_incidents_by_child_for_family_live,
    get_incidents_for_child_live,
    get_incidents_for_family_live,
    get_incidents_live,
    get_message_thread_live,
    get_message_threads_live,
    get_newsletters_live,
    get_support_ticket_live,
    get_support_tickets_live,
)
from .parent_auth import (
    get_parent_account,
    parent_login_required,
    portal_preview_mode,
    resolve_preview_key,
)
from .staff_auth import (
    admin_login_required,
    admin_login_required_post,
    staff_login_required,
    staff_login_required_post,
    staff_or_admin_login_required_post,
)
from .parent_services import (
    build_parent_preview_live,
    get_account_live,
    get_billing_live,
    get_drop_in_live,
    get_parent_announcement_live,
    get_parent_avatar_context,
    get_parent_billing_for_request,
    get_parent_policy_data_live,
    get_pending_profile_changes,
    get_receipts_live,
    get_tax_eligibility_live,
    get_tax_statement_data,
    payment_to_receipt_dict,
    preview_key_for_family,
)
from enrollment.portal_integration import (
    application_to_portal_dict,
    applications_for_admin,
    applications_for_staff,
    first_reviewable_application,
    get_application_by_reference,
    parent_application_list_items,
    staff_application_detail as application_detail_dict,
    waitlist_for_admin,
    waitlist_for_staff,
)
from .pickup_services import (
    emergency_contact_report_data,
    emergency_contact_report_options,
    family_authorized_pickup,
    filter_emergency_contact_rows,
    pickup_report_data,
    pickup_report_programs,
)
from .models import PortalUnit
from .processing_fees import stripe_fee_display
from .stripe_services import stripe_configured


def _portal_data_live():
    return portal_is_live()


def _portal_families_live():
    return portal_is_live()


def _staff_family_profile(family_slug, unit=None, family_id=None):
    if _portal_families_live():
        return family_profile_live(family_slug, unit=unit, family_id=family_id)
    profile = FAMILY_DETAILS.get(family_slug)
    if profile:
        return profile
    family = next((f for f in FAMILIES if f["slug"] == family_slug), None)
    if not family:
        return None
    from .family_list import DEMO_CHILD_SCHOOLS

    return {
        "family_name": family["name"],
        "home_address": "—",
        "primary": {
            "name": family["primary_contact"],
            "relationship": "",
            "email": "",
            "phone": "",
            "phone_type": "",
        },
        "secondary": {"name": "", "relationship": "", "email": "", "phone": "", "phone_type": ""},
        "children": [
            {
                "name": c,
                "dob": "",
                "grade": "",
                "school": DEMO_CHILD_SCHOOLS.get(c, ""),
                "location": "School 18",
                "program": family["program"],
                "allergies": "",
                "medications": "",
            }
            for c in family["children"]
        ],
        "emergency_contacts": [],
    }


FAMILY_TAB_URL_KEYS = {
    "profile": "family_detail",
    "pickup": "family_pickup",
    "attendance": "family_attendance",
    "incidents": "family_incidents",
    "billing": "family_billing",
    "plans": "family_plans",
    "agency": "family_agency",
    "applications": "family_applications",
    "policies": "family_policies",
    "email": "family_email",
    "notes": "family_notes",
}


def _attach_member_info(extra, family_slug, unit=None, family_id=None):
    if extra.get("member_info") is not None or not _portal_families_live():
        return extra
    from .member_admin import member_info_for_family, resolve_family

    live_family = resolve_family(family_slug=family_slug, family_id=family_id or extra.get("family_id"), unit=unit)
    if live_family:
        extra.setdefault("family_id", live_family.pk)
        extra["member_info"] = member_info_for_family(live_family)
    return extra


def _family_list_rows_for_neighbors(area, unit=None, *, inactive=False):
    from .family_list import demo_family_list_rows

    if _portal_families_live():
        if area == "admin":
            from .admin_services import get_admin_families_live

            return get_admin_families_live(inactive=inactive)
        return families_for_staff(unit, inactive=inactive) if unit else []
    return demo_family_list_rows(area)


def _family_hub_url(
    area,
    family_tab,
    slug,
    family_id=None,
    parent_page=None,
    list_nav=None,
    child_id=None,
    child_name=None,
):
    from .family_list import family_list_querystring

    if family_tab == "parentview":
        if area != "admin":
            family_tab = "profile"
        elif parent_page and parent_page != "dashboard":
            url = reverse(
                "portal_admin_parent_preview_page",
                kwargs={"family_slug": slug, "page": parent_page},
            )
        else:
            url = reverse("portal_admin_parent_preview", kwargs={"family_slug": slug})
    else:
        key = FAMILY_TAB_URL_KEYS.get(family_tab, "family_detail")
        prefix = "portal_admin_" if area == "admin" else "portal_staff_"
        url = reverse(f"{prefix}{key}", kwargs={"family_slug": slug})
    query = family_list_querystring(
        list_nav,
        family_id=family_id if area == "admin" and family_id else None,
        child_id=child_id,
        child_name=child_name,
    )
    if query:
        url = f"{url}?{query}"
    return url


def _family_neighbor_link(area, row, family_tab, parent_page=None, list_nav=None):
    from .family_list import child_row_nav_name

    if not row:
        return None
    child_name = row.get("child_name")
    return {
        "id": row.get("id"),
        "slug": row["slug"],
        "name": child_row_nav_name(row),
        "child_id": row.get("child_id"),
        "child_name": child_name,
        "url": _family_hub_url(
            area,
            family_tab,
            row["slug"],
            row.get("id"),
            parent_page=parent_page,
            list_nav=list_nav,
            child_id=row.get("child_id"),
            child_name=child_name if child_name != "—" else None,
        ),
    }


def _family_neighbor_nav(request, area, family_slug, family_tab, family_id=None, parent_page=None):
    from .family_list import (
        adjacent_child_rows,
        apply_family_list_nav,
        family_list_querystring,
        resolve_family_list_nav,
    )

    unit = None if area == "admin" else _staff_unit(request)
    list_nav = resolve_family_list_nav(request, area)
    inactive = (list_nav.get("tab") or "") == "inactive"
    rows = apply_family_list_nav(
        _family_list_rows_for_neighbors(area, unit, inactive=inactive),
        list_nav,
    )
    previous, nxt, index, count = adjacent_child_rows(
        rows,
        slug=family_slug,
        family_id=family_id,
        child_id=list_nav.get("child_id"),
        child_name=list_nav.get("child"),
    )
    current = rows[index - 1] if index else None
    current_query = family_list_querystring(
        list_nav,
        family_id=family_id if area == "admin" and family_id else None,
        child_id=list_nav.get("child_id") or (current or {}).get("child_id"),
        child_name=list_nav.get("child") or (current or {}).get("child_name"),
    )
    return {
        "family_prev": _family_neighbor_link(
            area, previous, family_tab, parent_page=parent_page, list_nav=list_nav
        ),
        "family_next": _family_neighbor_link(
            area, nxt, family_tab, parent_page=parent_page, list_nav=list_nav
        ),
        "family_nav_index": index,
        "family_nav_count": count,
        "family_list_nav": list_nav,
        "family_account_query": current_query,
    }


def _attach_email_ledger(extra, request, *, area, family_slug=None, family_id=None, unit=None, full=False):
    from .member_admin import resolve_family
    from .parent_email_log import email_ledger_context

    family = None
    if family_slug or family_id:
        family = resolve_family(family_slug=family_slug, family_id=family_id, unit=unit)
    extra.update(
        email_ledger_context(
            request,
            area=area,
            family=family,
            unit=unit,
            full=full,
        )
    )


def _attach_email_compose(extra):
    from core.email_service import portal_bcc_email, portal_sending_email

    from .member_admin import staff_email_cc_choices

    extra.setdefault("staff_cc_choices", staff_email_cc_choices())
    extra.setdefault("portal_sending_email", portal_sending_email())
    extra.setdefault("portal_bcc_email", portal_bcc_email())


def _staff_family_context(family_slug, page_title, family_tab, request=None, unit=None, **extra):
    if unit is None and request is not None:
        unit = _staff_unit(request)
    family_id = extra.get("family_id")
    if not family_id and request is not None:
        family_id = _family_id_from_request(request) or None
    profile = _staff_family_profile(family_slug, unit=unit, family_id=family_id)
    if not profile:
        return None
    if _portal_families_live():
        family_meta = family_meta_live(family_slug, unit=unit, family_id=family_id) or {}
    else:
        family_meta = next((f for f in FAMILIES if f["slug"] == family_slug), {})
    if _portal_data_live():
        family_incidents = get_incidents_for_family_live(family_slug, unit)
    else:
        family_incidents = get_incidents_for_family(family_slug)
    parent_email = (profile.get("primary") or {}).get("email") or extra.get("parent_email") or ""
    if not parent_email and _portal_families_live():
        from .member_admin import parent_email_for_family, resolve_family

        live_family = resolve_family(family_slug=family_slug, unit=unit)
        if live_family:
            parent_email = parent_email_for_family(live_family)
    extra.setdefault("parent_email", parent_email)
    extra.setdefault("family_id", family_id or (family_meta or {}).get("id"))
    extra.setdefault("email_send_url", "portal_staff_family_email_send")
    from .family_list import account_child_context

    extra.update(account_child_context(profile, family_meta, extra.get("billing")))
    extra.setdefault("family_search_url", reverse("portal_staff_family_search"))
    if request is not None:
        extra.update(
            _family_neighbor_nav(request, "staff", family_slug, family_tab, extra.get("family_id"))
        )
    _attach_member_info(extra, family_slug, unit=unit, family_id=extra.get("family_id"))
    if family_tab == "profile":
        from .member_admin import program_units

        extra.setdefault("program_units", program_units())
    if family_tab == "profile" and request is not None:
        from .member_admin import consume_parent_password_reset_flash

        extra.setdefault(
            "parent_password_reset",
            consume_parent_password_reset_flash(request, family_slug),
        )
    if request is not None and family_tab in {"email", "profile"}:
        _attach_email_ledger(
            extra,
            request,
            area="staff",
            family_slug=family_slug,
            family_id=extra.get("family_id"),
            unit=unit,
        )
        _attach_email_compose(extra)
    return _staff_context(
        page_title,
        request=request,
        profile=profile,
        family_meta=family_meta,
        family_slug=family_slug,
        family_tab=family_tab,
        family_incident_count=len(family_incidents),
        staff_page_slug="families",
        **extra,
    )


def _family_hub_context(request, area, family_slug, page_title, family_tab, **extra):
    family_id = extra.pop("family_id", None) or _family_id_from_request(request) or None
    unit = None if area == "admin" else _staff_unit(request)
    profile = extra.pop("profile", None) or _staff_family_profile(family_slug, unit=unit, family_id=family_id)
    if not profile:
        return None
    if _portal_families_live():
        family_meta = family_meta_live(family_slug, unit=unit, family_id=family_id) or {}
    else:
        family_meta = next((f for f in FAMILIES if f["slug"] == family_slug), {})
    if _portal_data_live():
        family_incidents = get_incidents_for_family_live(family_slug)
    else:
        family_incidents = get_incidents_for_family(family_slug)
    parent_email = extra.get("parent_email") or (profile.get("primary") or {}).get("email") or ""
    if not parent_email and _portal_families_live():
        from .member_admin import parent_email_for_family, resolve_family

        live_family = resolve_family(family_slug=family_slug, family_id=family_id, unit=unit)
        if live_family:
            parent_email = parent_email_for_family(live_family)
            family_id = live_family.pk
    extra.setdefault("parent_email", parent_email)
    extra.setdefault("family_id", family_id or (family_meta or {}).get("id"))
    extra.setdefault(
        "email_send_url",
        "portal_admin_family_email_send" if area == "admin" else "portal_staff_family_email_send",
    )
    from .family_list import account_child_context

    extra.update(account_child_context(profile, family_meta, extra.get("billing")))
    extra.setdefault(
        "family_search_url",
        reverse("portal_admin_family_search" if area == "admin" else "portal_staff_family_search"),
    )
    extra.setdefault("medical_alert_types", MEDICAL_ALERT_TYPES)
    extra.setdefault("family_incident_count", len(family_incidents))
    extra.update(
        _family_neighbor_nav(request, area, family_slug, family_tab, extra.get("family_id"))
    )
    _attach_member_info(extra, family_slug, unit=unit, family_id=extra.get("family_id"))
    if family_tab == "profile":
        from .member_admin import consume_parent_password_reset_flash, program_units

        extra.setdefault("program_units", program_units())
        extra.setdefault(
            "parent_password_reset",
            consume_parent_password_reset_flash(request, family_slug),
        )
    if family_tab in {"email", "profile"}:
        _attach_email_ledger(
            extra,
            request,
            area=area,
            family_slug=family_slug,
            family_id=extra.get("family_id"),
            unit=unit,
        )
        _attach_email_compose(extra)
    if area == "admin":
        if _portal_families_live():
            from .member_admin import resolve_family

            live_family = resolve_family(family_slug=family_slug, family_id=extra.get("family_id"))
            if live_family:
                extra.setdefault("family_id", live_family.pk)
                for key, value in _admin_family_ops_context(live_family).items():
                    extra.setdefault(key, value)
        return _finalize_admin_context(
            request,
            _portal_context(
                "admin",
                page_title,
                admin_page_slug="families",
                profile=profile,
                family_meta=family_meta,
                family_slug=family_slug,
                family_tab=family_tab,
                **extra,
            ),
        )
    extra.setdefault("staff_page_slug", "families")
    return _staff_context(
        page_title,
        request=request,
        profile=profile,
        family_meta=family_meta,
        family_slug=family_slug,
        family_tab=family_tab,
        **extra,
    )


def _family_billing_bundle(request, area, family_slug):
    from .ai_assistant import request_is_ai_account
    from .billing_services import (
        MONTH_DAYS,
        WEEKDAYS,
        get_family_for_billing,
        get_refundable_payments,
        prepare_billing_for_staff,
    )
    from .staff_auth import billing_permissions_for_staff, get_staff_account

    permissions = billing_permissions_for_staff(
        None if area == "admin" else get_staff_account(request.user),
        portal_area=area,
    )
    unit = None if area == "admin" else _staff_unit(request)
    refundable_payments = []
    staff_stripe_enabled = stripe_configured()
    ai_readonly = request_is_ai_account(request)
    if _portal_families_live() and (area == "admin" or unit):
        family = get_family_for_billing(family_slug, unit, family_id=_family_id_from_request(request))
        if not family:
            return None
        if staff_stripe_enabled and not ai_readonly:
            from .stripe_services import confirm_checkout_payment, reconcile_pending_stripe_payments_for_family

            session_id = (request.GET.get("session_id") or "").strip()
            if session_id:
                confirmed = confirm_checkout_payment(session_id, family=family)
                if confirmed:
                    messages.success(request, "Card payment posted to the family ledger.")
                    try:
                        from .activity_log import log_activity

                        log_activity(
                            request,
                            action="payment",
                            action_label="Recorded a card payment",
                            object_type="family",
                            object_label=family.name,
                        )
                    except Exception:
                        pass
                else:
                    messages.info(
                        request,
                        "If the card payment is still processing, refresh this page in a moment.",
                    )
            reconcile_pending_stripe_payments_for_family(family)
        billing = prepare_billing_for_staff(family, permissions, unit=unit)
        if area == "admin":
            from .admin_services import get_member_families_live

            families = get_member_families_live()
            refundable_payments = get_refundable_payments(family)
        else:
            families = families_for_staff(unit)
    else:
        billing = FAMILIES_BILLING.get(family_slug)
        if not billing:
            return None
        billing = prepare_billing_preview(billing, permissions)
        families = ADMIN_MEMBER_FAMILIES if area == "admin" else FAMILIES
    return {
        "billing": billing,
        "billing_permissions": permissions,
        "charge_types": BILLING_CHARGE_TYPES,
        "families": families,
        "billing_live": _portal_families_live(),
        "today": timezone.localdate().isoformat(),
        "plan_weekdays": WEEKDAYS,
        "plan_month_days": MONTH_DAYS,
        "refundable_payments": refundable_payments,
        "staff_stripe_enabled": staff_stripe_enabled,
    }


def _finalize_admin_context(request, context):
    from .parent_auth import portal_preview_mode
    from .practice_parent import practice_parent_available, practice_login_hint
    from .staff_auth import is_admin_portal_authenticated

    context["admin_authenticated"] = portal_preview_mode() or is_admin_portal_authenticated(request)
    from .staff_auth import portal_switch_flags

    context.update(portal_switch_flags(request.user))
    context["practice_parent_available"] = practice_parent_available()
    context["practice_parent_login"] = practice_login_hint() if context["practice_parent_available"] else None
    return context


def _portal_back_fallback(area, pay_query=""):
    if area == "parent":
        return reverse("portal_parent_page", kwargs={"page": "dashboard"}) + pay_query
    if area == "staff":
        return reverse("portal_staff_page", kwargs={"page": "dashboard"})
    if area == "admin":
        return reverse("portal_admin_page", kwargs={"page": "dashboard"})
    return reverse("portal_home")


def _application_portal_urls(area, app_slug, *, waitlist=False):
    list_page = "waitlist" if waitlist else "applications"
    list_label = "Waitlist" if waitlist else "Applications"
    if area == "admin":
        return {
            "list": reverse("portal_admin_page", kwargs={"page": list_page}),
            "list_label": list_label,
            "review": reverse("portal_admin_application_review", kwargs={"app_slug": app_slug}),
            "print": reverse("portal_admin_application_print", kwargs={"app_slug": app_slug}),
            "edit": reverse("portal_admin_member_ops"),
            "detail": reverse("portal_admin_application_detail", kwargs={"app_slug": app_slug}),
        }
    return {
        "list": reverse("portal_staff_page", kwargs={"page": list_page}),
        "list_label": list_label,
        "review": reverse("portal_staff_application_review", kwargs={"app_slug": app_slug}),
        "print": reverse("portal_staff_application_print", kwargs={"app_slug": app_slug}),
        "detail": reverse("portal_staff_application_detail", kwargs={"app_slug": app_slug}),
    }


def _family_id_from_request(request):
    return request.GET.get("id") or request.GET.get("family_id") or ""


def _family_nav_context(area, family_slug, family_tab, family_id=None, unit=None):
    from .family_nav import family_account_nav_context

    return family_account_nav_context(
        area,
        family_slug,
        family_tab,
        family_id=family_id,
        unit=unit,
        live=_portal_families_live(),
    )


def _admin_family_ops_context(family):
    from .member_admin import SUSPEND_REASONS, matching_prior_balances
    from .models import PortalDiscountPlan, PortalPriorBalance

    from .family_merge import describe_family, suggested_merge_families

    merge_candidates = []
    for other in suggested_merge_families(family):
        merge_candidates.append(
            {
                "id": other.pk,
                "label": describe_family(other),
                "name": other.name,
                "unit": other.unit.name if other.unit_id else "",
            }
        )
    return {
        "family_id": family.pk,
        "suspend_reasons": SUSPEND_REASONS,
        "matching_prior_balances": matching_prior_balances(family),
        "discount_plans": PortalDiscountPlan.objects.filter(is_active=True),
        "unlinked_prior_balances": PortalPriorBalance.objects.filter(linked_family__isnull=True),
        "merge_candidates": merge_candidates,
    }


def _application_location_context(app):
    from enrollment.locations import get_enrollment_location_choices, get_location_label

    choices = list(get_enrollment_location_choices())
    current = app.program_location or ""
    choice_values = {value for value, _ in choices}
    if current and current not in choice_values:
        label = get_location_label(current)
        choices.insert(0, (current, f"{label} (update required)"))
    elif not current:
        choices.insert(0, ("", "Choose a location"))
    return {
        "location_choices": choices,
        "program_location": current,
    }


def _demo_waitlist_rows():
    rows = []
    for index, row in enumerate(STAFF_APPLICATIONS, start=1):
        status = (row.get("status") or "").lower()
        if "waitlist" not in status:
            continue
        item = {
            **row,
            "unit": row.get("unit", "School 18"),
            "unit_slug": row.get("unit_slug", ""),
            "status_slug": "waitlist",
            "waitlist_position": len(rows) + 1,
        }
        rows.append(item)
    if rows:
        return rows
    return [
        {
            "slug": "jordan-jacobs",
            "child": "Jordan Jacobs",
            "family": "Jacobs",
            "family_slug": "jacobs",
            "unit": "School 18",
            "submitted": "Sep 8, 2026 9:12 AM",
            "program": "Before care (waitlist)",
            "status": "Waitlist",
            "status_slug": "waitlist",
            "waitlist_position": 1,
            "returning": False,
        }
    ]


def _can_approve_this_application(request, app, portal_area):
    from .staff_auth import can_approve_enrollment_application, get_staff_account, is_portal_admin

    if portal_area == "admin" or is_portal_admin(request.user):
        return True
    if not app:
        return False
    return can_approve_enrollment_application(get_staff_account(request.user), app, portal_area)


def _portal_context(area, page_title, **extra):
    from .attendance_service import portal_is_live

    preview_mode = getattr(settings, "PORTAL_PREVIEW_MODE", False)
    staging_site = getattr(settings, "STAGING_SITE", False)
    live = portal_is_live() if area in ("admin", "staff") else _portal_data_live()
    context = {
        "portal_area": area,
        "page_title": page_title,
        "preview_mode": preview_mode,
        "staging_site": staging_site,
        "show_dev_hints": preview_mode and not staging_site,
        "portal_live": live,
        "live_feature_labels": LIVE_FEATURE_LABELS if live else [],
        "still_demo_labels": STILL_DEMO_LABELS if live else [],
        **extra,
    }
    if area in ("staff", "admin", "parent"):
        from .page_guides import page_guide_from_context

        context["page_guide"] = page_guide_from_context(context)
    request_obj = extra.get("request")
    ai_session = False
    if request_obj is not None:
        from .ai_assistant import is_ai_assistant_user

        ai_session = is_ai_assistant_user(getattr(request_obj, "user", None))
    if area == "admin" and not ai_session:
        context.setdefault("can_approve_applications", True)
        context.setdefault("can_approve_waitlist", True)
        context.setdefault("can_edit_applications", True)
        context.setdefault("can_see_billing", True)
        context.setdefault("can_delete_attendance", True)
        context.setdefault("can_manage_outside_programs", True)
    if ai_session:
        context["can_approve_applications"] = False
        context["can_approve_waitlist"] = False
        context["can_edit_applications"] = False
        context["can_delete_attendance"] = False
        context["can_manage_outside_programs"] = False
        context["can_add_charge"] = False
        context["can_see_billing"] = True
        context["show_attendance_medical_link"] = False
        context["hide_medical_for_ai"] = True
    if area == "staff":
        context.setdefault("can_see_billing", True)
        context.setdefault("can_delete_attendance", False)
    if "portal_back_fallback" not in context:
        pay_query = context.get("parent_pay_query", "")
        context["portal_back_fallback"] = _portal_back_fallback(area, pay_query)
    return _restrict_ai_page_context(extra.get("request"), context)


def _restrict_ai_page_context(request, context):
    from .ai_assistant import is_ai_assistant_user

    if request is None or not is_ai_assistant_user(getattr(request, "user", None)):
        return context
    context["show_attendance_medical_link"] = False
    context["hide_medical_for_ai"] = True
    context["show_checkin_panel"] = False
    context["show_bulk_checkin_panel"] = False
    context["show_checkout_panel"] = False
    context["show_bulk_checkout_panel"] = False
    return context


def _staff_unit(request=None):
    if request is not None:
        from .staff_auth import resolve_staff_unit

        return resolve_staff_unit(request)
    return get_unit() if _portal_data_live() else None


def _staff_context(page_title, request=None, **extra):
    unit = _staff_unit(request)
    staff_unit = unit.name if unit else "School 18"
    ctx = _portal_context("staff", page_title, staff_unit=staff_unit, request=request, **extra)
    if extra.get("school_options") is None and unit and _portal_data_live():
        from .member_admin import known_school_names

        ctx["school_options"] = known_school_names(unit)
    if request is not None:
        from .staff_auth import (
            application_permissions_for_staff,
            billing_permissions_for_staff,
            get_staff_account,
            is_staff_portal_authenticated,
            staff_accessible_units,
        )

        account = get_staff_account(request.user)
        ctx["staff_account"] = account
        ctx["billing_permissions"] = billing_permissions_for_staff(account)
        ctx.update(application_permissions_for_staff(account, portal_area="staff"))
        ctx["staff_authenticated"] = is_staff_portal_authenticated(request) or portal_preview_mode()
        ctx["staff_units"] = list(staff_accessible_units(request.user)) if request.user.is_authenticated else []
        ctx["staff_unit_slug"] = unit.slug if unit else ""
        from .staff_auth import (
            can_delete_attendance,
            can_manage_outside_programs,
            is_front_desk,
            is_program_director,
            portal_switch_flags,
            staff_can_see_billing,
        )

        ctx["can_see_billing"] = staff_can_see_billing(account)
        ctx["can_delete_attendance"] = can_delete_attendance(
            account, portal_area="staff", user=request.user
        )
        ctx["is_program_director"] = is_program_director(account)
        ctx["is_front_desk"] = is_front_desk(account)
        ctx["can_manage_outside_programs"] = can_manage_outside_programs(account)
        ctx.update(portal_switch_flags(request.user))
    return ctx


def _parent_preview_key(request):
    return resolve_preview_key(request)


PREVIEW_FAMILY_SLUG = {
    "private-pay": "jacobs",
    "4cs": "martinez",
    "scholarship": "williams",
}


def _parent_live_mode(request):
    if portal_preview_mode() or not request.user.is_authenticated:
        return False
    if not portal_is_live():
        return False
    return bool(get_parent_account(request.user))


PARENT_CONTACT_EMAIL = "Jakeraj@yeanj.org"


def _parent_contact_form(data=None, account=None, lang="en"):
    from .forms import ParentContactForm

    initial = {}
    if account:
        user = account.user
        name = (user.get_full_name() or "").strip() if user else ""
        if not name and account.family:
            name = account.family.primary_contact or ""
        email = (user.email if user else "") or ""
        initial = {"name": name, "email": email}
    if data is not None:
        return ParentContactForm(data, initial=initial, lang=lang)
    return ParentContactForm(initial=initial, lang=lang)


def _parent_contact_page_extras(request, account=None):
    from .parent_i18n import get_parent_language

    return {
        "contact_form": _parent_contact_form(account=account, lang=get_parent_language(request)),
        "contact_submitted": request.GET.get("sent") == "1",
        "parent_contact_email": PARENT_CONTACT_EMAIL,
    }


def _parent_emergency_contacts_extras(request, context):
    from .emergency_contact_services import demo_emergency_children, parent_emergency_children
    from .forms import ParentEmergencyContactForm

    account = get_parent_account(request.user) if request.user.is_authenticated else None
    live = _parent_live_mode(request) and account
    if live:
        children = parent_emergency_children(account.family)
    else:
        profile = (context.get("parent_preview") or {}).get("profile") or context.get("profile") or {}
        children = demo_emergency_children(profile)
    extras = {
        "emergency_children": children,
        "emergency_contact_form": ParentEmergencyContactForm(),
        "page_guide_key": "parent-emergency-contacts",
        "can_edit_emergency_contacts": bool(live) and not context.get("admin_support_preview"),
    }
    from .page_guides import page_guide_from_context

    extras["page_guide"] = page_guide_from_context({**context, **extras})
    return extras


def _parent_policy_data(preview_key):
    slug = PREVIEW_FAMILY_SLUG.get(preview_key, "jacobs")
    return get_family_policies(slug)


def append_query_params(existing_query="", **kwargs):
    from urllib.parse import urlencode

    params = {
        key: value
        for key, value in kwargs.items()
        if value is not None and str(value) != ""
    }
    if not params:
        return existing_query or ""
    encoded = urlencode(params)
    if existing_query:
        separator = "&" if existing_query.startswith("?") else "?"
        return f"{existing_query}{separator}{encoded}"
    return f"?{encoded}"


def _parent_pay_query(request):
    if _parent_live_mode(request):
        return ""
    preview_key = _parent_preview_key(request)
    demo_key = preview_key if preview_key in PARENT_PAYMENT_PREVIEWS else "private-pay"
    return f"?pay={demo_key}"


def _attach_parent_ui(request, context, family=None):
    from .parent_i18n import (
        SUPPORTED_LANGUAGES,
        YEA_ORG_NAME,
        get_parent_language,
        header_balance,
        last_paid_receipt,
        page_title_for,
        translations,
    )

    lang = get_parent_language(request)
    context["parent_lang"] = lang
    context["parent_languages"] = SUPPORTED_LANGUAGES
    context["yea_org_name"] = YEA_ORG_NAME
    slug = context.get("parent_page_slug") or ""
    if slug:
        context["page_title"] = page_title_for(lang, slug, context.get("page_title") or "")
    context["parent_header"] = header_balance(context.get("parent_preview"))
    preview_key = context.get("parent_preview_key")
    raw = last_paid_receipt(context.get("receipts"))
    if raw:
        if raw.get("company_name"):
            context["last_receipt"] = raw
        else:
            context["last_receipt"] = enrich_receipt_for_print(
                raw, preview_key or _parent_preview_key(request), family=family
            )
    else:
        context["last_receipt"] = None
    context.pop("receipt_previews", None)
    return context


def _parent_context(request, page_title, page_slug="", **extra):
    preview_key = _parent_preview_key(request)
    account = get_parent_account(request.user) if request.user.is_authenticated else None
    if _parent_live_mode(request) and account:
        preview = build_parent_preview_live(account.family, account)
        pay_query = ""
        account_data = get_account_live(account)
        receipts = get_receipts_live(account.family)
        policy_data = get_parent_policy_data_live(account.family)
        parent_announcement = get_parent_announcement_live(account.family)
        drop_in = get_drop_in_live(account)
        preview_key = preview_key_for_family(account.family)
        pending_profile_changes = get_pending_profile_changes(account)
    else:
        demo_key = preview_key if preview_key in PARENT_PAYMENT_PREVIEWS else "private-pay"
        preview = PARENT_PAYMENT_PREVIEWS[demo_key]
        pay_query = f"?pay={demo_key}"
        account_data = PARENT_ACCOUNT.get(demo_key, {})
        receipts = PARENT_RECEIPTS.get(demo_key, [])
        policy_data = _parent_policy_data(demo_key)
        parent_announcement = PARENT_ANNOUNCEMENTS.get(demo_key, {})
        drop_in = dict(PARENT_DROP_IN.get(demo_key, {}))
        drop_in.setdefault("offered", True)
        drop_in.setdefault("show_program_details", True)
        pending_profile_changes = []
    if policy_data:
        _attach_parent_policy_print_urls(policy_data)
    parent_avatar = get_parent_avatar_context(account, preview)
    from .staff_auth import get_portal_auth

    parent_signed_in = bool(account) and get_portal_auth(request) == "parent"
    show_drop_off_tab = False
    if account:
        from .drop_off_services import family_has_drop_off

        show_drop_off_tab = family_has_drop_off(account.family)
    elif extra.get("admin_preview_sample"):
        show_drop_off_tab = True
    support_view = None
    if account and parent_signed_in:
        from .support_view import active_support_view

        support_view = active_support_view(account.family)
    from .practice_parent import (
        can_return_to_admin,
        is_practice_parent_session,
        practice_can_use_stripe_checkout,
    )

    practice_session = is_practice_parent_session(request, account)
    practice_standin = practice_session and not practice_can_use_stripe_checkout()
    parent_stripe_ok = (
        practice_session
        or (_parent_live_mode(request) and stripe_configured())
    )
    context = _portal_context(
        "parent",
        page_title,
        parent_preview_key=preview_key,
        parent_preview=preview,
        parent_page_slug=page_slug,
        parent_pay_query=pay_query,
        parent_announcement=parent_announcement,
        receipts=receipts,
        drop_in=drop_in,
        account=account_data,
        policy_data=policy_data,
        policies_per_child=POLICIES_PER_CHILD,
        parent_stripe_enabled=parent_stripe_ok,
        practice_parent_session=practice_session,
        practice_checkout_standin=practice_standin,
        practice_can_return_to_admin=can_return_to_admin(request),
        parent_authenticated=parent_signed_in or portal_preview_mode(),
        parent_avatar=parent_avatar,
        parent_can_manage_photo=bool(account) and not portal_preview_mode(),
        pending_profile_changes=pending_profile_changes,
        parent_support_view_active=bool(support_view),
        show_drop_off_tab=show_drop_off_tab,
        parent_pwa=True,
        **extra,
    )
    family = account.family if account else extra.get("preview_family")
    return _attach_parent_ui(request, context, family=family)


def _staff_attendance_context(request):
    from .care_program import CARE_FILTER_CHOICES, normalize_care_filter

    unit = _staff_unit(request)
    program = get_active_program(unit)
    attendance_date = get_attendance_date(request)
    care = normalize_care_filter(request.GET.get("care", ""))
    roster = build_roster(unit, program, attendance_date, care=care)
    extras = _attendance_page_links(
        reverse("portal_staff_page", kwargs={"page": "attendance"}),
        attendance_date,
        unit_slug="",
        show_unit_filter=False,
        care=care,
    )
    return {
        "attendance": build_session_context(unit, program, attendance_date, roster),
        "roster": roster,
        "attendance_live": portal_is_live(),
        "attendance_needs_seed": False,
        "checkin_modes": CHECKIN_MODES,
        "medical_alert_types": MEDICAL_ALERT_TYPES,
        "show_checkin_panel": request.GET.get("checkin") == "1" and request.GET.get("bulk") != "1",
        "show_bulk_checkin_panel": request.GET.get("checkin") == "1" and request.GET.get("bulk") == "1",
        "show_checkout_panel": request.GET.get("checkout") == "1" and request.GET.get("bulk") != "1",
        "show_bulk_checkout_panel": request.GET.get("checkout") == "1" and request.GET.get("bulk") == "1",
        "attendance_heading": "Attendance",
        "show_attendance_medical_link": True,
        "attendance_care": "" if care == "all" else care,
        "attendance_care_choices": list(CARE_FILTER_CHOICES),
        **extras,
    }


def _attendance_page_links(page_url, attendance_date, *, unit_slug="", show_unit_filter=False, units=None, care=""):
    from .care_program import normalize_care_filter

    query = f"date={attendance_date.isoformat()}"
    if unit_slug:
        query = f"{query}&unit={unit_slug}"
    care = normalize_care_filter(care)
    if care and care != "all":
        query = f"{query}&care={care}"
    return {
        "attendance_page_url": page_url,
        "attendance_qs": query,
        "attendance_unit_slug": unit_slug,
        "show_attendance_unit_filter": show_unit_filter,
        "show_attendance_unit_column": show_unit_filter and not unit_slug,
        "attendance_units": units or [],
        "attendance_care": "" if care == "all" else care,
    }


def _admin_attendance_context(request):
    from .care_program import CARE_FILTER_CHOICES, normalize_care_filter
    from .member_admin import program_units

    attendance_date = get_attendance_date(request)
    care = normalize_care_filter(request.GET.get("care", ""))
    units = list(program_units())
    unit_slug = (request.GET.get("unit") or "").strip()
    unit = next((item for item in units if item.slug == unit_slug), None) if unit_slug else None
    if unit:
        program = get_active_program(unit)
        roster = build_roster(unit, program, attendance_date, care=care)
        attendance = build_session_context(unit, program, attendance_date, roster)
    else:
        roster = []
        for item in units:
            program = get_active_program(item)
            roster.extend(build_roster(item, program, attendance_date, care=care))
        roster.sort(key=lambda row: (row.get("child") or "").lower())
        attendance = build_session_context(None, None, attendance_date, roster)
        attendance["unit"] = "All units"
        attendance["program"] = "All programs"
    extras = _attendance_page_links(
        reverse("portal_admin_page", kwargs={"page": "attendance"}),
        attendance_date,
        unit_slug=unit.slug if unit else "",
        show_unit_filter=True,
        units=[(item.slug, item.name) for item in units],
        care=care,
    )
    return {
        "attendance": attendance,
        "roster": roster,
        "attendance_live": portal_is_live(),
        "attendance_needs_seed": False,
        "checkin_modes": CHECKIN_MODES,
        "medical_alert_types": MEDICAL_ALERT_TYPES,
        "show_checkin_panel": request.GET.get("checkin") == "1" and request.GET.get("bulk") != "1",
        "show_bulk_checkin_panel": request.GET.get("checkin") == "1" and request.GET.get("bulk") == "1",
        "show_checkout_panel": request.GET.get("checkout") == "1" and request.GET.get("bulk") != "1",
        "show_bulk_checkout_panel": request.GET.get("checkout") == "1" and request.GET.get("bulk") == "1",
        "attendance_heading": "Review attendance",
        "show_attendance_medical_link": False,
        "page_guide_key": "admin-attendance",
        "attendance_care": "" if care == "all" else care,
        "attendance_care_choices": list(CARE_FILTER_CHOICES),
        **extras,
    }


def _resolve_attendance_scope(request, child_id=None):
    """Unit + program for live attendance actions (staff header or admin picker)."""
    from .member_admin import program_units
    from .models import PortalChild
    from .staff_auth import get_portal_auth
    from .unit_visibility import child_effective_unit

    if get_portal_auth(request) == "admin":
        slug = (request.POST.get("unit") or request.GET.get("unit") or "").strip()
        unit = next((item for item in program_units() if item.slug == slug), None) if slug else None
        if not unit and child_id:
            child = (
                PortalChild.objects.select_related("family", "family__unit", "unit")
                .filter(pk=child_id, is_active=True)
                .first()
            )
            unit = child_effective_unit(child) if child else None
        return unit, get_active_program(unit) if unit else None
    unit = _staff_unit(request)
    return unit, get_active_program(unit) if unit else None


def _attendance_program_or_redirect(request, attendance_date, child_id=None):
    unit, program = _resolve_attendance_scope(request, child_id=child_id)
    if not unit or not program:
        messages.error(request, "No active program is set up for this unit yet.")
        return None, None, attendance_redirect(request, attendance_date)
    return unit, program, None


def _messages_context(area, page_title, request, **extra):
    thread_id = request.GET.get("thread")
    base = _staff_context(page_title, request=request) if area == "staff" else _portal_context("admin", page_title)
    base["portal_area"] = area
    staff_unit = None
    if area == "staff":
        from .staff_auth import resolve_staff_unit

        staff_unit = resolve_staff_unit(request)
    if portal_is_live():
        base.update(
            {
                "message_threads": get_message_threads_live(
                    unit=staff_unit,
                    for_admin=(area == "admin"),
                ),
                "active_thread": get_message_thread_live(
                    thread_id,
                    unit=staff_unit,
                    for_admin=(area == "admin"),
                ),
                "message_categories": MESSAGE_CATEGORIES,
                "messages_unread_count": count_messages_unread_live(
                    for_admin=(area == "admin"),
                    unit=staff_unit,
                ),
                "show_compose": request.GET.get("compose") == "1",
            }
        )
    else:
        base.update(
            {
                "message_threads": MESSAGE_THREADS,
                "active_thread": get_message_thread(thread_id),
                "message_categories": MESSAGE_CATEGORIES,
                "messages_unread_count": count_unread_messages(for_admin=(area == "admin")),
                "show_compose": request.GET.get("compose") == "1",
            }
        )
    base.update(extra)
    return base


def _support_context(area, page_title, request, preview_family=None, base_context=None, family=None, **extra):
    ticket_id = request.GET.get("ticket")
    if base_context is not None:
        base = dict(base_context)
        base["page_title"] = page_title
        base.setdefault("parent_page_slug", "support")
        base.update(extra)
    elif area == "parent":
        base = _parent_context(request, page_title, page_slug="support", **extra)
    elif area == "staff":
        base = _staff_context(page_title, **extra)
    else:
        base = _portal_context("admin", page_title, **extra)
    base["portal_area"] = area
    if portal_is_live():
        tickets = get_support_tickets_live(area, preview_family, family=family)
        active_ticket = get_support_ticket_live(
            ticket_id, area, preview_family, family=family
        )
        unread = count_support_unread_live(for_admin=(area == "admin"))
    else:
        tickets = get_support_tickets(area, preview_family)
        active_ticket = get_support_ticket(ticket_id, area, preview_family)
        unread = count_unread_support_tickets(for_admin=(area == "admin"))
    base.update(
        {
            "support_tickets": tickets,
            "active_ticket": active_ticket,
            "support_categories": SUPPORT_TICKET_CATEGORIES,
            "support_unread_count": unread,
            "show_new_ticket": request.GET.get("new") == "1",
        }
    )
    return base


@require_GET
def portal_home(request):
    from .staff_auth import portal_switch_flags

    return render(request, "core/portals.html", portal_switch_flags(request.user))


@require_GET
@parent_login_required
def parent_page(request, page):
    templates = {
        "dashboard": "portal/parent/dashboard.html",
        "profile": "portal/parent/profile.html",
        "applications": "portal/parent/applications.html",
        "application": "portal/parent/application_detail.html",
        "policies": "portal/parent/policies.html",
        "billing": "portal/parent/billing.html",
        "receipts": "portal/parent/receipts.html",
        "drop-in": "portal/parent/drop_in.html",
        "drop-off": "portal/parent/drop_off.html",
        "field-trips": "portal/parent/field_trips.html",
        "account": "portal/parent/account.html",
        "tax-statements": "portal/parent/tax_statements.html",
        "support": "portal/support/support.html",
        "contact-us": "portal/parent/contact.html",
        "emergency-contacts": "portal/parent/emergency_contacts.html",
        "help": "portal/parent/help.html",
    }
    template = templates.get(page)
    if not template:
        return render(request, "portal/404.html", status=404)

    from .parent_i18n import get_parent_language, page_title_for

    page_title = page_title_for(get_parent_language(request), page, page.replace("-", " ").title())
    context = _parent_context(request, page_title, page_slug=page)
    if page == "billing":
        context["billing"] = context["parent_preview"]["billing"]
        for payment in context["parent_preview"].get("stripe_reconciled") or []:
            messages.success(request, f"Payment recorded — receipt {payment.receipt_no}.")
    if page == "profile":
        context["profile"] = context["parent_preview"]["profile"]
    if page == "dashboard":
        context["dashboard"] = context["parent_preview"]["dashboard"]
        account = get_parent_account(request.user) if request.user.is_authenticated else None
        if account and _parent_live_mode(request):
            from .field_trip_services import pending_field_trip_count

            context["pending_field_trips"] = pending_field_trip_count(account.family)
    if page == "field-trips":
        account = get_parent_account(request.user) if request.user.is_authenticated else None
        if account and _parent_live_mode(request):
            from .field_trip_services import get_family_field_trips

            context["field_trips"] = get_family_field_trips(account.family)
        else:
            context["field_trips"] = []
    if page == "drop-off":
        from datetime import date as date_cls

        from .drop_off_services import family_has_drop_off, parent_drop_off_page

        account = get_parent_account(request.user) if request.user.is_authenticated else None
        if not context.get("show_drop_off_tab"):
            return render(request, "portal/404.html", status=404)
        selected = None
        raw_date = request.GET.get("date")
        if raw_date:
            try:
                selected = date.fromisoformat(raw_date)
            except ValueError:
                selected = None
        if account and _parent_live_mode(request):
            context["drop_off"] = parent_drop_off_page(account.family, selected)
        else:
            context["drop_off"] = {
                "enabled": True,
                "children": [{"id": 0, "name": "Sample child", "school": "School 18"}],
                "settings": {
                    "cutoff_display": "10:00 AM",
                    "book_ahead_days": 14,
                    "booking_open": True,
                    "parent_note": "Book a day we have a spot, then pay the drop-off rate.",
                },
                "care_date": (selected or date_cls.today()).isoformat(),
                "min_date": date_cls.today().isoformat(),
                "max_date": date_cls.today().isoformat(),
                "slots": [],
                "window_error": "",
                "bookings": [],
                "has_paid": False,
            }
    if page == "applications":
        account = get_parent_account(request.user) if request.user.is_authenticated else None
        if account:
            context["parent_applications"] = parent_application_list_items(account.family)
        elif _portal_data_live() and not portal_preview_mode():
            context["parent_applications"] = []
        else:
            context["parent_applications"] = [
                {
                    "reference": "demo-jordan",
                    "child_name": "Jordan Jacobs",
                    "program": "After-school",
                    "location": "School 18",
                    "submitted": "Sep 8, 2026",
                    "status": "Under review",
                    "status_slug": "under-review",
                    "demo": True,
                },
                {
                    "reference": "demo-maya",
                    "child_name": "Maya Jacobs",
                    "program": "After-school",
                    "location": "School 18",
                    "submitted": "Sep 1, 2026",
                    "status": "Enrolled",
                    "status_slug": "enrolled",
                    "demo": True,
                },
            ]
    if page == "application":
        account = get_parent_account(request.user) if request.user.is_authenticated else None
        app_ref = request.GET.get("ref")
        application = None
        if account and app_ref:
            from enrollment.models import EnrollmentApplication

            app = (
                EnrollmentApplication.objects.filter(
                    portal_family=account.family,
                    reference=app_ref,
                )
                .prefetch_related("policy_signatures", "emergency_contacts")
                .first()
            )
            if app:
                application = _application_with_policy_print_urls(
                    application_to_portal_dict(app),
                    "portal_parent_application_policy_print",
                    query={"ref": app_ref},
                )
        if not application and portal_preview_mode():
            application = _application_with_policy_print_urls(
                enrich_demo_application(SAMPLE_APPLICATION),
                "portal_parent_application_policy_print",
                query={"ref": "demo"},
            )
        if not application:
            return render(request, "portal/404.html", status=404)
        context["application"] = application
    if page == "policies":
        policy_data = context["policy_data"]
        context["policies_signed_count"] = policy_data["signed_count"]
        context["policies_total"] = policy_data["total_count"]
    if page == "tax-statements":
        account = get_parent_account(request.user) if request.user.is_authenticated else None
        context["tax_settings"] = TAX_STATEMENT_SETTINGS
        if _parent_live_mode(request) and account:
            context["tax_eligibility"] = get_tax_eligibility_live(account.family)
        else:
            preview_key = _parent_preview_key(request)
            context["tax_eligibility"] = TAX_STATEMENT_ELIGIBILITY.get(preview_key, {})
    if page == "support":
        family_slug = None
        family_obj = None
        if _parent_live_mode(request):
            account = get_parent_account(request.user)
            if account:
                family_obj = account.family
                family_slug = family_obj.slug
        if not family_slug:
            preview_key = _parent_preview_key(request)
            family_slug = PREVIEW_FAMILY_SLUG.get(preview_key, "jacobs")
        context = _support_context(
            "parent",
            "Support",
            request,
            preview_family=family_slug,
            family=family_obj,
            base_context=context,
        )
    if page == "contact-us":
        account = get_parent_account(request.user) if request.user.is_authenticated else None
        context.update(_parent_contact_page_extras(request, account))
    if page == "emergency-contacts":
        context.update(_parent_emergency_contacts_extras(request, context))
    family = None
    account = get_parent_account(request.user) if request.user.is_authenticated else None
    if account:
        family = account.family
    context = _attach_parent_ui(request, context, family=family)
    return render(request, template, context)


@require_POST
def parent_set_language(request):
    from django.utils.http import url_has_allowed_host_and_scheme

    from .parent_i18n import language_cookie_kwargs, set_parent_language

    lang = set_parent_language(request, request.POST.get("lang"))
    next_url = request.POST.get("next") or ""
    if not url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        next_url = reverse("portal_parent_page", kwargs={"page": "dashboard"})
    response = redirect(next_url)
    response.set_cookie(**language_cookie_kwargs(lang))
    return response


@require_GET
def parent_web_manifest(request):
    """Installable Home Screen app. Same name/icons for a later Capacitor wrap."""
    from django.templatetags.static import static

    payload = {
        "id": "/portal/parent/dashboard/",
        "name": "YEA Parent Portal",
        "short_name": "YEA Parent",
        "description": "Pay your balance, view receipts, update emergency contacts, and get help.",
        "start_url": reverse("portal_parent_page", kwargs={"page": "dashboard"}),
        "scope": "/portal/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#ffffff",
        "theme_color": "#1565c0",
        "lang": "en",
        "icons": [
            {
                "src": static("images/pwa/yea-parent-192.png"),
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any",
            },
            {
                "src": static("images/pwa/yea-parent-512.png"),
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any",
            },
            {
                "src": static("images/pwa/yea-parent-512-maskable.png"),
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "maskable",
            },
        ],
    }
    return JsonResponse(payload, content_type="application/manifest+json")


@require_GET
def parent_service_worker(request):
    path = settings.BASE_DIR / "static" / "js" / "yea-parent-sw.js"
    body = path.read_text(encoding="utf-8")
    response = HttpResponse(body, content_type="application/javascript; charset=utf-8")
    response["Service-Worker-Allowed"] = "/portal/"
    response["Cache-Control"] = "no-cache"
    return response


@require_POST
@parent_login_required
def parent_contact_submit(request):
    from core.email_service import send_site_email
    from core.spam_protection import is_honeypot_triggered

    from .forms import ParentContactForm
    from .parent_i18n import get_parent_language

    account = get_parent_account(request.user) if request.user.is_authenticated else None
    form = _parent_contact_form(request.POST, account=account, lang=get_parent_language(request))
    if not form.is_valid():
        context = _parent_context(request, "Contact us", page_slug="contact-us")
        context.update(
            {
                "contact_form": form,
                "contact_submitted": False,
                "parent_contact_email": PARENT_CONTACT_EMAIL,
            }
        )
        return render(request, "portal/parent/contact.html", context)

    if is_honeypot_triggered(form.cleaned_data):
        return redirect(f"{reverse('portal_parent_page', kwargs={'page': 'contact-us'})}?sent=1")

    name = form.cleaned_data["name"]
    email = form.cleaned_data["email"]
    topic_label = form.cleaned_data.get("topic")
    topic_display = dict(ParentContactForm.TOPIC_CHOICES).get(topic_label, topic_label)
    family_name = account.family.name if account and account.family else ""
    body = (
        f"Name: {name}\n"
        f"Email: {email}\n"
        f"Family: {family_name or '—'}\n"
        f"Topic: {topic_display}\n\n"
        f"Message:\n{form.cleaned_data['message']}\n"
    )
    sent = send_site_email(
        subject=f"[YEA Parent Portal] {topic_display} — {name}",
        message=body,
        recipient_list=[PARENT_CONTACT_EMAIL],
        reply_to=[email],
    )
    if not sent:
        messages.error(
            request,
            f"We could not send that message just now. Email {PARENT_CONTACT_EMAIL} directly, or try again in a few minutes.",
        )
        context = _parent_context(request, "Contact us", page_slug="contact-us")
        context.update(
            {
                "contact_form": form,
                "contact_submitted": False,
                "parent_contact_email": PARENT_CONTACT_EMAIL,
            }
        )
        return render(request, "portal/parent/contact.html", context)

    messages.success(request, "Thank you! Your message was sent to Jakera Jacobs.")
    return redirect(f"{reverse('portal_parent_page', kwargs={'page': 'contact-us'})}?sent=1")


@require_GET
@parent_login_required
def parent_payment(request):
    account = get_parent_account(request.user)
    preview_key = _parent_preview_key(request)
    if _parent_live_mode(request) and account:
        billing = get_parent_billing_for_request(account.family, preview_key)
        preview_key = preview_key_for_family(account.family)
    else:
        preview = PARENT_PAYMENT_PREVIEWS[preview_key]
        billing = preview["billing"]
    is_dropin = request.GET.get("source") == "dropin"
    if is_dropin:
        amount = request.GET.get("amount") or "35.00"
        program_label = request.GET.get("program_label") or "After-school drop-in"
        dropin_context = {
            "child": request.GET.get("child", ""),
            "program": program_label,
            "location": request.GET.get("location", "School 18"),
            "date": request.GET.get("date", ""),
            "fee": amount,
        }
        page_title = "Pay for drop-in"
    else:
        amount = request.GET.get("amount") or billing.get("balance_due") or billing["running_balance"]
        dropin_context = None
        page_title = "Pay or add credit"
    payment_totals = calculate_card_processing_fee(amount)
    return render(
        request,
        "portal/parent/payment.html",
        _parent_context(
            request,
            page_title,
            page_slug="billing",
            billing=billing,
            payment_amount=amount,
            payment_totals=payment_totals,
            stripe_fee=stripe_fee_display(),
            is_dropin_payment=is_dropin,
            dropin=dropin_context,
        ),
    )


@require_GET
@parent_login_required
def parent_payment_preview(request):
    account = get_parent_account(request.user)
    preview_key = _parent_preview_key(request)
    if _parent_live_mode(request) and account:
        billing = get_parent_billing_for_request(account.family, preview_key)
        preview_key = preview_key_for_family(account.family)
    else:
        billing = PARENT_PAYMENT_PREVIEWS[preview_key]["billing"]
    balance = float(billing.get("balance_due") or max(float(billing["running_balance"]), 0))
    is_dropin = request.GET.get("source") == "dropin"
    amount_raw = request.GET.get("amount", billing.get("balance_due") or billing["running_balance"])
    try:
        pay_amount = float(str(amount_raw).replace(",", ""))
    except (TypeError, ValueError):
        pay_amount = balance
    if pay_amount <= 0:
        if is_dropin:
            pay_amount = float(request.GET.get("amount") or 35)
        else:
            messages.error(request, "Enter an amount to pay or add as account credit.")
            return redirect("portal_parent_payment")
    credit_amount = 0.0 if is_dropin else max(0.0, round(pay_amount - balance, 2))
    payment_totals = calculate_card_processing_fee(str(pay_amount))
    method = request.GET.get("method", "Visa ending 4242")
    dropin_context = None
    if is_dropin:
        dropin_context = {
            "child": request.GET.get("child", ""),
            "program": request.GET.get("program_label") or request.GET.get("program", "After-school drop-in"),
            "location": request.GET.get("location", "School 18"),
            "date": request.GET.get("date", ""),
            "fee": f"{pay_amount:.2f}",
        }
    return render(
        request,
        "portal/parent/payment_preview.html",
        _parent_context(
            request,
            "Review drop-in payment" if is_dropin else "Review payment",
            page_slug="billing",
            billing=billing,
            payment_amount=f"{pay_amount:.2f}",
            credit_amount=f"{credit_amount:.2f}",
            payment_totals=payment_totals,
            stripe_fee=stripe_fee_display(),
            payment_method=method,
            is_dropin_payment=is_dropin,
            dropin=dropin_context,
        ),
    )


@require_GET
@parent_login_required
def parent_payment_complete(request):
    preview_key = _parent_preview_key(request)
    amount_raw = request.GET.get("amount", "0")
    method = request.GET.get("method", "Visa ending 4242")
    try:
        pay_amount = float(str(amount_raw).replace(",", ""))
    except (TypeError, ValueError):
        pay_amount = 0.0
    receipt = build_preview_payment_receipt(preview_key, pay_amount, method_label=method)
    return render(
        request,
        "portal/parent/receipts_print.html",
        _parent_context(
            request,
            "Payment receipt",
            page_slug="receipts",
            print_receipts=[receipt],
            print_receipt_ref=receipt["receipt_no"],
            payment_just_completed=True,
        ),
    )


@require_GET
@parent_login_required
def parent_payment_success(request):
    session_id = request.GET.get("session_id")
    payment = None
    account = get_parent_account(request.user)
    practice_payment_id = request.session.pop("practice_last_payment_id", None)
    if practice_payment_id and account:
        from .models import PortalPayment

        payment = PortalPayment.objects.filter(
            pk=practice_payment_id,
            family=account.family,
            status="paid",
        ).first()
    if stripe_configured():
        from .stripe_services import confirm_checkout_payment, reconcile_pending_stripe_payments_for_family

        if session_id:
            payment = confirm_checkout_payment(
                session_id,
                family=account.family if account else None,
                require_family=True,
            )
        if not payment and account:
            reconciled = reconcile_pending_stripe_payments_for_family(account.family)
            if reconciled:
                payment = reconciled[-1]
        if payment and account and payment.family_id != account.family_id:
            payment = None
    if not payment:
        messages.error(request, "We could not confirm your payment. Contact YEA if you were charged.")
        return redirect("portal_parent_page", page="billing")
    preview_key = _parent_preview_key(request)
    receipt = payment_to_receipt_dict(payment, preview_key)
    messages.success(request, f"Payment received — receipt {payment.receipt_no}.")
    return render(
        request,
        "portal/parent/receipts_print.html",
        _parent_context(
            request,
            "Payment receipt",
            page_slug="receipts",
            print_receipts=[receipt],
            print_receipt_ref=receipt["receipt_no"],
            payment_just_completed=True,
        ),
    )


@require_GET
@parent_login_required
def parent_application_print(request):
    account = get_parent_account(request.user) if request.user.is_authenticated else None
    app_ref = request.GET.get("ref")
    application = None
    if account and app_ref:
        from enrollment.models import EnrollmentApplication

        app = (
            EnrollmentApplication.objects.filter(
                portal_family=account.family,
                reference=app_ref,
            )
            .prefetch_related("policy_signatures", "emergency_contacts")
            .first()
        )
        if app:
            application = application_detail_dict(app)
    if not application and portal_preview_mode():
        application = enrich_demo_application(SAMPLE_APPLICATION)
    if not application:
        return render(request, "portal/404.html", status=404)
    return render(
        request,
        "portal/parent/application_print.html",
        _parent_context(
            request,
            "Application — print",
            page_slug="application",
            application=application,
        ),
    )


@require_GET
@parent_login_required
def parent_policies_print(request):
    account = get_parent_account(request.user)
    if _parent_live_mode(request) and account:
        policy_data = get_parent_policy_data_live(account.family)
    else:
        preview_key = _parent_preview_key(request)
        policy_data = _parent_policy_data(preview_key)
    return render(
        request,
        "portal/parent/policies_print.html",
        _parent_context(
            request,
            "Policies — print",
            page_slug="policies",
            print_policy_data=policy_data,
        ),
    )


def _attach_parent_policy_print_urls(policy_data):
    from enrollment.policy_display import attach_policy_print_urls

    for child in policy_data.get("children", []):
        attach_policy_print_urls(
            child["policies"],
            "portal_parent_policy_print",
            query={"child": child["child_name"]},
        )
    return policy_data


def _attach_family_policy_print_urls(policy_data, url_name, family_slug):
    from enrollment.policy_display import attach_policy_print_urls

    for child in policy_data.get("children", []):
        attach_policy_print_urls(
            child["policies"],
            url_name,
            query={"child": child["child_name"]},
            family_slug=family_slug,
        )
    return policy_data


def _application_with_policy_print_urls(application, url_name, **url_kwargs):
    from enrollment.policy_display import attach_policy_print_urls

    application = enrich_demo_application(application)
    policies = application.get("signed_policies", [])
    query = url_kwargs.pop("query", None)
    attach_policy_print_urls(policies, url_name, query=query, **url_kwargs)
    application["signed_policies"] = policies
    return application


def _policy_from_family_data(policy_data, child_name, policy_slug):
    for child in policy_data.get("children", []):
        if child_name and child["child_name"] != child_name:
            continue
        for policy in child["policies"]:
            if policy["slug"] == policy_slug:
                return child["child_name"], policy
    return None, None


def _render_single_policy_print(request, *, policy, child_name, family_name, breadcrumb, back_url, context_builder):
    return render(
        request,
        "portal/includes/single_policy_print_page.html",
        context_builder(
            request,
            policy["title"],
            breadcrumb=breadcrumb,
            back_url=back_url,
            child_name=child_name,
            family_name=family_name,
            policy=policy,
            policy_list=[policy],
        ),
    )


@require_GET
@parent_login_required
def parent_policy_print(request, policy_slug):
    child_name = request.GET.get("child", "").strip()
    account = get_parent_account(request.user)
    if _parent_live_mode(request) and account:
        policy_data = get_parent_policy_data_live(account.family)
    else:
        policy_data = _parent_policy_data(_parent_preview_key(request))
    if not policy_data:
        return render(request, "portal/404.html", status=404)
    child_name, policy = _policy_from_family_data(policy_data, child_name, policy_slug)
    if not policy:
        return render(request, "portal/404.html", status=404)
    pay_query = _parent_pay_query(request)
    return _render_single_policy_print(
        request,
        policy=policy,
        child_name=child_name,
        family_name=policy_data["family_name"],
        breadcrumb=f'<a href="{reverse("portal_parent_page", kwargs={"page": "policies"})}{pay_query}">Policies</a> / Print',
        back_url=f"{reverse('portal_parent_page', kwargs={'page': 'policies'})}{pay_query}",
        context_builder=lambda req, title, **kwargs: _parent_context(req, title, page_slug="policies", **kwargs),
    )


@require_GET
@parent_login_required
def parent_application_policy_print(request, policy_slug):
    app_ref = request.GET.get("ref", "").strip()
    account = get_parent_account(request.user)
    if account and app_ref:
        app = get_application_by_reference(app_ref)
        if app and app.portal_family_id == account.family_id:
            from enrollment.policy_display import get_application_policy

            policy = get_application_policy(app, policy_slug)
            if policy:
                pay_query = _parent_pay_query(request)
                app_url = f"{reverse('portal_parent_page', kwargs={'page': 'application'})}{append_query_params(pay_query, ref=app_ref)}"
                return _render_single_policy_print(
                    request,
                    policy=policy,
                    child_name=f"{app.student_first_name} {app.student_last_name}".strip(),
                    family_name=app.family_name,
                    breadcrumb=f'<a href="{app_url}">Application</a> / Print policy',
                    back_url=app_url,
                    context_builder=lambda req, title, **kwargs: _parent_context(req, title, page_slug="application", **kwargs),
                )
    return render(request, "portal/404.html", status=404)


@require_GET
@parent_login_required
def parent_receipts_print(request):
    account = get_parent_account(request.user)
    preview_key = _parent_preview_key(request)
    ref = request.GET.get("ref", "")
    if _parent_live_mode(request) and account:
        preview_key = preview_key_for_family(account.family)
        receipts = get_receipts_live(account.family)
        payments = account.family.payments.filter(status="paid").order_by("-paid_at")
        if ref:
            payments = payments.filter(receipt_no=ref)
            if not payments.exists():
                messages.error(request, "We could not find that receipt.")
                return redirect("portal_parent_page", page="receipts")
        print_receipts = [payment_to_receipt_dict(p, preview_key) for p in payments]
    else:
        receipts = PARENT_RECEIPTS.get(preview_key, [])
        if ref:
            receipts = [r for r in receipts if r.get("reference") == ref]
        print_receipts = [enrich_receipt_for_print(r, preview_key) for r in receipts]
    return render(
        request,
        "portal/parent/receipts_print.html",
        _parent_context(
            request,
            "Receipts — print",
            page_slug="receipts",
            print_receipts=print_receipts,
            print_receipt_ref=ref,
        ),
    )


@require_GET
@parent_login_required
def parent_tax_statement_print(request):
    account = get_parent_account(request.user)
    if not account:
        return render(request, "portal/404.html", status=404)
    eligibility = get_tax_eligibility_live(account.family)
    if not eligibility.get("eligible"):
        messages.error(request, eligibility.get("reason") or "Tax statement not available.")
        return redirect("portal_parent_page", page="tax-statements")
    statement = get_tax_statement_data(account.family)
    return render(
        request,
        "portal/parent/tax_statement_print.html",
        _parent_context(
            request,
            f"Tax statement {statement['tax_year']}",
            page_slug="tax-statements",
            tax_statement=statement,
        ),
    )


@staff_login_required
@require_GET
def staff_page(request, page):
    from .ai_assistant import AI_STAFF_PAGE_ALLOW, is_ai_assistant_user

    if is_ai_assistant_user(request.user) and page not in AI_STAFF_PAGE_ALLOW:
        return HttpResponseForbidden("This record is not available to the AI assistant.")
    templates = {
        "dashboard": "portal/staff/dashboard.html",
        "programs": "portal/staff/programs.html",
        "attendance": "portal/staff/attendance.html",
        "applications": "portal/staff/applications.html",
        "waitlist": "portal/staff/waitlist.html",
        "create-application": "portal/staff/create_application.html",
        "families": "portal/staff/families.html",
        "member-policies": "portal/staff/member_policies.html",
        "agency": "portal/staff/agency.html",
        "reports": "portal/staff/reports.html",
        "drop-off-pickup": "portal/staff/drop_off_pickup.html",
        "messages": "portal/messages/messages.html",
        "incidents": "portal/staff/incidents.html",
        "support": "portal/support/support.html",
        "emails-sent": "portal/staff/emails_sent.html",
        "member-billing": "portal/staff/member_billing.html",
    }
    if page == "activity":
        return HttpResponseForbidden("Activity is admin-only.")
    if page in ("agency", "member-billing"):
        from .staff_auth import staff_billing_forbidden

        blocked = staff_billing_forbidden(request)
        if blocked:
            return blocked
    template = templates.get(page)
    if not template:
        return render(request, "portal/404.html", status=404)

    context = _staff_context(
        page.replace("-", " ").title(),
        request=request,
        staff_page_slug="applications" if page == "create-application" else page,
        page_guide_key=page,
    )
    if page == "messages":
        context.update(_messages_context("staff", "Team messages", request))
    if page == "support":
        context.update(_support_context("staff", "Support", request))
    if page == "incidents":
        if context.get("portal_live"):
            unit = _staff_unit(request)
            context["incidents"] = get_incidents_live(unit)
            context["incident_children"] = get_incident_children_live(unit)
            context["viewing_incident"] = get_incident_live(request.GET.get("view"))
        else:
            context["incidents"] = INCIDENTS
            context["incident_children"] = get_incident_roster_children()
            context["viewing_incident"] = get_incident(request.GET.get("view"))
        context["incident_types"] = INCIDENT_TYPES
        context["incident_severity_options"] = INCIDENT_SEVERITY_OPTIONS
        context["show_log_incident"] = request.GET.get("log") == "1"
    if page == "families":
        from .family_list import demo_family_list_rows

        families_tab = "inactive" if request.GET.get("tab") == "inactive" else "active"
        context["families_tab"] = families_tab
        inactive = families_tab == "inactive"
        if portal_is_live():
            unit = _staff_unit(request)
            context["families"] = families_for_staff(unit, inactive=inactive) if unit else []
        else:
            context["families"] = [] if inactive else demo_family_list_rows("staff")
        context["family_count"] = len({row["slug"] for row in context["families"]})
    if page == "emails-sent":
        context["page_title"] = "Emails sent"
        _attach_email_ledger(
            context,
            request,
            area="staff",
            family_id=request.GET.get("family_id") or None,
            unit=_staff_unit(request),
            full=True,
        )
    if page == "member-policies":
        unit = _staff_unit(request)
        if unit and context.get("portal_live"):
            from .staff_services import get_member_summaries_for_unit

            context["member_summaries"] = get_member_summaries_for_unit(unit)
        elif context.get("portal_live"):
            context["member_summaries"] = []
        else:
            context["member_summaries"] = get_member_policy_summaries(FAMILIES)
        context["policies_per_child"] = POLICIES_PER_CHILD
    if page == "programs":
        unit = _staff_unit(request)
        if unit and context.get("portal_live"):
            from .staff_services import get_programs_for_unit

            context["programs"] = get_programs_for_unit(unit)
        elif context.get("portal_live"):
            context["programs"] = []
        else:
            context["programs"] = STAFF_PROGRAMS_SCHOOL_18
    if page == "attendance":
        if portal_is_live():
            context.update(_staff_attendance_context(request))
        else:
            attendance_date = get_attendance_date(request)
            context["attendance"] = ATTENDANCE_SESSION
            context["roster"] = ATTENDANCE_ROSTER
            context["attendance_live"] = False
            context["checkin_modes"] = CHECKIN_MODES
            context["medical_alert_types"] = MEDICAL_ALERT_TYPES
            context["show_checkin_panel"] = request.GET.get("checkin") == "1" and request.GET.get("bulk") != "1"
            context["show_bulk_checkin_panel"] = request.GET.get("checkin") == "1" and request.GET.get("bulk") == "1"
            context["show_checkout_panel"] = request.GET.get("checkout") == "1" and request.GET.get("bulk") != "1"
            context["show_bulk_checkout_panel"] = request.GET.get("checkout") == "1" and request.GET.get("bulk") == "1"
            context["attendance_heading"] = "Attendance"
            context["show_attendance_medical_link"] = True
            context.update(
                _attendance_page_links(
                    reverse("portal_staff_page", kwargs={"page": "attendance"}),
                    attendance_date,
                )
            )
    if page == "applications":
        context["applications_tab"] = "all"
        if portal_is_live():
            unit = _staff_unit(request)
            context["applications"] = applications_for_staff(unit) if unit else []
        else:
            context["applications"] = STAFF_APPLICATIONS
    if page == "waitlist":
        context["applications_tab"] = "waitlist"
        context["waitlist_next"] = request.get_full_path()
        if portal_is_live():
            unit = _staff_unit(request)
            context["applications"] = waitlist_for_staff(unit) if unit else []
        else:
            context["applications"] = _demo_waitlist_rows()
    if page == "agency":
        unit = _staff_unit(request)
        context["today"] = date.today().isoformat()
        if unit and _portal_data_live():
            from .agency_services import agency_page_data

            context["agency"] = agency_page_data(unit)
        else:
            context["agency"] = AGENCY_UNIT_DATA
            context["agency"]["agency_live"] = False
    if page == "reports":
        from .staff_auth import PAYMENT_REPORT_SLUGS

        reports = list(STAFF_REPORTS)
        if not context.get("can_see_billing"):
            reports = [row for row in reports if row.get("slug") not in PAYMENT_REPORT_SLUGS]
        context["reports"] = reports
    if page == "member-billing":
        if portal_is_live():
            unit = _staff_unit(request)
            context["families"] = families_for_staff(unit) if unit else []
        else:
            from .family_list import demo_family_list_rows

            context["families"] = demo_family_list_rows("staff")
        context["page_title"] = "Member billing"
    if page == "drop-off-pickup":
        from .drop_off_services import drop_off_member_rows, pickup_rows

        selected = None
        raw_date = request.GET.get("date")
        if raw_date:
            try:
                selected = date.fromisoformat(raw_date)
            except ValueError:
                selected = None
        care_date = selected or date.today()
        unit = _staff_unit(request)
        context["pickup_date"] = care_date.isoformat()
        context["pickup_rows"] = pickup_rows(unit=unit, care_date=care_date)
        context["drop_off_members"] = drop_off_member_rows(unit=unit)
        context["drop_off_scope"] = unit.name if unit else "Your unit"
    if page == "dashboard":
        unit = _staff_unit(request)
        program = get_active_program(unit) if unit else None
        if portal_is_live():
            from .staff_services import build_dashboard_live

            if unit:
                context.update(build_dashboard_live(unit, program))
            else:
                today = date.today()
                context["attendance"] = {
                    "date_display": today.strftime("%A, %B %d, %Y"),
                    "summary": {
                        "present": 0,
                        "not_arrived": 0,
                        "absent": 0,
                        "enrolled": 0,
                        "checked_out": 0,
                    },
                }
                context["application_count"] = 0
                context["alerts"] = []
        elif unit and program:
            from .staff_services import build_dashboard_live

            context.update(build_dashboard_live(unit, program))
        else:
            context["alerts"] = DASHBOARD_ALERTS
            context["attendance"] = ATTENDANCE_SESSION
            context["application_count"] = len(STAFF_APPLICATIONS)
        if context.get("portal_live"):
            context["messages_unread_count"] = count_messages_unread_live(for_admin=False)
        else:
            context["messages_unread_count"] = count_unread_messages(for_admin=False)
    if page == "create-application":
        unit = _staff_unit(request)
        program = get_active_program(unit) if unit else None
        context["active_program"] = program.name if program else ATTENDANCE_SESSION["program"]
        context["today"] = date.today().isoformat()
    return render(request, template, _restrict_ai_page_context(request, context))


@staff_login_required
@require_GET
def staff_incidents_print(request):
    incident_id = request.GET.get("incident")
    child_name = request.GET.get("child")
    live = _portal_data_live()
    if incident_id:
        incident = get_incident_live(incident_id) if live else get_incident(incident_id)
        if not incident:
            return render(request, "portal/404.html", status=404)
        incidents = [incident]
        print_scope = incident["child"]
        print_label = f"{incident['child']} — {incident['type']} · {incident['date']}"
    elif child_name:
        incidents = get_incidents_for_child_live(child_name) if live else get_incidents_for_child(child_name)
        print_scope = child_name
        print_label = f"{child_name} — incident history"
    else:
        incidents = get_incidents_live() if live else INCIDENTS
        print_scope = "School 18"
        print_label = "Incident & accident log — School 18"
    return render(
        request,
        "portal/staff/incidents_print.html",
        _staff_context(
            "Incident & accident log",
            incidents=incidents,
            print_scope=print_scope,
            print_label=print_label,
            print_single=bool(incident_id),
            print_child=child_name or "",
        ),
    )


@staff_login_required
@require_GET
def staff_family_policies(request, family_slug):
    from .staff_services import get_family_policies_for_staff

    policy_data = get_family_policies_for_staff(
        family_slug, family_id=_family_id_from_request(request) or None, unit=_staff_unit(request)
    )
    if not policy_data:
        return render(request, "portal/404.html", status=404)
    _attach_family_policy_print_urls(policy_data, "portal_staff_family_policy_print", family_slug)
    context = _staff_family_context(
        family_slug,
        f"{policy_data['family_name']} — signed policies",
        "policies",
        request=request,
        policy_data=policy_data,
    )
    if not context:
        return render(request, "portal/404.html", status=404)
    return render(request, "portal/staff/family_policies.html", context)


@staff_login_required
@require_GET
def staff_family_policy_print(request, family_slug, policy_slug):
    from .staff_services import get_family_policies_for_staff

    child_name = request.GET.get("child", "").strip()
    policy_data = get_family_policies_for_staff(
        family_slug, family_id=_family_id_from_request(request) or None, unit=_staff_unit(request)
    )
    if not policy_data:
        return render(request, "portal/404.html", status=404)
    child_name, policy = _policy_from_family_data(policy_data, child_name, policy_slug)
    if not policy:
        return render(request, "portal/404.html", status=404)
    back_url = reverse("portal_staff_family_policies", kwargs={"family_slug": family_slug})
    return _render_single_policy_print(
        request,
        policy=policy,
        child_name=child_name,
        family_name=policy_data["family_name"],
        breadcrumb=f'<a href="{back_url}">Signed policies</a> / Print',
        back_url=back_url,
        context_builder=lambda req, title, **kwargs: _staff_context(title, **kwargs),
    )


@staff_login_required
@require_GET
def staff_member_policies_print(request):
    from .staff_services import get_family_policies_for_staff, get_member_summaries_for_unit

    if portal_is_live():
        unit = _staff_unit(request)
        summaries = get_member_summaries_for_unit(unit) if unit else []
        families_data = []
        for summary in summaries:
            data = get_family_policies_for_staff(summary["slug"], unit=unit)
            if data:
                families_data.append(data)
        print_scope = unit.name if unit else "Your unit"
    else:
        families_data = []
        for summary in get_member_policy_summaries(FAMILIES):
            data = get_family_policies(summary["slug"])
            if data:
                families_data.append(data)
        print_scope = "School 18"
    return render(
        request,
        "portal/staff/member_policies_print.html",
        _staff_context(
            "Member policies — print all",
            families_data=families_data,
            print_scope=print_scope,
            policies_per_child=POLICIES_PER_CHILD,
        ),
    )


@staff_login_required
@require_GET
def staff_medical_report(request):
    from .ai_assistant import is_ai_assistant_user

    if is_ai_assistant_user(request.user):
        return HttpResponseForbidden("This record is not available to the AI assistant.")
    unit = _staff_unit(request) if _portal_data_live() else None
    if unit:
        from .staff_services import build_medical_report_rows, medical_report_meta

        report_rows = build_medical_report_rows(unit)
        report_meta = medical_report_meta(unit)
    else:
        report_rows = MEDICAL_REPORT_ROWS
        report_meta = MEDICAL_REPORT_META
    alert_count = sum(1 for row in report_rows if row["has_medical"])
    return render(
        request,
        "portal/staff/medical_report.html",
        _staff_context(
            "Medical report",
            report_meta=report_meta,
            report_rows=report_rows,
            medical_alert_types=MEDICAL_ALERT_TYPES,
            alert_count=alert_count,
            staff_page_slug="reports",
        ),
    )


@staff_login_required
@require_GET
def staff_school_bus_report(request):
    unit = _staff_unit(request) if _portal_data_live() else None
    if unit:
        from .staff_services import (
            build_school_bus_roster,
            filter_school_bus_roster,
            school_bus_report_meta,
            school_bus_roster_school_names,
        )

        all_sections = build_school_bus_roster(unit)
        report_meta = school_bus_report_meta(unit)
    else:
        from .demo_data import MEDICAL_REPORT_META, SCHOOL_BUS_ROSTER_SECTIONS
        from .staff_services import filter_school_bus_roster, school_bus_roster_school_names

        all_sections = SCHOOL_BUS_ROSTER_SECTIONS
        report_meta = MEDICAL_REPORT_META
    all_schools = school_bus_roster_school_names(all_sections)
    selected_schools = [name for name in request.GET.getlist("school") if str(name).strip()]
    selected_set = set(selected_schools) if selected_schools else set(all_schools)
    visible_sections = filter_school_bus_roster(all_sections, selected_schools)
    school_sections = all_sections
    total_children = sum(len(section["children"]) for section in visible_sections)
    return render(
        request,
        "portal/staff/school_bus_report.html",
        _staff_context(
            "School bus roster",
            report_meta=report_meta,
            school_sections=school_sections,
            all_schools=all_schools,
            selected_schools=selected_set,
            school_filter_active=bool(selected_schools),
            total_children=total_children,
            staff_page_slug="reports",
        ),
    )


def _weekly_attendance_filters(request):
    from .care_program import normalize_care_filter, truthy_query_flag

    care = normalize_care_filter(request.GET.get("care", ""))
    return {
        "q": request.GET.get("q", "").strip(),
        "unit": request.GET.get("unit", "").strip(),
        "program": request.GET.get("program", "").strip(),
        "care": "" if care == "all" else care,
        "school": request.GET.get("school", "").strip(),
        "date": request.GET.get("date", "").strip(),
        "status": request.GET.get("status", "").strip(),
        "parent_contact": "1" if truthy_query_flag(request.GET.get("parent_contact")) else "",
        "grades": [value.strip() for value in request.GET.getlist("grade") if value.strip()],
    }


def _attendance_print_stamp():
    return timezone.localtime().strftime("%b %d, %Y %I:%M %p").replace(" 0", " ")


def _attendance_sheet_allowed_units(request, *, admin=False):
    from .member_admin import is_placeholder_unit
    from .staff_auth import staff_accessible_units

    unit = _staff_unit(request) if _portal_data_live() else None
    if admin:
        return unit, []
    allowed_units = []
    if _portal_data_live() and getattr(request, "user", None) and request.user.is_authenticated:
        allowed_units = [item for item in staff_accessible_units(request.user) if not is_placeholder_unit(item)]
    elif unit:
        allowed_units = [unit]
    return unit, allowed_units


def _attendance_sheet_hub(request, *, admin=False):
    if admin:
        return {
            "hub_url": reverse("portal_admin_page", kwargs={"page": "reports"}),
            "hub_label": "Organization reports",
        }
    return {
        "hub_url": reverse("portal_staff_page", kwargs={"page": "reports"}),
        "hub_label": "Reports",
    }


def _attendance_sheet_page_extras(request, *, kind, admin=False):
    from .report_sheets import EXTRA_BLANK_ROWS
    from .staff_services import daily_attendance_report_data, weekly_attendance_report_data

    filters = _weekly_attendance_filters(request)
    blank = kind in ("weekly-blank", "daily-blank")
    if blank:
        filters = {**filters, "status": ""}
    unit, allowed_units = _attendance_sheet_allowed_units(request, admin=admin)
    live = _portal_data_live() if admin else bool(_portal_data_live() and unit)
    program = None if admin else (get_active_program(unit) if live and unit else None)
    hub = _attendance_sheet_hub(request, admin=admin)
    from .care_program import CARE_FILTER_CHOICES

    empty_options = {
        "grades": [],
        "schools": [],
        "programs": [],
        "units": [],
        "statuses": [],
        "care_choices": list(CARE_FILTER_CHOICES),
    }
    sheet_date = parse_sheet_date(filters.get("date"))
    base = {
        "report_filters": filters,
        "show_unit_filter": True,
        "unit_filter_allows_all": admin,
        "show_status_filter": not blank,
        "print_stamp": _attendance_print_stamp(),
        "extra_blank_rows": range(EXTRA_BLANK_ROWS),
        "attendance_sheet_kind": kind,
        **hub,
    }
    if kind in ("weekly", "weekly-blank"):
        if live or (admin and _portal_data_live()):
            weekly = weekly_attendance_report_data(
                unit, program, sheet_date, filters=filters, admin=admin, allowed_units=allowed_units
            )
            if not admin and weekly.get("selected_unit_slug"):
                filters["unit"] = weekly["selected_unit_slug"]
        else:
            from .report_sheets import week_day_columns, _weekday_monday

            monday = _weekday_monday(sheet_date)
            weekdays = [monday + timedelta(days=i) for i in range(5)]
            week_days = week_day_columns(weekdays)
            weekly = {
                "weekly_rows": [],
                "week_days": week_days,
                "week_range_display": f"{monday.strftime('%B %d')} – {weekdays[4].strftime('%B %d, %Y')}",
                "filter_options": empty_options,
                "sheet_date": sheet_date.isoformat(),
                "generated_date": date.today().strftime("%B %d, %Y"),
                "selected_grades": filters["grades"],
                "selected_unit_slug": filters.get("unit") or (unit.slug if unit else ""),
                "selected_unit_name": unit.name if unit else ("All units" if admin else ""),
                "unit_filter_allows_all": admin,
                "listed_count": 0,
                "program_name": ATTENDANCE_SESSION.get("program", ""),
                "unit_name": unit.name if unit else ATTENDANCE_SESSION.get("unit", ""),
            }
        count_label = "listed" if blank else "present"
        show_parent_contact = bool(weekly.get("show_parent_contact") or filters.get("parent_contact"))
        return {
            **base,
            "date_label": "Week of",
            "weekly_rows": weekly.get("weekly_rows") or [],
            "week_days": weekly.get("week_days") or [],
            "week_range_display": weekly.get("week_range_display") or "",
            "filter_options": weekly.get("filter_options") or empty_options,
            "sheet_date": weekly.get("sheet_date") or sheet_date.isoformat(),
            "generated_date": weekly.get("generated_date") or date.today().strftime("%B %d, %Y"),
            "selected_grades": weekly.get("selected_grades") or filters.get("grades") or [],
            "selected_unit_name": weekly.get("selected_unit_name") or (unit.name if unit else ""),
            "listed_count": weekly.get("listed_count") or len(weekly.get("weekly_rows") or []),
            "count_label": count_label,
            "program_name": weekly.get("program_name") or "",
            "unit_name": weekly.get("unit_name") or weekly.get("selected_unit_name") or "",
            "care_label": weekly.get("care_label") or "",
            "sheet_care": filters.get("care") or "",
            "can_mark_attendance": (not blank) and (live or (admin and _portal_data_live())),
            "attendance_mark_url": reverse("portal_staff_attendance_mark"),
            "show_parent_contact": show_parent_contact,
            "show_parent_contact_filter": True,
            "report_filters": filters,
            "page_guide_key": "weekly-attendance-blank" if blank else "weekly-attendance",
        }

    if live or (admin and _portal_data_live()):
        daily = daily_attendance_report_data(
            unit, program, sheet_date, filters=filters, admin=admin, allowed_units=allowed_units
        )
        if not admin and daily.get("selected_unit_slug"):
            filters["unit"] = daily["selected_unit_slug"]
    else:
        daily = {
            "daily_rows": [
                {
                    "child": row.get("child"),
                    "grade": row.get("grade", ""),
                    "check_in": row.get("check_in", ""),
                    "check_out": row.get("check_out", ""),
                    "method": row.get("method", ""),
                    "present": bool(row.get("check_in")),
                    "status": row.get("status", ""),
                }
                for row in ATTENDANCE_ROSTER
            ],
            "filter_options": empty_options,
            "sheet_date": sheet_date.isoformat(),
            "sheet_date_display": sheet_date.strftime("%A, %B %d, %Y"),
            "day_label": sheet_date.strftime("%A"),
            "day_date_short": sheet_date.strftime("%b %d"),
            "generated_date": date.today().strftime("%B %d, %Y"),
            "selected_grades": filters["grades"],
            "selected_unit_name": unit.name if unit else ATTENDANCE_SESSION.get("unit", ""),
            "listed_count": len(ATTENDANCE_ROSTER),
            "present_count": sum(1 for row in ATTENDANCE_ROSTER if row.get("check_in")),
            "program_name": ATTENDANCE_SESSION.get("program", ""),
            "unit_name": unit.name if unit else ATTENDANCE_SESSION.get("unit", ""),
        }
    count_label = "listed" if blank else "present"
    day_total = daily.get("listed_count") if blank else daily.get("present_count")
    return {
        **base,
        "date_label": "Date",
        "daily_rows": daily.get("daily_rows") or [],
        "roster": daily.get("daily_rows") or [],
        "filter_options": daily.get("filter_options") or empty_options,
        "sheet_date": daily.get("sheet_date") or sheet_date.isoformat(),
        "sheet_date_display": daily.get("sheet_date_display") or "",
        "day_label": daily.get("day_label") or "",
        "day_date_short": daily.get("day_date_short") or "",
        "generated_date": daily.get("generated_date") or date.today().strftime("%B %d, %Y"),
        "selected_grades": daily.get("selected_grades") or filters.get("grades") or [],
        "selected_unit_name": daily.get("selected_unit_name") or (unit.name if unit else ""),
        "listed_count": daily.get("listed_count") or 0,
        "present_count": daily.get("present_count") or 0,
        "day_total": day_total or 0,
        "count_label": count_label,
        "program_name": daily.get("program_name") or "",
        "unit_name": daily.get("unit_name") or daily.get("selected_unit_name") or "",
        "care_label": daily.get("care_label") or "",
        "sheet_care": filters.get("care") or "",
        "report_filters": filters,
        "page_guide_key": "daily-attendance-blank" if blank else "daily-attendance",
        "attendance": {
            "unit": daily.get("unit_name") or daily.get("selected_unit_name") or "",
            "program": daily.get("program_name") or "",
            "date_display": daily.get("sheet_date_display") or "",
        },
    }


@staff_login_required
@require_GET
def staff_attendance_report(request):
    extras = _attendance_sheet_page_extras(request, kind="daily", admin=False)
    return render(
        request,
        "portal/staff/attendance_report.html",
        _staff_context(
            "Daily attendance sheet",
            request=request,
            staff_page_slug="reports",
            **extras,
        ),
    )


def _sheet_present_label(care_label):
    label = (care_label or "").strip()
    if label == "Before-care":
        return "Before-care"
    return "After-care"


def _weekly_attendance_csv(weekly_rows, week_days, filename, present_label="Present"):
    import csv

    from django.http import HttpResponse

    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    writer = csv.writer(response)
    include_parent = any(
        row.get("parent_name") or row.get("parent_phone") or row.get("parent_email")
        for row in weekly_rows or []
    )
    headers = ["Child", "Family", "Grade", "Unit", "School"]
    if include_parent:
        headers.extend(["Parent", "Parent phone", "Parent email"])
    headers.extend(
        [
            f"{day['label']} {day['date_short']} ({day.get('present_count', 0)} present)"
            for day in week_days or []
        ]
    )
    headers.append("Total present")
    writer.writerow(headers)
    present_counts = [day.get("present_count", 0) for day in week_days or []]
    blank_parent = ["", "", ""] if include_parent else []
    writer.writerow(["Kids present", "", "", "", ""] + blank_parent + present_counts + [""])
    for row in weekly_rows or []:
        values = [row.get("child"), row.get("family"), row.get("grade"), row.get("unit"), row.get("school")]
        if include_parent:
            values.extend(
                [row.get("parent_name") or "", row.get("parent_phone") or "", row.get("parent_email") or ""]
            )
        values.extend([present_label if present else "" for present in row.get("days") or []])
        values.append(row.get("total", 0))
        writer.writerow(values)
    return response


@staff_login_required
@require_GET
def staff_weekly_attendance_report(request):
    extras = _attendance_sheet_page_extras(request, kind="weekly", admin=False)
    if request.GET.get("format") == "csv":
        return _weekly_attendance_csv(
            extras.get("weekly_rows") or [],
            extras.get("week_days") or [],
            "weekly-attendance.csv",
            present_label=_sheet_present_label(extras.get("care_label")),
        )
    return render(
        request,
        "portal/staff/weekly_attendance_report.html",
        _staff_context(
            "Weekly attendance summary",
            request=request,
            staff_page_slug="reports",
            **extras,
        ),
    )


def _report_sheet_sources(request=None):
    """Return (live, unit, program) for printable roster sheets."""
    if _portal_data_live():
        unit = _staff_unit(request)
        program = get_active_program(unit) if unit else None
        return True, unit, program
    return False, None, None


def _report_names(unit, program):
    unit_name = unit.name if unit else ATTENDANCE_SESSION["unit"]
    program_name = program.name if program else ATTENDANCE_SESSION["program"]
    return unit_name, program_name


@staff_login_required
@require_GET
def staff_attendance_blank_daily(request):
    extras = _attendance_sheet_page_extras(request, kind="daily-blank", admin=False)
    return render(
        request,
        "portal/staff/attendance_blank_daily.html",
        _staff_context(
            "Daily attendance — blank sheet",
            request=request,
            staff_page_slug="reports",
            **extras,
        ),
    )


@staff_login_required
@require_GET
def staff_attendance_blank_weekly(request):
    extras = _attendance_sheet_page_extras(request, kind="weekly-blank", admin=False)
    return render(
        request,
        "portal/staff/attendance_blank_weekly.html",
        _staff_context(
            "Weekly attendance — blank sheet",
            request=request,
            staff_page_slug="reports",
            **extras,
        ),
    )


@staff_login_required
@require_GET
def staff_signout_blank(request):
    from .care_program import normalize_care_filter
    from .staff_services import resolve_weekly_attendance_unit

    sheet_date = parse_sheet_date(request.GET.get("date"))
    live, header_unit, program = _report_sheet_sources(request)
    _, allowed_units = _attendance_sheet_allowed_units(request, admin=False)
    unit = resolve_weekly_attendance_unit(
        request.GET.get("unit", "").strip(),
        header_unit=header_unit,
        allowed_units=allowed_units,
    ) or header_unit
    if live and unit and (not program or program.unit_id != unit.pk):
        program = get_active_program(unit)
    unit_name, program_name = _report_names(unit, program)
    care = normalize_care_filter(request.GET.get("care", ""))
    extras = signout_blank_context(
        sheet_date,
        unit_name,
        program_name,
        live=live,
        unit=unit,
        program_obj=program,
        care=care,
    )
    extras["report_filters"] = {
        **(extras.get("report_filters") or {}),
        "unit": unit.slug if unit else "",
        "date": extras.get("sheet_date_value") or sheet_date.isoformat(),
    }
    extras["show_unit_filter"] = bool(allowed_units)
    extras["unit_filter_allows_all"] = False
    extras["filter_options"] = {
        "units": [(item.slug, item.name) for item in allowed_units],
        "care_choices": extras.get("care_choices") or [],
    }
    return render(
        request,
        "portal/staff/signout_blank.html",
        _staff_context(
            "Sign-out sheet — blank",
            request=request,
            staff_page_slug="reports",
            page_guide_key="signout-blank",
            hub_url=reverse("portal_staff_page", kwargs={"page": "reports"}),
            hub_label="Reports",
            **extras,
        ),
    )


@staff_login_required
@require_GET
def staff_application_blank(request):
    from .application_blank import blank_application_page_context

    extras = blank_application_page_context(admin=False)
    return render(
        request,
        "portal/staff/application_blank.html",
        _staff_context(
            "Application (blank)",
            request=request,
            staff_page_slug="reports",
            **extras,
        ),
    )


def _before_care_filters(request):
    return {
        "q": request.GET.get("q", "").strip(),
        "unit": request.GET.get("unit", "").strip(),
    }


def _before_care_csv(report_rows, filename):
    import csv

    from django.http import HttpResponse

    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    writer = csv.writer(response)
    writer.writerow(["Child", "Family", "Unit", "School", "Status"])
    for row in report_rows or []:
        writer.writerow(
            [row.get("child"), row.get("family"), row.get("unit"), row.get("school"), row.get("status")]
        )
    return response


@staff_login_required
@require_GET
def staff_before_care_report(request):
    from .care_program import before_care_roster_bundle

    unit = _staff_unit(request) if _portal_data_live() else None
    filters = _before_care_filters(request)
    if _portal_data_live() and unit:
        bundle = before_care_roster_bundle(filters=filters, unit=unit, admin=False)
    else:
        bundle = {
            "report_rows": [],
            "listed_count": 0,
            "generated_date": date.today().strftime("%B %d, %Y"),
            "selected_unit_name": unit.name if unit else "",
            "filter_options": {"units": []},
        }
    if request.GET.get("format") == "csv":
        return _before_care_csv(bundle["report_rows"], "before-care-roster.csv")
    return render(
        request,
        "portal/staff/before_care_report.html",
        _staff_context(
            "Before care",
            request=request,
            staff_page_slug="reports",
            page_guide_key="before-care",
            hub_url=reverse("portal_staff_page", kwargs={"page": "reports"}),
            hub_label="Reports",
            show_unit_filter=False,
            report_filters=filters,
            **bundle,
        ),
    )


@staff_login_required
@require_GET
def staff_agency_billing(request, family_slug):
    from .staff_auth import staff_billing_forbidden

    blocked = staff_billing_forbidden(request)
    if blocked:
        return blocked
    from .agency_services import get_agency_billing_live

    unit = _staff_unit(request)
    billing = get_agency_billing_live(family_slug, unit) if _portal_data_live() else AGENCY_BILLING.get(family_slug)
    if not billing:
        return render(request, "portal/404.html", status=404)
    return render(
        request,
        "portal/staff/agency_billing.html",
        _staff_context(
            f"{billing['child_name']} — 4Cs agency account",
            request=request,
            billing=billing,
            staff_page_slug="agency",
            page_guide_key="agency-billing",
        ),
    )


def _agency_member_redirect(area, family):
    if not family:
        if area == "admin":
            return reverse("portal_admin_page", kwargs={"page": "agencies"})
        return reverse("portal_staff_page", kwargs={"page": "agency"})
    if area == "admin":
        url = reverse("portal_admin_family_agency", kwargs={"family_slug": family.slug})
        return f"{url}?id={family.pk}"
    return reverse("portal_staff_family_agency", kwargs={"family_slug": family.slug})


def _render_agency_member_form(request, area, profile_id=None):
    from django.utils.dateparse import parse_date

    from .agency_services import agency_form_context, posted_weeks_from_form, save_agency_member
    from .models import PortalAgencyProfile, PortalChild, PortalFamily

    unit = None if area == "admin" else _staff_unit(request)
    profile = None
    child = None
    family = None
    create_new = request.POST.get("create_new") == "1" or request.GET.get("new") == "1"
    if profile_id:
        qs = PortalAgencyProfile.objects.select_related("child", "family", "agency", "unit")
        if unit:
            qs = qs.filter(unit=unit)
        profile = qs.filter(pk=profile_id).first()
        if not profile:
            return render(request, "portal/404.html", status=404)
        child = profile.child
        family = profile.family
        unit = unit or profile.unit
    else:
        child_id = request.POST.get("child_id") or request.GET.get("child_id")
        family_slug = request.POST.get("family_slug") or request.GET.get("family_slug")
        if child_id:
            child_qs = PortalChild.objects.select_related("family", "family__unit")
            if unit:
                child_qs = child_qs.filter(family__unit=unit)
            child = child_qs.filter(pk=child_id).first()
            if child:
                family = child.family
                unit = unit or family.unit
                if not create_new:
                    profile = PortalAgencyProfile.objects.filter(child=child).select_related(
                        "child", "family", "agency", "unit"
                    ).order_by("-auth_start", "-pk").first()
        elif family_slug:
            family_qs = PortalFamily.objects.filter(slug=family_slug)
            if unit:
                family_qs = family_qs.filter(unit=unit)
            family = family_qs.first()
            unit = unit or (family.unit if family else None)

    if request.method == "POST":
        if not _portal_data_live():
            messages.error(request, "This action is not available in design preview mode.")
            return redirect(_agency_member_redirect(area, family))
        try:
            saved = save_agency_member(
                unit,
                request.POST.get("family_slug", "").strip(),
                request.POST.get("child_name", ""),
                request.POST.get("agency_name", ""),
                auth_start=parse_date(request.POST.get("auth_start") or "") or None,
                auth_end=parse_date(request.POST.get("auth_end") or "") or None,
                daily_agency_rate=request.POST.get("daily_agency_rate", "0"),
                weekly_agency_rate=request.POST.get("weekly_agency_rate", "0"),
                weekly_agency_overridden=request.POST.get("weekly_agency_overridden") == "on",
                daily_copay=request.POST.get("daily_copay", "0"),
                weekly_copay=request.POST.get("weekly_copay", "0"),
                weekly_copay_overridden=request.POST.get("weekly_copay_overridden") == "on",
                posted_weeks=posted_weeks_from_form(request.POST),
                reset_week_rates=request.POST.get("reset_week_rates") == "on",
                child_id=request.POST.get("child_id") or None,
                grade=request.POST.get("grade", ""),
                auth_number=request.POST.get("auth_number", ""),
                program_label=request.POST.get("program", ""),
                notes=request.POST.get("notes", ""),
                profile=profile,
                create_new=create_new,
            )
            messages.success(request, f"Agency saved for {saved.child.name}. Parent copay weeks feed the billing plan; agency weeks stay on the 4Cs tab.")
            return redirect(_agency_member_redirect(area, saved.family))
        except ValueError as exc:
            messages.error(request, str(exc))

    extra = agency_form_context(
        profile=profile,
        child=child,
        family=family,
        unit=unit,
        data=request.POST or None,
        create_new=create_new,
    )
    if area == "admin":
        families = PortalFamily.objects.select_related("unit").order_by("name")
    else:
        families = PortalFamily.objects.filter(unit=unit).order_by("name") if unit else PortalFamily.objects.none()
    extra["family_options"] = [
        {
            "slug": row.slug,
            "name": row.name,
            "children": [{"id": kid.pk, "name": kid.name} for kid in row.children.filter(is_active=True)],
        }
        for row in families.prefetch_related("children")
    ]
    extra["week_preview_url"] = reverse("portal_agency_week_preview")
    extra["form_action"] = request.path
    extra["cancel_url"] = _agency_member_redirect(area, family)
    extra["editing"] = bool(profile) and not create_new
    extra["create_new"] = create_new
    title = "Edit agency" if extra["editing"] else "Add 4Cs contract"
    if extra["form"].get("child_name"):
        title = f"{title} — {extra['form']['child_name']}"
    if area == "admin":
        context = _portal_context(
            "admin",
            title,
            admin_page_slug="agencies",
            page_guide_key="agency",
            **extra,
        )
        return render(request, "portal/staff/agency_member_form.html", _finalize_admin_context(request, context))
    return render(
        request,
        "portal/staff/agency_member_form.html",
        _staff_context(title, request=request, staff_page_slug="agency", page_guide_key="agency", **extra),
    )


@staff_login_required
@require_http_methods(["GET", "POST"])
def staff_agency_member_add(request):
    return _render_agency_member_form(request, "staff")


@staff_login_required
@require_http_methods(["GET", "POST"])
def staff_agency_member_edit(request, profile_id):
    return _render_agency_member_form(request, "staff", profile_id=profile_id)


@admin_login_required
@require_http_methods(["GET", "POST"])
def admin_agency_member_add(request):
    return _render_agency_member_form(request, "admin")


@admin_login_required
@require_http_methods(["GET", "POST"])
def admin_agency_member_edit(request, profile_id):
    return _render_agency_member_form(request, "admin", profile_id=profile_id)


@require_GET
def agency_week_preview(request):
    from django.utils.dateparse import parse_date

    from .agency_weeks import parse_money, preview_weeks, weekly_from_daily
    from .staff_auth import is_admin_portal_authenticated, is_staff_portal_authenticated
    from .parent_auth import portal_preview_mode

    if not (portal_preview_mode() or is_staff_portal_authenticated(request) or is_admin_portal_authenticated(request)):
        return JsonResponse({"error": "Login required."}, status=403)
    start = parse_date(request.GET.get("start") or "")
    end = parse_date(request.GET.get("end") or "")
    daily_agency = parse_money(request.GET.get("daily_agency") or "0")
    daily_parent = parse_money(request.GET.get("daily_copay") or "0")
    weekly_agency = parse_money(request.GET.get("weekly_agency") or "0")
    weekly_parent = parse_money(request.GET.get("weekly_copay") or "0")
    if request.GET.get("agency_overridden") != "1" and daily_agency:
        weekly_agency = weekly_from_daily(daily_agency)
    if request.GET.get("parent_overridden") != "1" and daily_parent:
        weekly_parent = weekly_from_daily(daily_parent)
    weeks = preview_weeks(start, end, weekly_agency, weekly_parent) if start and end else []
    return JsonResponse(
        {
            "weeks": weeks,
            "weekly_agency": f"{weekly_agency:.2f}",
            "weekly_copay": f"{weekly_parent:.2f}",
        }
    )


@staff_login_required
@require_GET
def staff_family_billing(request, family_slug):
    from .staff_auth import staff_billing_forbidden

    blocked = staff_billing_forbidden(request)
    if blocked:
        return blocked
    bundle = _family_billing_bundle(request, "staff", family_slug)
    if not bundle:
        return render(request, "portal/404.html", status=404)
    context = _family_hub_context(
        request,
        "staff",
        family_slug,
        f"{bundle['billing']['family_name']} billing",
        "billing",
        **bundle,
    )
    if not context:
        return render(request, "portal/404.html", status=404)
    return render(request, "portal/staff/family_billing.html", context)


@require_GET
@admin_login_required
def admin_family_billing(request, family_slug):
    bundle = _family_billing_bundle(request, "admin", family_slug)
    if not bundle:
        return render(request, "portal/404.html", status=404)
    context = _family_hub_context(
        request,
        "admin",
        family_slug,
        f"{bundle['billing']['family_name']} account",
        "billing",
        **bundle,
    )
    if not context:
        return render(request, "portal/404.html", status=404)
    return render(request, "portal/staff/family_billing.html", context)


@require_GET
@admin_login_required
def admin_family_policies(request, family_slug):
    from .staff_services import get_family_policies_for_staff

    policy_data = get_family_policies_for_staff(family_slug, family_id=_family_id_from_request(request) or None)
    if not policy_data:
        return render(request, "portal/404.html", status=404)
    _attach_family_policy_print_urls(policy_data, "portal_admin_family_policy_print", family_slug)
    family_meta = next((f for f in ADMIN_MEMBER_FAMILIES if f["slug"] == family_slug), {})
    if _portal_families_live():
        from .member_admin import resolve_family

        live_family = resolve_family(family_slug=family_slug, family_id=_family_id_from_request(request) or None)
        if live_family:
            family_meta = {
                "id": live_family.pk,
                "slug": live_family.slug,
                "name": live_family.name,
                "unit": live_family.unit.name if live_family.unit_id else "",
            }
    return render(
        request,
        "portal/staff/family_policies.html",
        _finalize_admin_context(
            request,
            _portal_context(
                "admin",
                f"{policy_data['family_name']} — signed policies",
                admin_page_slug="member-policies",
                policy_data=policy_data,
                family_meta=family_meta,
                family_slug=family_slug,
                family_id=family_meta.get("id"),
                family_tab="policies",
                **_family_neighbor_nav(request, "admin", family_slug, "policies", family_meta.get("id")),
            ),
        ),
    )


@require_GET
@admin_login_required
def admin_family_applications(request, family_slug):
    return _render_family_applications(request, "admin", family_slug)


@require_GET
@admin_login_required
def admin_member_type_report(request):
    import csv

    from django.http import HttpResponse

    from .member_admin import member_reports

    rows = member_reports() if _portal_data_live() else []
    billing_filter = request.GET.get("billing", "").strip()
    plan_filter = request.GET.get("plan", "").strip()
    if billing_filter:
        rows = [row for row in rows if row["billing"].lower() == billing_filter.lower()]
    if plan_filter:
        rows = [row for row in rows if plan_filter.lower() in row["plan"].lower()]
    if request.GET.get("format") == "csv":
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="member-type-report.csv"'
        writer = csv.writer(response)
        writer.writerow(["Child", "Family", "Unit", "School", "Billing", "Payment plan", "Status"])
        for row in rows:
            writer.writerow([row["child"], row["family"], row["unit"], row["school"], row["billing"], row["plan"], row["status"]])
        return response
    billing_types = sorted({row["billing"] for row in member_reports()} if _portal_data_live() else {"4Cs", "Private pay", "Other"})
    plans = sorted({row["plan"] for row in member_reports()} if _portal_data_live() else {"Weekly", "Bi-Weekly", "Monthly"})
    return render(
        request,
        "portal/admin/member_type_report.html",
        _finalize_admin_context(
            request,
            _portal_context(
                "admin",
                "Member type & payment plan report",
                admin_page_slug="reports",
                member_rows=rows,
                billing_filter=billing_filter,
                plan_filter=plan_filter,
                billing_types=billing_types,
                payment_plans=plans,
            ),
        ),
    )


@require_GET
@admin_login_required
def admin_data_report(request, report_slug):
    import csv
    from urllib.parse import urlencode

    from django.http import HttpResponse

    from .admin_reports import ADMIN_DATA_REPORTS, build_admin_report
    from .ai_assistant import AI_ALLOWED_REPORT_SLUGS, is_ai_assistant_user

    if is_ai_assistant_user(request.user) and report_slug not in AI_ALLOWED_REPORT_SLUGS:
        return HttpResponseForbidden("This record is not available to the AI assistant.")
    if report_slug not in ADMIN_DATA_REPORTS:
        return render(request, "portal/404.html", status=404)
    filters = {key: request.GET.get(key, "").strip() for key in ("q", "school", "billing", "plan", "unit", "entry_type", "agency", "fund", "status", "start", "end", "grade", "program", "four_cs", "agency_status", "owes", "unfinished")}
    if report_slug == "balances" and "status" not in request.GET:
        filters["status"] = "Active"
    if report_slug == "member-information" and "status" not in request.GET:
        filters["_exclude_inactive"] = True
    report = build_admin_report(report_slug, filters) if _portal_data_live() else {
        **ADMIN_DATA_REPORTS[report_slug],
        "rows": [],
        "pending_rows": [],
        "waiting_for_card_rows": [],
        "remaining_rows": [],
        "payout_groups": [],
        "waiting_to_receive_total": "0.00",
        "waiting_for_card_total": "0.00",
        "show_unfinished_checkouts": False,
        "summary": "No live data in preview mode.",
        "units": [],
        "schools": [],
        "grades": [],
        "programs": [],
        "billing_types": [],
        "payment_plans": [],
        "entry_types": [],
        "agencies": [],
        "funds": [],
        "statuses": [],
        "status_choices": [],
        "four_cs_choices": [],
        "agency_status_choices": [],
        "layout": ADMIN_DATA_REPORTS[report_slug].get("layout") or "table",
    }
    if request.GET.get("format") == "csv":
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="{report["filename"]}"'
        writer = csv.writer(response)
        sectioned = report.get("layout") == "payout_sections"
        headers = [label for _key, label in report["columns"]]
        if sectioned:
            writer.writerow(["Section"] + headers)
            for row in report.get("rows", []):
                writer.writerow([row.get("section") or ""] + [cell["value"] for cell in row["display"]])
        else:
            writer.writerow(headers)
            for row in report.get("rows", []):
                writer.writerow([cell["value"] for cell in row["display"]])
        return response
    query = {key: value for key, value in filters.items() if value}
    if report_slug == "balances":
        query["status"] = filters.get("status") or ""
    query["format"] = "csv"
    return render(
        request,
        "portal/admin/data_report.html",
        _finalize_admin_context(
            request,
            _portal_context(
                "admin",
                report["title"],
                admin_page_slug="reports",
                page_guide_key=(
                    "member-information"
                    if report_slug == "member-information"
                    else "outstanding-balances"
                    if report_slug == "balances"
                    else "inactive-children"
                    if report_slug == "inactive-children"
                    else "data-report"
                ),
                report=report,
                filters=filters,
                csv_query=urlencode(query),
            ),
        ),
    )


@require_GET
@admin_login_required
def admin_family_policy_print(request, family_slug, policy_slug):
    from .staff_services import get_family_policies_for_staff

    child_name = request.GET.get("child", "").strip()
    policy_data = get_family_policies_for_staff(family_slug)
    if not policy_data:
        return render(request, "portal/404.html", status=404)
    child_name, policy = _policy_from_family_data(policy_data, child_name, policy_slug)
    if not policy:
        return render(request, "portal/404.html", status=404)
    back_url = reverse("portal_admin_family_policies", kwargs={"family_slug": family_slug})
    return _render_single_policy_print(
        request,
        policy=policy,
        child_name=child_name,
        family_name=policy_data["family_name"],
        breadcrumb=f'<a href="{back_url}">Signed policies</a> / Print',
        back_url=back_url,
        context_builder=lambda req, title, **kwargs: _finalize_admin_context(
            req,
            _portal_context("admin", title, admin_page_slug="member-policies", **kwargs),
        ),
    )


@staff_login_required
@require_GET
def staff_family_pickup(request, family_slug):
    profile = _staff_family_profile(family_slug, unit=_staff_unit(request))
    if not profile:
        return render(request, "portal/404.html", status=404)
    pickup_data = family_authorized_pickup(profile, family_slug=family_slug if _portal_families_live() else None)
    context = _staff_family_context(
        family_slug,
        f"{profile['family_name']} — Authorized pickup",
        "pickup",
        request=request,
        pickup_data=pickup_data,
    )
    return render(request, "portal/staff/family_pickup.html", context)


def _family_search_result_payload(area, row):
    child_name = row.get("child_name")
    return {
        "child_name": child_name if child_name and child_name != "—" else "",
        "family_name": row.get("name") or "",
        "unit": row.get("unit") or "",
        "url": _family_hub_url(
            area,
            "profile",
            row["slug"],
            row.get("id") if area == "admin" else None,
            child_id=row.get("child_id"),
            child_name=child_name if child_name and child_name != "—" else None,
        ),
    }


def _family_account_search_results(request, area):
    from .family_list import family_account_search_rows

    query = (request.GET.get("q") or "").strip()
    unit = None if area == "admin" else _staff_unit(request)
    rows = family_account_search_rows(
        _family_list_rows_for_neighbors(area, unit)
        + _family_list_rows_for_neighbors(area, unit, inactive=True),
        query,
    )
    return query, [_family_search_result_payload(area, row) for row in rows]


def _render_family_account_search(request, area):
    query, results = _family_account_search_results(request, area)
    wants_json = request.GET.get("format") == "json" or request.headers.get("X-Requested-With") == "XMLHttpRequest"
    if wants_json:
        return JsonResponse({"q": query, "results": results})
    if query and len(results) == 1:
        return redirect(results[0]["url"])
    page_title = "Find a child"
    extra = {
        "family_search_q": query,
        "family_search_results": results,
        "family_search_url": reverse(
            "portal_admin_family_search" if area == "admin" else "portal_staff_family_search"
        ),
        "staff_page_slug": "families",
        "admin_page_slug": "families",
    }
    if area == "admin":
        context = _finalize_admin_context(request, _portal_context("admin", page_title, **extra))
    else:
        context = _staff_context(page_title, request=request, **extra)
    return render(request, "portal/staff/family_search_results.html", context)


@staff_login_required
@require_GET
def staff_family_search(request):
    return _render_family_account_search(request, "staff")


@admin_login_required
@require_GET
def admin_family_search(request):
    return _render_family_account_search(request, "admin")


def _family_attendance_context(request, area, family_slug):
    from django.utils.dateparse import parse_date

    from .attendance_calendar import (
        attendance_child_switcher_items,
        attendance_children_for_account,
        child_attendance_month,
        merge_attendance_query,
        parse_calendar_month,
        pick_attendance_child,
    )
    from .member_admin import resolve_family

    context = _family_hub_context(request, area, family_slug, "Attendance", "attendance")
    if not context:
        return None
    unit = None if area == "admin" else _staff_unit(request)
    family = None
    if _portal_families_live():
        family = resolve_family(
            family_slug=family_slug,
            family_id=context.get("family_id") or _family_id_from_request(request),
            unit=unit,
        )
    requested_id = (request.GET.get("child_id") or "").strip()
    requested_name = (request.GET.get("child") or "").strip()
    requested_child = bool(requested_id or requested_name)
    siblings = (
        attendance_children_for_account(
            family,
            unit,
            include_child_id=requested_id,
            include_child_name=requested_name,
        )
        if family
        else []
    )
    child = pick_attendance_child(siblings, child_id=requested_id, child_name=requested_name) if siblings else None
    if family and requested_child and child is None:
        return None
    month_start = parse_calendar_month(request.GET.get("month"))
    selected_day = parse_date((request.GET.get("day") or "").strip() or "")
    if selected_day and selected_day.month != month_start.month:
        month_start = date(selected_day.year, selected_day.month, 1)
    calendar = child_attendance_month(child, month_start, selected_day=selected_day)
    base_query = context.get("family_account_query") or ""
    calendar["prev_query"] = merge_attendance_query(base_query, month=calendar["prev_month"], day=None)
    calendar["next_query"] = merge_attendance_query(base_query, month=calendar["next_month"], day=None)
    calendar["month_query"] = merge_attendance_query(base_query, month=calendar["month_value"], day=None)
    switcher = attendance_child_switcher_items(siblings, child, base_query, calendar["month_value"])
    context["attendance_calendar"] = calendar
    context["attendance_child"] = child
    context["attendance_children"] = switcher
    context["show_attendance_child_switcher"] = len(switcher) > 1
    context["page_title"] = (
        f"{child.name} — Attendance" if child else f"{context['profile']['family_name']} — Attendance"
    )
    return context


@staff_login_required
@require_GET
def staff_family_attendance(request, family_slug):
    context = _family_attendance_context(request, "staff", family_slug)
    if not context:
        return render(request, "portal/404.html", status=404)
    return render(request, "portal/staff/family_attendance.html", context)


@admin_login_required
@require_GET
def admin_family_attendance(request, family_slug):
    context = _family_attendance_context(request, "admin", family_slug)
    if not context:
        return render(request, "portal/404.html", status=404)
    return render(request, "portal/staff/family_attendance.html", context)


def _family_notes_context(request, area, family_slug):
    from .family_notes import notes_qs_for_family
    from .member_admin import resolve_family

    unit = None if area == "admin" else _staff_unit(request)
    context = _family_hub_context(request, area, family_slug, "Notes", "notes")
    if not context:
        return None
    family = None
    if _portal_families_live():
        family = resolve_family(
            family_slug=family_slug,
            family_id=context.get("family_id"),
            unit=unit,
        )
    notes = list(notes_qs_for_family(family, unit)) if family else []
    profile = context.get("profile") or {}
    note_children = [
        {"id": child.get("child_id"), "name": child.get("name")}
        for child in profile.get("children") or []
        if child.get("child_id")
    ]
    context.update(
        {
            "family_notes": notes,
            "note_children": note_children,
            "note_add_url": (
                "portal_admin_family_note_add" if area == "admin" else "portal_staff_family_note_add"
            ),
            "note_delete_url": (
                "portal_admin_family_note_delete"
                if area == "admin"
                else "portal_staff_family_note_delete"
            ),
        }
    )
    context["page_title"] = f"{profile.get('family_name') or family_slug} — Notes"
    return context


@staff_login_required
@require_GET
def staff_family_notes(request, family_slug):
    context = _family_notes_context(request, "staff", family_slug)
    if not context:
        return render(request, "portal/404.html", status=404)
    return render(request, "portal/staff/family_notes.html", context)


@admin_login_required
@require_GET
def admin_family_notes(request, family_slug):
    context = _family_notes_context(request, "admin", family_slug)
    if not context:
        return render(request, "portal/404.html", status=404)
    return render(request, "portal/staff/family_notes.html", context)


@staff_login_required
@require_GET
def staff_pickup_report(request):
    program = request.GET.get("program", "all")
    unit = _staff_unit(request) if _portal_data_live() else None
    if unit:
        from .staff_services import pickup_report_for_unit

        programs, rows = pickup_report_for_unit(unit, program_filter=program)
    else:
        programs = pickup_report_programs(FAMILIES, FAMILY_DETAILS)
        rows = pickup_report_data(FAMILIES, FAMILY_DETAILS, program_filter=program)
    return render(
        request,
        "portal/staff/pickup_report.html",
        _staff_context(
            "Authorized pickup report",
            report_rows=rows,
            report_programs=programs,
            selected_program=program,
            generated_date=date.today().strftime("%B %d, %Y"),
            staff_page_slug="reports",
        ),
    )


MEMBER_INFORMATION_FILTER_KEYS = (
    "q",
    "school",
    "grade",
    "unit",
    "program",
    "billing",
    "plan",
    "four_cs",
    "agency_status",
    "status",
)


def _member_information_filters(request):
    filters = {key: request.GET.get(key, "").strip() for key in MEMBER_INFORMATION_FILTER_KEYS}
    if "status" not in request.GET:
        filters["_exclude_inactive"] = True
    return filters


def _member_information_csv(report_rows, filename):
    import csv

    from django.http import HttpResponse

    from .member_report import PRINT_COLUMNS

    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    writer = csv.writer(response)
    writer.writerow([label for _key, label in PRINT_COLUMNS])
    for row in report_rows:
        writer.writerow([row.get(key, "") for key, _label in PRINT_COLUMNS])
    return response


def _emergency_contact_filters(request):
    return {
        "unit": request.GET.get("unit", "").strip(),
        "program": request.GET.get("program", "").strip(),
        "school": request.GET.get("school", "").strip(),
        "family": request.GET.get("family", "").strip(),
        "child": request.GET.get("child", "").strip(),
        "grade": request.GET.get("grade", "").strip(),
        "q": request.GET.get("q", "").strip(),
        "authorized": request.GET.get("authorized", "").strip(),
        "missing": request.GET.get("missing", "").strip(),
    }


def _emergency_contact_report_bundle(unit=None, filters=None, *, admin=False):
    from .staff_services import emergency_contact_report_for_unit, emergency_contact_report_for_units

    filters = dict(filters or {})
    if not admin:
        filters["unit"] = ""
    if _portal_data_live():
        if admin:
            all_rows = emergency_contact_report_for_units()
        else:
            all_rows = emergency_contact_report_for_unit(unit)
    else:
        all_rows = emergency_contact_report_data(FAMILIES, FAMILY_DETAILS)
    full_options = emergency_contact_report_options(all_rows)
    scoped = (
        filter_emergency_contact_rows(all_rows, {"unit": filters.get("unit")})
        if admin and filters.get("unit")
        else all_rows
    )
    options = emergency_contact_report_options(scoped)
    if admin:
        options["units"] = full_options["units"]
    rows = filter_emergency_contact_rows(all_rows, filters)
    missing_children = {row["child"] for row in scoped if not row.get("has_contact")}
    return {
        "report_rows": rows,
        "filter_options": options,
        "missing_count": len(missing_children),
        "generated_date": date.today().strftime("%B %d, %Y"),
    }


@staff_login_required
@require_GET
def staff_member_information_report(request):
    from .member_report import member_information_report_bundle

    unit = _staff_unit(request) if _portal_data_live() else None
    filters = _member_information_filters(request)
    if _portal_data_live() and unit:
        bundle = member_information_report_bundle(filters=filters, unit=unit, admin=False)
    else:
        bundle = {
            "report_rows": [],
            "filter_options": {
                "schools": [],
                "grades": [],
                "programs": [],
                "billing_types": [],
                "payment_plans": [],
                "statuses": [],
                "units": [],
            },
            "generated_date": date.today().strftime("%B %d, %Y"),
        }
    if request.GET.get("format") == "csv":
        return _member_information_csv(bundle["report_rows"], "member-information.csv")
    return render(
        request,
        "portal/staff/member_information_report.html",
        _staff_context(
            "Member information",
            request=request,
            staff_page_slug="reports",
            page_guide_key="member-information",
            hub_url=reverse("portal_staff_page", kwargs={"page": "reports"}),
            hub_label="Reports",
            show_unit_filter=False,
            report_filters=filters,
            **bundle,
        ),
    )


@staff_login_required
@require_GET
def staff_attendance_grade_report(request):
    target = reverse("portal_staff_weekly_attendance_report")
    query = request.GET.urlencode()
    return redirect(f"{target}?{query}" if query else target)


@staff_login_required
@require_GET
def staff_emergency_contact_report(request):
    unit = _staff_unit(request) if _portal_data_live() else None
    filters = _emergency_contact_filters(request)
    bundle = _emergency_contact_report_bundle(unit=unit, filters=filters, admin=False)
    return render(
        request,
        "portal/staff/emergency_contact_report.html",
        _staff_context(
            "Emergency contact list",
            request=request,
            staff_page_slug="reports",
            page_guide_key="emergency-contacts",
            hub_url=reverse("portal_staff_page", kwargs={"page": "reports"}),
            hub_label="Reports",
            show_unit_filter=False,
            report_filters=filters,
            **bundle,
        ),
    )


def _owed_weeks_filters(request):
    return {
        "q": (request.GET.get("q") or "").strip(),
        "unit": (request.GET.get("unit") or "").strip(),
        "program": (request.GET.get("program") or "").strip(),
    }


FOUR_CS_PAYOUT_FILTER_KEYS = (
    "q",
    "unit",
    "status",
    "school",
    "grade",
    "program",
    "copay_cadence",
    "agency_cadence",
    "scholarship",
    "scholarship_fund",
    "agency",
    "agency_status",
)


def _four_cs_payout_filters(request):
    filters = {key: request.GET.get(key, "").strip() for key in FOUR_CS_PAYOUT_FILTER_KEYS}
    if "status" not in request.GET:
        filters["status"] = "Active"
    return filters


def _empty_four_cs_payout_bundle(summary):
    return {
        "report_rows": [],
        "filter_options": {
            "schools": [],
            "grades": [],
            "programs": [],
            "statuses": ["Active"],
            "agencies": [],
            "units": [],
            "scholarship_funds": [],
            "cadence_choices": (("weekly", "Weekly"), ("biweekly", "Bi-weekly"), ("monthly", "Monthly")),
            "scholarship_choices": (("yes", "Yes"), ("no", "No")),
            "agency_status_choices": (("yes", "Agency on file"), ("waiting", "Waiting for agency")),
        },
        "totals": {
            "member_count": 0,
            "copay_weekly_plans": "0.00",
            "copay_biweekly_plans": "0.00",
            "copay_monthly_plans": "0.00",
            "weekly_copay_all": "0.00",
            "agency_weekly_plans": "0.00",
            "agency_biweekly_plans": "0.00",
            "agency_monthly_plans": "0.00",
            "weekly_agency_all": "0.00",
            "copay_before_all": "0.00",
            "copay_cycle_all": "0.00",
            "agency_cycle_all": "0.00",
            "weekly_count": 0,
            "biweekly_count": 0,
            "monthly_count": 0,
        },
        "summary": summary,
        "columns": [],
    }


@staff_login_required
@require_GET
def staff_owed_weeks_report(request):
    from .owed_weeks import owed_weeks_csv_response, owed_weeks_report
    from .staff_auth import staff_billing_forbidden

    blocked = staff_billing_forbidden(request)
    if blocked:
        return blocked
    unit = _staff_unit(request) if _portal_data_live() else None
    filters = _owed_weeks_filters(request)
    report = owed_weeks_report(filters, unit=unit, admin=False) if unit else {
        "rows": [],
        "programs": [],
        "units": [],
        "summary": "Choose a unit to see who still owes.",
        "late_fee_amount": "15.00",
        "outstanding": "0.00",
    }
    if request.GET.get("format") == "csv":
        return owed_weeks_csv_response(report)
    return render(
        request,
        "portal/admin/owed_weeks_report.html",
        _staff_context(
            "Who still owes — by week",
            request=request,
            staff_page_slug="reports",
            page_guide_key="owed-weeks",
            hub_url=reverse("portal_staff_page", kwargs={"page": "reports"}),
            hub_label="Reports",
            show_unit_filter=False,
            report_filters=filters,
            report=report,
        ),
    )


@staff_login_required
@require_GET
def staff_four_cs_payout_report(request):
    from .four_cs_report import four_cs_payout_csv_response, four_cs_payout_report_bundle
    from .staff_auth import staff_billing_forbidden

    blocked = staff_billing_forbidden(request)
    if blocked:
        return blocked
    unit = _staff_unit(request) if _portal_data_live() else None
    filters = _four_cs_payout_filters(request)
    if _portal_data_live() and unit:
        bundle = four_cs_payout_report_bundle(filters=filters, unit=unit, admin=False)
    else:
        bundle = _empty_four_cs_payout_bundle("Choose a unit to see 4Cs expected amounts.")
    if request.GET.get("format") == "csv":
        return four_cs_payout_csv_response(bundle)
    return render(
        request,
        "portal/staff/four_cs_payout_report.html",
        _staff_context(
            "4Cs expected amounts",
            request=request,
            staff_page_slug="reports",
            page_guide_key="four-cs-payout",
            hub_url=reverse("portal_staff_page", kwargs={"page": "reports"}),
            hub_label="Reports",
            show_unit_filter=False,
            report_filters=filters,
            **bundle,
        ),
    )


@staff_login_required
@require_GET
def staff_inactive_children_report(request):
    import csv
    from urllib.parse import urlencode

    from django.http import HttpResponse

    from .admin_reports import ADMIN_DATA_REPORTS, build_admin_report
    from .staff_auth import staff_billing_forbidden

    blocked = staff_billing_forbidden(request)
    if blocked:
        return blocked
    spec = ADMIN_DATA_REPORTS["inactive-children"]
    unit = _staff_unit(request) if _portal_data_live() else None
    filters = {key: request.GET.get(key, "").strip() for key in ("q", "owes")}
    if _portal_data_live() and unit:
        report = build_admin_report("inactive-children", {**filters, "unit": unit.slug})
    else:
        report = {
            **spec,
            "rows": [],
            "summary": "Choose a unit to see inactive children.",
            "outstanding": "0.00",
            "units": [],
            "statuses": [],
            "layout": spec.get("layout") or "table",
            "child_link": "profile",
        }
    report = {**report, "filters": ("q", "owes")}
    if request.GET.get("format") == "csv":
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="{report["filename"]}"'
        writer = csv.writer(response)
        writer.writerow([label for _key, label in report["columns"]])
        for row in report.get("rows", []):
            writer.writerow([cell["value"] for cell in row["display"]])
        return response
    query = {key: value for key, value in filters.items() if value}
    query["format"] = "csv"
    return render(
        request,
        "portal/admin/data_report.html",
        _staff_context(
            report["title"],
            request=request,
            staff_page_slug="reports",
            page_guide_key="inactive-children",
            hub_url=reverse("portal_staff_page", kwargs={"page": "reports"}),
            hub_label="Reports",
            report=report,
            filters=filters,
            csv_query=urlencode(query),
        ),
    )


@staff_login_required
@require_GET
def staff_family_detail(request, family_slug):
    from .ai_assistant import is_ai_assistant_user

    if is_ai_assistant_user(request.user):
        return HttpResponseForbidden("This record is not available to the AI assistant.")
    unit = _staff_unit(request)
    profile = _staff_family_profile(family_slug, unit=unit)
    if not profile:
        return render(request, "portal/404.html", status=404)
    context = _staff_family_context(
        family_slug,
        f"{profile['family_name']} family",
        "profile",
        request=request,
        unit=unit,
        medical_alert_types=MEDICAL_ALERT_TYPES,
    )
    return render(request, "portal/staff/family_detail.html", context)


@staff_login_required
@require_GET
def staff_family_email(request, family_slug):
    unit = _staff_unit(request)
    profile = _staff_family_profile(family_slug, unit=unit)
    if not profile:
        return render(request, "portal/404.html", status=404)
    context = _staff_family_context(
        family_slug,
        f"{profile['family_name']} — email parent",
        "email",
        request=request,
        unit=unit,
        email_send_url="portal_staff_family_email_send",
    )
    return render(request, "portal/staff/family_email.html", context)


@require_GET
@admin_login_required
def admin_family_email(request, family_slug):
    context = _family_hub_context(
        request,
        "admin",
        family_slug,
        "Email parent",
        "email",
    )
    if not context:
        return render(request, "portal/404.html", status=404)
    context["page_title"] = f"{context['profile']['family_name']} — email parent"
    return render(request, "portal/staff/family_email.html", context)


@require_GET
@admin_login_required
def admin_family_detail(request, family_slug):
    from .ai_assistant import is_ai_assistant_user

    if is_ai_assistant_user(request.user):
        return HttpResponseForbidden("This record is not available to the AI assistant.")
    context = _family_hub_context(
        request,
        "admin",
        family_slug,
        "Family account",
        "profile",
    )
    if not context:
        return render(request, "portal/404.html", status=404)
    context["page_title"] = f"Family account — {context['profile']['family_name']}"
    return render(request, "portal/staff/family_detail.html", context)


@require_GET
@admin_login_required
def admin_family_pickup(request, family_slug):
    context = _family_hub_context(request, "admin", family_slug, "Authorized pickup", "pickup")
    if not context:
        return render(request, "portal/404.html", status=404)
    context["pickup_data"] = family_authorized_pickup(
        context["profile"],
        family_slug=family_slug if _portal_families_live() else None,
    )
    return render(request, "portal/staff/family_pickup.html", context)


@require_GET
@admin_login_required
def admin_family_incidents(request, family_slug):
    context = _family_hub_context(request, "admin", family_slug, "Incidents", "incidents")
    if not context:
        return render(request, "portal/404.html", status=404)
    if _portal_data_live():
        family_incidents = get_incidents_for_family_live(family_slug)
        incidents_by_child = get_incidents_by_child_for_family_live(family_slug)
    else:
        family_incidents = get_incidents_for_family(family_slug)
        incidents_by_child = get_incidents_by_child_for_family(family_slug)
    context["family_incidents"] = family_incidents
    context["incident_print_children"] = [
        {"child": name, "count": len(incs)} for name, incs in incidents_by_child.items() if incs
    ]
    return render(request, "portal/staff/family_incidents.html", context)


def _render_family_plans(request, area, family_slug):
    bundle = _family_billing_bundle(request, area, family_slug)
    if not bundle:
        return render(request, "portal/404.html", status=404)
    context = _family_hub_context(
        request,
        area,
        family_slug,
        f"{bundle['billing']['family_name']} plans",
        "plans",
        **bundle,
    )
    if not context:
        return render(request, "portal/404.html", status=404)
    if context.get("portal_live"):
        from .models import PortalScholarshipFund

        context["scholarship_funds"] = list(
            PortalScholarshipFund.objects.filter(is_active=True).order_by("name").values("pk", "name")
        )
    else:
        context.setdefault("scholarship_funds", [])
    context["can_edit_plans"] = True
    return render(request, "portal/staff/family_plans.html", context)


@staff_login_required
@require_GET
def staff_family_plans(request, family_slug):
    from .staff_auth import staff_billing_forbidden

    blocked = staff_billing_forbidden(request)
    if blocked:
        return blocked
    return _render_family_plans(request, "staff", family_slug)


@require_GET
@admin_login_required
def admin_family_plans(request, family_slug):
    return _render_family_plans(request, "admin", family_slug)


def _render_family_agency(request, area, family_slug):
    from .agency_services import get_agency_accounts_for_family

    unit = None if area == "admin" else _staff_unit(request)
    context = _family_hub_context(request, area, family_slug, "4Cs", "agency")
    if not context:
        return render(request, "portal/404.html", status=404)
    context["agency_accounts"] = get_agency_accounts_for_family(family_slug, unit)
    return render(request, "portal/staff/family_agency.html", context)


@staff_login_required
@require_GET
def staff_family_agency(request, family_slug):
    from .staff_auth import staff_billing_forbidden

    blocked = staff_billing_forbidden(request)
    if blocked:
        return blocked
    return _render_family_agency(request, "staff", family_slug)


@require_GET
@admin_login_required
def admin_family_agency(request, family_slug):
    return _render_family_agency(request, "admin", family_slug)


@require_GET
@admin_login_required
def admin_family_refund(request, family_slug):
    bundle = _family_billing_bundle(request, "admin", family_slug)
    if not bundle:
        return render(request, "portal/404.html", status=404)
    context = _family_hub_context(
        request,
        "admin",
        family_slug,
        f"{bundle['billing']['family_name']} refund",
        "billing",
        page_guide_key="family-refund",
        **bundle,
    )
    if not context:
        return render(request, "portal/404.html", status=404)
    return render(request, "portal/staff/family_refund.html", context)


def _render_family_applications(request, area, family_slug):
    from enrollment.portal_integration import staff_application_row
    from .member_admin import applications_for_family_admin, resolve_family

    unit = None if area == "admin" else _staff_unit(request)
    family = resolve_family(family_slug=family_slug, family_id=_family_id_from_request(request) or None, unit=unit)
    if not family:
        return render(request, "portal/404.html", status=404)
    linked, extras = applications_for_family_admin(family)
    family_applications = []
    print_name = "portal_admin_application_policy_print" if area == "admin" else "portal_staff_application_policy_print"
    for app in linked:
        app_slug = str(app.reference)
        family_applications.append(
            {
                "app_slug": app_slug,
                "application": _application_with_policy_print_urls(
                    application_detail_dict(app),
                    print_name,
                    app_slug=app_slug,
                ),
                **_application_location_context(app),
            }
        )
    context = _family_hub_context(
        request,
        area,
        family_slug,
        f"{family.name} — applications",
        "applications",
        family=family,
        family_id=family.pk,
        family_applications=family_applications,
        unmatched_applications=[staff_application_row(app) for app in extras],
    )
    if not context:
        return render(request, "portal/404.html", status=404)
    return render(request, "portal/admin/family_applications.html", context)


@staff_login_required
@require_GET
def staff_family_applications(request, family_slug):
    return _render_family_applications(request, "staff", family_slug)


@staff_login_required
@require_GET
def staff_family_incidents(request, family_slug):
    unit = _staff_unit(request)
    profile = _staff_family_profile(family_slug, unit=unit)
    if not profile:
        return render(request, "portal/404.html", status=404)
    if _portal_data_live():
        family_incidents = get_incidents_for_family_live(family_slug)
        incidents_by_child = get_incidents_by_child_for_family_live(family_slug)
    else:
        family_incidents = get_incidents_for_family(family_slug)
        incidents_by_child = get_incidents_by_child_for_family(family_slug)
    context = _staff_family_context(
        family_slug,
        f"{profile['family_name']} — incidents",
        "incidents",
        request=request,
        unit=unit,
        family_incidents=family_incidents,
        incident_print_children=[
            {"child": name, "count": len(incs)}
            for name, incs in incidents_by_child.items()
            if incs
        ],
    )
    return render(request, "portal/staff/family_incidents.html", context)


@staff_login_required
@require_GET
def staff_application_detail(request, app_slug):
    if _portal_data_live():
        app = get_application_by_reference(app_slug)
        if app:
            on_waitlist = app.status == "waitlist"
            application_urls = _application_portal_urls("staff", app_slug, waitlist=on_waitlist)
            application = _application_with_policy_print_urls(
                application_detail_dict(app, unit=_staff_unit(request)),
                "portal_staff_application_policy_print",
                app_slug=app_slug,
            )
            return render(
                request,
                "portal/staff/application_detail.html",
                _staff_context(
                    f"Application — {app.student_first_name} {app.student_last_name}".strip(),
                    request=request,
                    application=application,
                    app_slug=app_slug,
                    is_live_application=True,
                    staff_page_slug="waitlist" if on_waitlist else "applications",
                    page_guide_key="application-detail",
                    application_urls=application_urls,
                    can_approve_this_application=_can_approve_this_application(request, app, "staff"),
                    **_application_location_context(app),
                ),
            )
    application = _application_with_policy_print_urls(
        enrich_demo_application(STAFF_APPLICATION_DETAILS.get(app_slug, {})),
        "portal_staff_application_policy_print",
        app_slug=app_slug,
    )
    if not application.get("child_name"):
        return render(request, "portal/404.html", status=404)
    on_waitlist = (application.get("status_slug") or "") == "waitlist"
    return render(
        request,
        "portal/staff/application_detail.html",
        _staff_context(
            f"Application — {application['child_name']}",
            application=application,
            app_slug=app_slug,
            staff_page_slug="waitlist" if on_waitlist else "applications",
            page_guide_key="application-detail",
            application_urls=_application_portal_urls("staff", app_slug, waitlist=on_waitlist),
            can_approve_this_application=False,
        ),
    )


@staff_login_required
@require_GET
def staff_review_all_applications(request):
    unit = _staff_unit(request) if _portal_data_live() else None
    app = first_reviewable_application(unit=unit) if unit else None
    if not app:
        messages.info(request, "No applications are waiting for review.")
        return redirect("portal_staff_page", page="applications")
    return redirect("portal_staff_application_detail", app_slug=str(app.reference))


@require_GET
@admin_login_required
def admin_application_detail(request, app_slug):
    if _portal_data_live():
        app = get_application_by_reference(app_slug)
        if app:
            on_waitlist = app.status == "waitlist"
            application_urls = _application_portal_urls("admin", app_slug, waitlist=on_waitlist)
            application = _application_with_policy_print_urls(
                application_detail_dict(app),
                "portal_admin_application_policy_print",
                app_slug=app_slug,
            )
            return render(
                request,
                "portal/staff/application_detail.html",
                _portal_context(
                    "admin",
                    f"Application — {app.student_first_name} {app.student_last_name}".strip(),
                    application=application,
                    app_slug=app_slug,
                    is_live_application=True,
                    admin_page_slug="waitlist" if on_waitlist else "applications",
                    page_guide_key="application-detail",
                    application_urls=application_urls,
                    can_approve_this_application=True,
                    **_application_location_context(app),
                ),
            )
    application = _application_with_policy_print_urls(
        enrich_demo_application(STAFF_APPLICATION_DETAILS.get(app_slug, {})),
        "portal_admin_application_policy_print",
        app_slug=app_slug,
    )
    if not application.get("child_name"):
        return render(request, "portal/404.html", status=404)
    on_waitlist = (application.get("status_slug") or "") == "waitlist"
    return render(
        request,
        "portal/staff/application_detail.html",
        _portal_context(
            "admin",
            f"Application — {application['child_name']}",
            application=application,
            app_slug=app_slug,
            admin_page_slug="waitlist" if on_waitlist else "applications",
            page_guide_key="application-detail",
            application_urls=_application_portal_urls("admin", app_slug, waitlist=on_waitlist),
            can_approve_this_application=True,
        ),
    )


@require_GET
@admin_login_required
def admin_review_all_applications(request):
    unit_slug = request.GET.get("unit", "").strip()
    app = first_reviewable_application(unit_slug=unit_slug or None) if _portal_data_live() else None
    if not app:
        messages.info(request, "No applications are waiting for review.")
        list_url = reverse("portal_admin_page", kwargs={"page": "applications"})
        if unit_slug:
            list_url = f"{list_url}?unit={unit_slug}"
        return redirect(list_url)
    return redirect("portal_admin_application_detail", app_slug=str(app.reference))


@staff_login_required
@require_GET
def staff_application_print(request, app_slug):
    application_urls = _application_portal_urls("staff", app_slug)
    if _portal_data_live():
        app = get_application_by_reference(app_slug)
        if app:
            application = application_detail_dict(app)
            return render(
                request,
                "portal/staff/application_print.html",
                _staff_context(
                    f"Application — {app.student_first_name} {app.student_last_name}".strip(),
                    application=application,
                    app_slug=app_slug,
                    application_urls=application_urls,
                ),
            )
    application = enrich_demo_application(STAFF_APPLICATION_DETAILS.get(app_slug, {}))
    if not application.get("child_name"):
        return render(request, "portal/404.html", status=404)
    return render(
        request,
        "portal/staff/application_print.html",
        _staff_context(
            f"Application — {application['child_name']}",
            application=application,
            app_slug=app_slug,
            application_urls=application_urls,
        ),
    )


@require_GET
@staff_login_required
def staff_application_policy_print(request, app_slug, policy_slug):
    app = get_application_by_reference(app_slug)
    if not app:
        return render(request, "portal/404.html", status=404)
    from enrollment.policy_display import get_application_policy

    policy = get_application_policy(app, policy_slug)
    if not policy:
        return render(request, "portal/404.html", status=404)
    back_url = reverse("portal_staff_application_detail", kwargs={"app_slug": app_slug})
    child_name = f"{app.student_first_name} {app.student_last_name}".strip()
    return _render_single_policy_print(
        request,
        policy=policy,
        child_name=child_name,
        family_name=app.family_name,
        breadcrumb=f'<a href="{back_url}">Application</a> / Print policy',
        back_url=back_url,
        context_builder=lambda req, title, **kwargs: _staff_context(title, **kwargs),
    )


@require_GET
@admin_login_required
def admin_application_print(request, app_slug):
    application_urls = _application_portal_urls("admin", app_slug)
    if _portal_data_live():
        app = get_application_by_reference(app_slug)
        if app:
            return render(
                request,
                "portal/staff/application_print.html",
                _portal_context(
                    "admin",
                    f"Application — {app.student_first_name} {app.student_last_name}".strip(),
                    application=application_detail_dict(app),
                    app_slug=app_slug,
                    admin_page_slug="applications",
                    application_urls=application_urls,
                ),
            )
    application = enrich_demo_application(STAFF_APPLICATION_DETAILS.get(app_slug, {}))
    if not application.get("child_name"):
        return render(request, "portal/404.html", status=404)
    return render(
        request,
        "portal/staff/application_print.html",
        _portal_context(
            "admin",
            f"Application — {application['child_name']}",
            application=application,
            app_slug=app_slug,
            admin_page_slug="applications",
            application_urls=application_urls,
        ),
    )


@require_GET
@admin_login_required
def admin_application_policy_print(request, app_slug, policy_slug):
    app = get_application_by_reference(app_slug)
    if not app:
        return render(request, "portal/404.html", status=404)
    from enrollment.policy_display import get_application_policy

    policy = get_application_policy(app, policy_slug)
    if not policy:
        return render(request, "portal/404.html", status=404)
    back_url = reverse("portal_admin_application_detail", kwargs={"app_slug": app_slug})
    child_name = f"{app.student_first_name} {app.student_last_name}".strip()
    return _render_single_policy_print(
        request,
        policy=policy,
        child_name=child_name,
        family_name=app.family_name,
        breadcrumb=f'<a href="{back_url}">Application</a> / Print policy',
        back_url=back_url,
        context_builder=lambda req, title, **kwargs: _finalize_admin_context(
            req,
            _portal_context("admin", title, admin_page_slug="applications", **kwargs),
        ),
    )


@staff_login_required
@require_GET
def staff_program_roster(request, program_slug):
    unit = _staff_unit(request) if _portal_data_live() else None
    if unit:
        from .staff_services import get_program_roster, get_programs_for_unit

        programs = get_programs_for_unit(unit)
        program = next(
            (p for p in programs if program_slug in p.get("slug", p["name"].lower().replace(" ", "-"))),
            programs[0] if programs else STAFF_PROGRAMS_SCHOOL_18[0],
        )
        roster = get_program_roster(unit, program.get("name"))
    else:
        program = next(
            (p for p in STAFF_PROGRAMS_SCHOOL_18 if program_slug in p["name"].lower().replace(" ", "-")),
            STAFF_PROGRAMS_SCHOOL_18[0],
        )
        roster = PROGRAM_ROSTER
    return render(
        request,
        "portal/staff/program_roster.html",
        _staff_context(
            f"{program['name']} roster",
            request=request,
            program=program,
            roster=roster,
            medical_alert_types=MEDICAL_ALERT_TYPES,
            staff_page_slug="programs",
            page_guide_key="program-roster",
        ),
    )


@require_http_methods(["GET", "POST"])
def portal_area_switch(request, area):
    from .staff_auth import activate_portal_area

    if area not in {"staff", "admin"}:
        return redirect("portal_home")
    if activate_portal_area(request, area):
        if area == "staff":
            next_url = request.POST.get("next") or request.GET.get("next") or ""
            if next_url.startswith("/portal/staff"):
                return redirect(next_url)
            return redirect("portal_staff_page", page="dashboard")
        next_url = request.POST.get("next") or request.GET.get("next") or ""
        if next_url.startswith("/portal/admin"):
            return redirect(next_url)
        return redirect("portal_admin_page", page="dashboard")
    if area == "admin":
        return redirect("portal_admin_login")
    return redirect("portal_staff_login")


@staff_login_required
@require_http_methods(["GET", "POST"])
def staff_unit_switch(request):
    from .member_admin import is_placeholder_unit
    from .staff_auth import _can_access_unit, resolve_staff_unit

    data = request.POST if request.method == "POST" else request.GET
    slug = (data.get("unit_slug") or "").strip()
    unit = PortalUnit.objects.filter(slug=slug, is_active=True).first()
    if unit and is_placeholder_unit(unit):
        unit = None
    if unit and _can_access_unit(request.user, unit):
        request.session["staff_unit_slug"] = unit.slug
        request.session.modified = True
        messages.success(request, f"Switched to {unit.name}.")
    else:
        fallback = resolve_staff_unit(request)
        if fallback:
            messages.success(request, f"Opened {fallback.name}.")
        else:
            messages.error(request, "Could not switch unit.")
    next_url = data.get("next") or ""
    if not next_url.startswith("/portal/staff"):
        next_url = reverse("portal_staff_page", kwargs={"page": "dashboard"})
    return redirect(next_url)


@staff_login_required
@require_GET
def staff_account_balance_report(request):
    import csv
    from urllib.parse import urlencode

    from django.http import HttpResponse

    from .admin_reports import ADMIN_DATA_REPORTS, build_admin_report
    from .staff_auth import get_staff_account, staff_account_balance_unit_scope, staff_billing_forbidden

    blocked = staff_billing_forbidden(request)
    if blocked:
        return blocked
    spec = ADMIN_DATA_REPORTS["balances"]
    account = get_staff_account(request.user)
    assigned_units, unit_slug = staff_account_balance_unit_scope(
        account, request.GET.get("unit", "")
    )
    assigned_slugs = [unit.slug for unit in assigned_units]
    filters = {key: request.GET.get(key, "").strip() for key in ("q", "status", "owes")}
    if "status" not in request.GET:
        filters["status"] = "Active"
    filters["unit"] = unit_slug
    report_filters = dict(filters)
    report_filters["allowed_unit_slugs"] = assigned_slugs
    if _portal_data_live() and assigned_slugs:
        report = build_admin_report("balances", report_filters)
    else:
        report = {
            **spec,
            "slug": "balances",
            "rows": [],
            "summary": "Choose a unit to see the Account Balance report.",
            "outstanding": "0.00",
            "units": [(unit.slug, unit.name) for unit in assigned_units],
            "statuses": ["Active", "Inactive"],
            "status_choices": [("Active", "Active"), ("Inactive", "Inactive")],
            "owes_choices": [
                ("yes", "With balance"),
                ("no", "Without balance"),
                ("credit", "Credit"),
            ],
            "layout": spec.get("layout") or "table",
            "print_header": True,
            "print_title": "Account Balance",
            "selected_unit_name": "",
            "selected_status": filters.get("status") or "Active",
            "unit_balances": [],
        }
    visible_filters = ("q", "status", "owes")
    if len(assigned_slugs) > 1:
        visible_filters = ("q", "unit", "status", "owes")
    report = {**report, "slug": "balances", "filters": visible_filters}
    if request.GET.get("format") == "csv":
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="{report["filename"]}"'
        writer = csv.writer(response)
        writer.writerow([label for _key, label in report["columns"]])
        for row in report.get("rows", []):
            writer.writerow([cell["value"] for cell in row["display"]])
        return response
    query = {key: value for key, value in filters.items() if value or key == "status"}
    query["format"] = "csv"
    return render(
        request,
        "portal/admin/data_report.html",
        _staff_context(
            report["title"],
            request=request,
            staff_page_slug="reports",
            page_guide_key="outstanding-balances",
            hub_url=reverse("portal_staff_page", kwargs={"page": "reports"}),
            hub_label="Reports",
            report=report,
            filters=filters,
            csv_query=urlencode(query),
        ),
    )


@staff_login_required
@require_GET
def staff_balances_export(request):
    from .staff_auth import staff_billing_forbidden

    blocked = staff_billing_forbidden(request)
    if blocked:
        return blocked
    import csv

    from django.http import HttpResponse

    from .agency_services import balances_report_rows

    unit = _staff_unit(request)
    rows = balances_report_rows(unit) if unit and _portal_data_live() else []
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="outstanding-balances-{unit.slug if unit else "unit"}.csv"'
    writer = csv.writer(response)
    writer.writerow(["Family", "Contact", "Billing type", "Program", "Balance due"])
    for row in rows:
        writer.writerow([row["family"], row["contact"], row["billing_type"], row["program"], row["balance"]])
    return response


@staff_login_required
@require_GET
def staff_agency_copay_export(request):
    from .staff_auth import staff_billing_forbidden

    blocked = staff_billing_forbidden(request)
    if blocked:
        return blocked
    import csv

    from django.http import HttpResponse

    from .agency_services import copay_report_rows

    unit = _staff_unit(request)
    rows = copay_report_rows(unit) if unit and _portal_data_live() else []
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="4cs-copay-report-{unit.slug if unit else "unit"}.csv"'
    writer = csv.writer(response)
    writer.writerow(["Child", "Family", "Auth #", "Weekly copay", "Copay balance", "Agency balance"])
    for row in rows:
        writer.writerow(
            [row["child"], row["family"], row["auth_number"], row["weekly_copay"], row["copay_balance"], row["agency_balance"]]
        )
    return response


@require_GET
@admin_login_required
def admin_page(request, page):
    from .ai_assistant import AI_ADMIN_PAGE_ALLOW, is_ai_assistant_user

    if is_ai_assistant_user(request.user) and page not in AI_ADMIN_PAGE_ALLOW:
        return HttpResponseForbidden("This record is not available to the AI assistant.")
    templates = {
        "dashboard": "portal/admin/dashboard.html",
        "units": "portal/admin/units.html",
        "programs": "portal/admin/programs.html",
        "staff": "portal/admin/staff_users.html",
        "families": "portal/admin/families.html",
        "applications": "portal/admin/applications.html",
        "waitlist": "portal/admin/waitlist.html",
        "agencies": "portal/admin/agencies.html",
        "fees": "portal/admin/fees.html",
        "member-billing": "portal/admin/member_billing.html",
        "charge-descriptions": "portal/admin/charge_descriptions.html",
        "billing-settings": "portal/admin/billing_settings.html",
        "billing-permissions": "portal/admin/billing_permissions.html",
        "email-settings": "portal/admin/email_settings.html",
        "scholarships": "portal/admin/scholarships.html",
        "discounts": "portal/admin/discounts.html",
        "collections": "portal/admin/collections.html",
        "member-policies": "portal/admin/member_policies.html",
        "field-trips": "portal/admin/field_trips.html",
        "drop-off": "portal/admin/drop_off_settings.html",
        "drop-off-pickup": "portal/staff/drop_off_pickup.html",
        "attendance": "portal/staff/attendance.html",
        "checkin-settings": "portal/admin/checkin_settings.html",
        "program-calendar": "portal/admin/program_calendar.html",
        "reports": "portal/admin/reports.html",
        "messages": "portal/messages/messages.html",
        "communications": "portal/admin/communications.html",
        "parent-emails": "portal/admin/parent_emails.html",
        "emails-sent": "portal/staff/emails_sent.html",
        "lesson-planner": "portal/admin/lesson_planner.html",
        "staff-compliance": "portal/admin/staff_compliance.html",
        "licensing": "portal/admin/licensing.html",
        "support": "portal/support/support.html",
        "activity": "portal/admin/activity.html",
    }
    template = templates.get(page)
    if not template:
        return render(request, "portal/404.html", status=404)

    show_add_program = request.GET.get("add") == "1"
    show_add_unit = request.GET.get("add") == "1"
    show_add_staff = request.GET.get("add") == "1"
    show_add_admin = request.GET.get("add_admin") == "1"
    show_add_agency = request.GET.get("add") == "1"
    context = _portal_context(
        "admin",
        page.replace("-", " ").title(),
        request=request,
        admin_page_slug=page,
        show_add_program=show_add_program,
        show_add_unit=show_add_unit,
        show_add_staff=show_add_staff,
        show_add_admin=show_add_admin,
        show_add_agency=show_add_agency,
    )
    if page == "dashboard":
        if context.get("portal_live"):
            from .admin_services import (
                get_admin_alerts_live,
                get_admin_dashboard_live,
                get_enrollment_by_unit_live,
                get_pending_profile_changes_admin,
            )

            context["dashboard"] = get_admin_dashboard_live()
            context["enrollment_by_unit"] = get_enrollment_by_unit_live()
            context["alerts"] = get_admin_alerts_live()
            context["pending_profile_changes"] = get_pending_profile_changes_admin()
        else:
            context["dashboard"] = ADMIN_DASHBOARD
            context["enrollment_by_unit"] = ADMIN_ENROLLMENT_BY_UNIT
            context["alerts"] = ADMIN_ALERTS
            context["pending_profile_changes"] = []
        context["absence_charge_alerts"] = ABSENCE_CHARGE_ALERTS
        if context.get("portal_live"):
            from .admin_config import get_absence_charge_alerts

            context["absence_charge_alerts"] = get_absence_charge_alerts()
        if context.get("portal_live"):
            context["messages_unread_count"] = count_messages_unread_live(for_admin=True)
        else:
            context["messages_unread_count"] = count_unread_messages(for_admin=True)
    if page == "messages":
        context = _messages_context("admin", "Team messages", request)
        context["admin_page_slug"] = "messages"
    if page == "communications":
        edit_id = request.GET.get("edit")
        send_id = request.GET.get("send")
        add = request.GET.get("add")
        if context.get("portal_live"):
            announcements = get_announcements_live()
            newsletters = get_newsletters_live()
        else:
            announcements = ADMIN_COMMUNICATIONS
            newsletters = NEWSLETTERS
        context["announcements"] = announcements
        context["newsletter_templates"] = NEWSLETTER_TEMPLATES
        context["newsletters"] = newsletters
        if context.get("portal_live"):
            from .admin_config import get_units_admin

            context["units"] = get_units_admin()
        else:
            context["units"] = UNITS
        context["show_add_announcement"] = add == "announcement"
        context["show_add_newsletter"] = add == "newsletter"
        context["editing_announcement"] = (
            next((a for a in announcements if a["id"] == edit_id), None)
            if edit_id and edit_id.startswith("ann")
            else None
        )
        context["editing_newsletter"] = (
            next((n for n in newsletters if n["id"] == edit_id), None)
            if edit_id and edit_id.startswith("nl")
            else None
        )
        context["sending_newsletter"] = (
            next((n for n in newsletters if n["id"] == send_id), None) if send_id else None
        )
    if page == "support":
        context = _support_context("admin", "Support inbox", request)
        context["admin_page_slug"] = "support"
    if page == "lesson-planner":
        context["lesson_topics"] = LESSON_PLANNER_TOPICS
        if context.get("portal_live"):
            from .admin_config import get_units_admin

            context["units"] = get_units_admin()
        else:
            context["units"] = UNITS
        default_age = "Grades 1–3"
        default_size = 12
        default_duration = "45 minutes"
        if request.GET.get("generate") == "1":
            topic_key = request.GET.get("topic", "")
            custom_topic = request.GET.get("custom_topic", "").strip()
            sample_topic = LESSON_PLANNER_SAMPLE["topic"] if not context.get("portal_live") else "Custom activity"
            topic = custom_topic if topic_key == "__custom__" else topic_key or sample_topic
            context["lesson_sample"] = build_lesson_plan_preview(
                topic=topic,
                goals=request.GET.get("goals", ""),
                age_group=request.GET.get("age_group", default_age),
                group_size=int(request.GET.get("group_size") or default_size),
                duration=request.GET.get("duration", default_duration),
                accommodations=request.GET.get("accommodations", ""),
            )
            context["lesson_generated"] = True
            context["lesson_form"] = {
                "topic": topic_key or LESSON_PLANNER_TOPICS[0],
                "custom_topic": custom_topic,
                "goals": request.GET.get("goals", ""),
                "age_group": request.GET.get("age_group", default_age),
                "group_size": request.GET.get("group_size", default_size),
                "duration": request.GET.get("duration", default_duration),
                "accommodations": request.GET.get("accommodations", ""),
            }
        elif context.get("portal_live"):
            context["lesson_sample"] = None
            context["lesson_generated"] = False
            context["lesson_form"] = {
                "topic": LESSON_PLANNER_TOPICS[0],
                "custom_topic": "",
                "goals": "",
                "age_group": default_age,
                "group_size": default_size,
                "duration": default_duration,
                "accommodations": "",
            }
        else:
            context["lesson_sample"] = LESSON_PLANNER_SAMPLE
            context["lesson_generated"] = False
            context["lesson_form"] = {
                "topic": LESSON_PLANNER_TOPICS[0],
                "custom_topic": "",
                "goals": LESSON_PLANNER_SAMPLE.get("goals", ""),
                "age_group": LESSON_PLANNER_SAMPLE["age_group"],
                "group_size": LESSON_PLANNER_SAMPLE["group_size"],
                "duration": LESSON_PLANNER_SAMPLE["duration"],
                "accommodations": LESSON_PLANNER_SAMPLE["accommodations"],
            }
    if page == "staff-compliance":
        context["cpr_required_per_unit"] = STAFF_COMPLIANCE_CPR_REQUIRED_PER_UNIT
        if context.get("portal_live"):
            context["staff_compliance"] = []
            context["compliance_by_unit"] = []
        else:
            context["staff_compliance"] = STAFF_COMPLIANCE
            context["compliance_by_unit"] = get_staff_compliance_by_unit()
    if page == "licensing":
        context["licensing_forms"] = NJ_LICENSING_FORMS
        if context.get("portal_live"):
            from .admin_config import get_units_admin

            context["units"] = get_units_admin()
        else:
            context["units"] = UNITS
    if page == "units":
        edit_id = request.GET.get("edit")
        if context.get("portal_live"):
            from .admin_config import get_units_admin

            context["units"] = get_units_admin()
            context["editing_unit"] = next((u for u in context["units"] if str(u.get("pk")) == edit_id), None)
        else:
            context["units"] = UNITS
            context["editing_unit"] = None
    if page == "programs":
        if context.get("portal_live"):
            from .admin_config import get_programs_admin, get_units_admin

            context["programs"] = get_programs_admin()
            context["units"] = get_units_admin()
        else:
            context["programs"] = PROGRAMS
            context["units"] = UNITS
    if page == "staff":
        edit_id = request.GET.get("edit")
        if context.get("portal_live"):
            from .admin_config import get_staff_roles_admin, get_units_admin
            from .admin_services import get_staff_users_live

            context["portal_staff_users"] = get_staff_users_live()
            context["units"] = get_units_admin()
            context["portal_staff_roles"] = get_staff_roles_admin()
            context["editing_staff"] = next((u for u in context["portal_staff_users"] if str(u.get("id")) == edit_id), None)
            from .email_templates import get_email_template
            from .models import PortalEmailTemplate

            context["welcome_email_template"] = get_email_template(PortalEmailTemplate.KEY_STAFF_WELCOME)
        else:
            context["portal_staff_users"] = PORTAL_STAFF_USERS
            context["units"] = UNITS
            context["portal_staff_roles"] = PORTAL_STAFF_ROLES
            context["editing_staff"] = None
            context["welcome_email_template"] = None
    if page == "agencies":
        edit_id = request.GET.get("edit")
        if context.get("portal_live"):
            from .admin_config import get_agencies_admin, get_agency_child_rates, get_units_admin

            context["agencies"] = get_agencies_admin()
            context["agency_child_rates"] = get_agency_child_rates()
            context["units"] = get_units_admin()
            context["editing_agency"] = next((a for a in context["agencies"] if str(a.get("pk")) == edit_id), None)
            from .member_admin import pending_4cs_children

            context["pending_4cs"] = pending_4cs_children()
        else:
            context["agencies"] = ADMIN_AGENCIES
            context["units"] = UNITS
            context["agency_child_rates"] = []
            context["editing_agency"] = None
            context["pending_4cs"] = []
    if page == "fees":
        if context.get("portal_live"):
            from .admin_config import (
                get_charge_types_admin,
                get_fee_rules_admin,
                get_payment_plans_admin,
                get_processing_fees_admin,
                get_tax_settings_admin,
            )

            context["fee_rules"] = get_fee_rules_admin()
            context["billing_charge_types"] = get_charge_types_admin()
            context["payment_plans"] = get_payment_plans_admin()
            context["processing_fees"] = get_processing_fees_admin()
            context["tax_settings"], context["tax_staff_options"] = get_tax_settings_admin()
            from .email_templates import get_email_template
            from .models import PortalEmailTemplate

            context["charge_email_template"] = get_email_template(PortalEmailTemplate.KEY_CHARGE_NOTICE)
        else:
            context["fee_rules"] = FEE_RULES
            context["billing_charge_types"] = BILLING_CHARGE_TYPES
            context["payment_plans"] = []
            context["processing_fees"] = []
            context["tax_settings"] = None
            context["tax_staff_options"] = []
            context["charge_email_template"] = None
    if page == "checkin-settings":
        if context.get("portal_live"):
            from .admin_config import get_checkin_settings_admin, get_units_admin

            context["checkin_modes"] = get_checkin_settings_admin()
            context["checkin_units"] = get_units_admin()
        else:
            context["checkin_modes"] = CHECKIN_MODES
            context["checkin_units"] = UNITS
    if page == "program-calendar":
        from .agency_weeks import program_calendar_form

        from .ai_assistant import request_is_ai_account

        context["calendar"] = program_calendar_form(
            month=request.GET.get("month"),
            tab=request.GET.get("tab"),
            persist=not request_is_ai_account(request),
        )
    if page == "member-billing":
        from .ai_assistant import request_is_ai_account

        context["show_post_due_charges"] = not request_is_ai_account(request)
        unit_slug = request.GET.get("unit", "")
        charge_mode = request.GET.get("mode", "weekly_tuition")
        billing_filter = request.GET.get("billing_type", "")
        custom_amount = request.GET.get("custom_amount", "")
        custom_description = request.GET.get("custom_description", "")
        show_preview = request.GET.get("preview") == "1"
        show_recurring_preview = request.GET.get("recurring") == "1"
        show_billing_exceptions = request.GET.get("exceptions") == "1"
        recurring_filter = {
            "mode": request.GET.get("rb_mode", "command"),
            "unit": request.GET.get("rb_unit", ""),
            "program": request.GET.get("rb_program", ""),
            "cadence": request.GET.get("rb_cadence", ""),
            "billing_type": request.GET.get("rb_type", ""),
            "status": request.GET.get("rb_status", ""),
        }
        exception_filter = {
            "unit": request.GET.get("ex_unit", ""),
            "kind": request.GET.get("ex_kind", ""),
        }
        context["page_guide_key"] = "admin-member-billing"
        from .page_guides import page_guide_from_context

        context["page_guide"] = page_guide_from_context(context)
        context["recurring_filter"] = recurring_filter
        context["exception_filter"] = exception_filter
        context["show_recurring_preview"] = show_recurring_preview
        context["show_billing_exceptions"] = show_billing_exceptions
        context["recurring_preview"] = None
        context["billing_exceptions"] = None
        context["scheduled_plan_page"] = None
        from .billing_programs import PROGRAM_KEY_CHOICES

        context["billing_programs"] = PROGRAM_KEY_CHOICES
        if context.get("portal_live"):
            from .admin_services import get_units_live
            from .billing_preview import (
                build_billing_exceptions,
                build_recurring_billing_preview,
                paginate_rows,
                parse_preview_mode,
                querystring,
            )
            from .billing_scheduler import recent_billing_runs, scheduler_enabled
            from .billing_services import (
                build_bulk_charge_preview,
                default_entry_date,
                get_org_ledger_live,
                get_scheduled_plan_charges,
            )

            context["units"] = get_units_live()
            scheduled_rows = get_scheduled_plan_charges()
            scheduled_page = paginate_rows(scheduled_rows, request.GET.get("sched_page"))
            context["scheduled_plan_charges"] = scheduled_page["rows"]
            context["scheduled_plan_page"] = scheduled_page
            context["billing_runs"] = recent_billing_runs()
            context["bulk_filter"] = {
                "unit": unit_slug,
                "mode": charge_mode,
                "billing_type": billing_filter,
                "custom_amount": custom_amount,
                "custom_description": custom_description,
            }
            context["bulk_preview"] = (
                build_bulk_charge_preview(
                    unit_slug=unit_slug or None,
                    charge_mode=charge_mode,
                    billing_filter=billing_filter,
                    custom_amount=custom_amount or None,
                    custom_description=custom_description,
                )
                if show_preview
                else []
            )
            context["ledger_entries"] = get_org_ledger_live(unit_slug=unit_slug or None)
            context["show_bulk_preview"] = show_preview
            context["today"] = default_entry_date().isoformat()
            context["scheduler_enabled"] = scheduler_enabled()
            if show_recurring_preview:
                context["recurring_preview"] = build_recurring_billing_preview(
                    mode=parse_preview_mode(recurring_filter["mode"]),
                    filters={
                        "unit": recurring_filter["unit"],
                        "program": recurring_filter["program"],
                        "cadence": recurring_filter["cadence"],
                        "billing_type": recurring_filter["billing_type"],
                        "status": recurring_filter["status"],
                    },
                    page=request.GET.get("rb_page"),
                )
            if show_billing_exceptions:
                context["billing_exceptions"] = build_billing_exceptions(
                    filters={
                        "unit": exception_filter["unit"],
                        "kind": exception_filter["kind"],
                    },
                    page=request.GET.get("ex_page"),
                )
            context["recurring_query"] = querystring(
                {
                    "recurring": "1",
                    "rb_mode": recurring_filter["mode"],
                    "rb_unit": recurring_filter["unit"],
                    "rb_program": recurring_filter["program"],
                    "rb_cadence": recurring_filter["cadence"],
                    "rb_type": recurring_filter["billing_type"],
                    "rb_status": recurring_filter["status"],
                }
            )
            context["exception_query"] = querystring(
                {
                    "exceptions": "1",
                    "ex_unit": exception_filter["unit"],
                    "ex_kind": exception_filter["kind"],
                }
            )
            context["keep_query"] = querystring(
                {
                    key: request.GET.get(key)
                    for key in request.GET
                    if key not in {"rb_page", "ex_page", "sched_page"}
                }
            )
        else:
            context["units"] = UNITS
            context["bulk_filter"] = {"unit": "", "mode": "weekly_tuition", "billing_type": "", "custom_amount": "", "custom_description": ""}
            context["bulk_preview"] = []
            context["ledger_entries"] = []
            context["show_bulk_preview"] = False
            context["scheduled_plan_charges"] = []
            context["billing_runs"] = []
            context["today"] = date.today().isoformat()
            context["scheduler_enabled"] = False
            context["recurring_query"] = ""
            context["exception_query"] = ""
            context["keep_query"] = ""
    if page == "charge-descriptions":
        from .ai_assistant import request_is_ai_account
        from .billing_programs import PROGRAM_KEY_CHOICES
        from .ledger_description_corrections import parse_filter_dates, preview_description_corrections

        if request_is_ai_account(request):
            return HttpResponseForbidden("This record is not available to the AI assistant.")
        unit_slug = request.GET.get("unit", "").strip()
        cadence = request.GET.get("cadence", "").strip()
        program_key = request.GET.get("program", "").strip()
        date_from, date_to = parse_filter_dates(request.GET.get("date_from"), request.GET.get("date_to"))
        show_preview = request.GET.get("preview") == "1"
        context["desc_filter"] = {
            "unit": unit_slug,
            "cadence": cadence,
            "program": program_key,
            "date_from": date_from.isoformat() if date_from else "",
            "date_to": date_to.isoformat() if date_to else "",
        }
        context["programs"] = PROGRAM_KEY_CHOICES
        context["show_preview"] = show_preview
        if context.get("portal_live"):
            from .admin_services import get_units_live

            context["units"] = get_units_live()
            context["preview"] = (
                preview_description_corrections(
                    unit_slug=unit_slug,
                    date_from=date_from,
                    date_to=date_to,
                    cadence=cadence,
                    program_key=program_key,
                )
                if show_preview
                else {"rows": [], "count": 0, "eligible_count": 0, "truncated": False}
            )
        else:
            context["units"] = UNITS
            context["preview"] = {"rows": [], "count": 0, "eligible_count": 0, "truncated": False}
    if page == "billing-settings":
        if context.get("portal_live"):
            from .admin_services import get_member_families_live, get_parent_accounts_live

            context["families"] = get_member_families_live()
            context["parent_accounts"] = get_parent_accounts_live()
        else:
            context["families"] = ADMIN_MEMBER_FAMILIES
            context["parent_accounts"] = []
    if page == "families":
        families_tab = "inactive" if request.GET.get("tab") == "inactive" else "active"
        context["families_tab"] = families_tab
        inactive = families_tab == "inactive"
        if context.get("portal_live"):
            from .admin_services import get_admin_families_live, get_units_live
            from .member_admin import families_without_applications, families_without_parent_login

            context["families"] = get_admin_families_live(inactive=inactive)
            context["units"] = get_units_live()
            context["families_without_login"] = [] if inactive else families_without_parent_login()
            context["families_without_applications"] = [] if inactive else families_without_applications()
        else:
            from .family_list import demo_family_list_rows

            context["families"] = [] if inactive else demo_family_list_rows("admin")
            context["units"] = UNITS
            context["families_without_login"] = []
            context["families_without_applications"] = []
        context["family_count"] = len({row["slug"] for row in context["families"]})
        if context.get("portal_live"):
            from .member_admin import known_school_names

            context["school_options"] = known_school_names()
    if page == "applications":
        unit_filter = request.GET.get("unit", "")
        context["applications_tab"] = "all"
        if context.get("portal_live"):
            from .admin_services import get_units_live
            from .member_admin import applications_without_accounts

            context["applications"] = applications_for_admin(unit_filter or None)
            context["units"] = get_units_live()
            context["applications_unit_filter"] = unit_filter
            context["applications_without_accounts"] = applications_without_accounts()
        else:
            context["applications"] = [{**row, "unit": row.get("unit", "School 18"), "unit_slug": row.get("unit_slug", ""), "status_slug": row.get("status", "under-review").lower().replace(" ", "-")} for row in STAFF_APPLICATIONS]
            context["units"] = UNITS
            context["applications_unit_filter"] = unit_filter
            context["applications_without_accounts"] = []
    if page == "waitlist":
        unit_filter = request.GET.get("unit", "")
        context["applications_tab"] = "waitlist"
        context["waitlist_next"] = request.get_full_path()
        if context.get("portal_live"):
            context["applications"] = waitlist_for_admin(unit_filter or None)
            from .admin_services import get_units_live

            context["units"] = get_units_live()
            context["applications_unit_filter"] = unit_filter
        else:
            context["applications"] = _demo_waitlist_rows()
            context["units"] = UNITS
            context["applications_unit_filter"] = unit_filter
    if page == "billing-permissions":
        if context.get("portal_live"):
            from .admin_config import get_charge_types_admin, get_default_billing_rules
            from .admin_services import get_staff_users_live

            context["portal_staff_users"] = get_staff_users_live()
            context["billing_charge_types"] = get_charge_types_admin()
            context["default_billing_rules"] = get_default_billing_rules()
        else:
            context["portal_staff_users"] = PORTAL_STAFF_USERS
            context["billing_charge_types"] = BILLING_CHARGE_TYPES
            context["default_billing_rules"] = []
        from .models import PortalOrgSetting

        context["program_director_can_see_billing"] = PortalOrgSetting.load().program_director_can_see_billing
        context["practice_parent_enabled"] = PortalOrgSetting.load().practice_parent_enabled
    if page == "email-settings":
        from core.email_service import portal_bcc_email, portal_sending_email

        from .models import PortalOrgSetting

        setting = PortalOrgSetting.load()
        context["email_settings"] = setting
        context["portal_sending_email"] = setting.portal_sending_email or portal_sending_email()
        context["portal_bcc_email"] = setting.portal_bcc_email
        context["portal_sending_email_default"] = portal_sending_email()
        context["portal_bcc_email_default"] = portal_bcc_email()
        context["page_title"] = "Email"
    if page == "scholarships":
        if context.get("portal_live"):
            from .admin_config import get_scholarships_admin

            funds, assignments, child_options = get_scholarships_admin()
            context["scholarship_funds"] = funds
            context["scholarship_assignments"] = assignments
            context["scholarship_child_options"] = child_options
        else:
            context["scholarship_funds"] = SCHOLARSHIP_FUNDS
            context["scholarship_assignments"] = SCHOLARSHIP_ASSIGNMENTS
            context["scholarship_child_options"] = SCHOLARSHIP_CHILD_OPTIONS
    if page == "member-policies":
        if context.get("portal_live"):
            from .admin_config import get_org_policies_admin
            from .admin_services import get_member_families_live, get_member_policy_summaries_live

            families = get_member_families_live()
            context["org_policies"] = get_org_policies_admin()
            context["member_summaries"] = get_member_policy_summaries_live()
        else:
            families = ADMIN_MEMBER_FAMILIES
            context["org_policies"] = []
            context["member_summaries"] = get_member_policy_summaries(families)
        context["policies_per_child"] = POLICIES_PER_CHILD
        if context.get("portal_live"):
            from .admin_config import get_units_admin

            context["units"] = get_units_admin()
        else:
            context["units"] = UNITS
    if page == "field-trips":
        from .field_trip_services import DEFAULT_PERMISSION_SLIP

        context["default_permission_slip"] = DEFAULT_PERMISSION_SLIP
        if context.get("portal_live"):
            from .admin_services import get_units_live
            from .field_trip_services import get_admin_field_trips

            context["units"] = get_units_live()
            context["field_trips"] = get_admin_field_trips()
        else:
            context["units"] = UNITS
            context["field_trips"] = []
    if page == "drop-off":
        from .drop_off_services import admin_settings_page

        context.update(admin_settings_page())
    if page == "drop-off-pickup":
        from .drop_off_services import drop_off_member_rows, pickup_rows

        selected = None
        raw_date = request.GET.get("date")
        if raw_date:
            try:
                selected = date.fromisoformat(raw_date)
            except ValueError:
                selected = None
        care_date = selected or date.today()
        context["pickup_date"] = care_date.isoformat()
        context["pickup_rows"] = pickup_rows(care_date=care_date)
        context["drop_off_members"] = drop_off_member_rows()
        context["drop_off_scope"] = "All units"
    if page == "collections":
        if context.get("portal_live"):
            from .admin_services import get_admin_families_live
            from .models import PortalPriorBalance

            context["prior_balances"] = PortalPriorBalance.objects.select_related("linked_family", "linked_family__unit")
            context["families"] = get_admin_families_live()
        else:
            context["prior_balances"] = []
            context["families"] = ADMIN_MEMBER_FAMILIES
    if page == "parent-emails":
        if context.get("portal_live"):
            from .member_admin import parent_email_recipients

            context["parent_recipients"] = parent_email_recipients()
            from .email_templates import get_email_template
            from .models import PortalEmailTemplate

            context["first_day_template"] = get_email_template(PortalEmailTemplate.KEY_FIRST_DAY_REMINDER)
            context["balance_updated_template"] = get_email_template(PortalEmailTemplate.KEY_BALANCE_UPDATED)
            context["late_payment_template"] = get_email_template(PortalEmailTemplate.KEY_LATE_PAYMENT)
            context["application_submitted_template"] = get_email_template(
                PortalEmailTemplate.KEY_APPLICATION_SUBMITTED
            )
            context["application_submitted_waitlist_template"] = get_email_template(
                PortalEmailTemplate.KEY_APPLICATION_SUBMITTED_WAITLIST
            )
            context["application_approved_template"] = get_email_template(
                PortalEmailTemplate.KEY_APPLICATION_APPROVED
            )
            context["application_approved_waitlist_template"] = get_email_template(
                PortalEmailTemplate.KEY_APPLICATION_APPROVED_WAITLIST
            )
            from .email_templates import APPLICATION_TEMPLATE_PLACEHOLDERS, late_notice_preview_rows
            from .owed_weeks import late_fee_amount

            context["late_notice_preview"] = late_notice_preview_rows()
            context["late_fee_amount"] = f"{late_fee_amount():.2f}"
        else:
            context["parent_recipients"] = []
            context["first_day_template"] = None
            context["balance_updated_template"] = None
            context["late_payment_template"] = None
            context["application_submitted_template"] = None
            context["application_submitted_waitlist_template"] = None
            context["application_approved_template"] = None
            context["application_approved_waitlist_template"] = None
            context["late_notice_preview"] = []
            context["late_fee_amount"] = "15.00"
        from .email_templates import APPLICATION_TEMPLATE_PLACEHOLDERS

        context["application_template_placeholders"] = APPLICATION_TEMPLATE_PLACEHOLDERS
        context["preselect_family_id"] = request.GET.get("family_id", "")
        _attach_email_ledger(context, request, area="admin", full=False)
        _attach_email_compose(context)
    if page == "emails-sent":
        context["page_title"] = "Emails sent"
        _attach_email_ledger(
            context,
            request,
            area="admin",
            family_id=request.GET.get("family_id") or None,
            full=True,
        )
    if page == "discounts":
        if context.get("portal_live"):
            from .admin_services import get_member_families_live
            from .models import PortalDiscountAssignment, PortalDiscountPlan

            context["discount_plans"] = PortalDiscountPlan.objects.all()
            context["discount_assignments"] = PortalDiscountAssignment.objects.select_related("family", "plan", "family__unit")[:50]
            context["families"] = get_member_families_live()
        else:
            context["discount_plans"] = []
            context["discount_assignments"] = []
            context["families"] = ADMIN_MEMBER_FAMILIES
    if page == "reports":
        context["reports"] = ADMIN_REPORTS
    if page == "attendance":
        context["page_title"] = "Review attendance"
        if portal_is_live():
            context.update(_admin_attendance_context(request))
        else:
            attendance_date = get_attendance_date(request)
            context["attendance"] = {**ATTENDANCE_SESSION, "unit": "All units"}
            context["roster"] = ATTENDANCE_ROSTER
            context["attendance_live"] = False
            context["checkin_modes"] = CHECKIN_MODES
            context["medical_alert_types"] = MEDICAL_ALERT_TYPES
            context["show_checkin_panel"] = request.GET.get("checkin") == "1" and request.GET.get("bulk") != "1"
            context["show_bulk_checkin_panel"] = request.GET.get("checkin") == "1" and request.GET.get("bulk") == "1"
            context["show_checkout_panel"] = request.GET.get("checkout") == "1" and request.GET.get("bulk") != "1"
            context["show_bulk_checkout_panel"] = request.GET.get("checkout") == "1" and request.GET.get("bulk") == "1"
            context["attendance_heading"] = "Review attendance"
            context["show_attendance_medical_link"] = False
            context["page_guide_key"] = "admin-attendance"
            context.update(
                _attendance_page_links(
                    reverse("portal_admin_page", kwargs={"page": "attendance"}),
                    attendance_date,
                    show_unit_filter=True,
                    units=[],
                )
            )
        from .page_guides import page_guide_from_context

        context["page_guide"] = page_guide_from_context(context)
    if page == "activity":
        from .activity_log import activity_page_context

        context.update(activity_page_context(request, area="admin"))
        context["page_title"] = "Activity"
        context["page_guide_key"] = "activity"
    return render(request, template, _finalize_admin_context(request, _restrict_ai_page_context(request, context)))


@require_GET
@admin_login_required
def admin_enrollment_report(request):
    if _portal_data_live():
        from .admin_services import get_admin_dashboard_live, get_enrollment_by_unit_live, get_member_families_live

        dashboard = get_admin_dashboard_live()
        enrollment_by_unit = get_enrollment_by_unit_live()
        families = get_member_families_live()
    else:
        dashboard = ADMIN_DASHBOARD
        enrollment_by_unit = ADMIN_ENROLLMENT_BY_UNIT
        families = ADMIN_MEMBER_FAMILIES
    return render(
        request,
        "portal/admin/enrollment_report.html",
        _finalize_admin_context(
            request,
            _portal_context(
                "admin",
                "Organization enrollment summary",
                admin_page_slug="reports",
                dashboard=dashboard,
                enrollment_by_unit=enrollment_by_unit,
                families=families,
            ),
        ),
    )


@require_GET
@admin_login_required
def admin_member_information_report(request):
    from .member_report import member_information_report_bundle

    filters = _member_information_filters(request)
    if _portal_data_live():
        bundle = member_information_report_bundle(filters=filters, admin=True)
    else:
        bundle = {
            "report_rows": [],
            "filter_options": {
                "schools": [],
                "grades": [],
                "programs": [],
                "billing_types": [],
                "payment_plans": [],
                "statuses": [],
                "units": [],
            },
            "generated_date": date.today().strftime("%B %d, %Y"),
        }
    if request.GET.get("format") == "csv":
        return _member_information_csv(bundle["report_rows"], "member-information.csv")
    return render(
        request,
        "portal/staff/member_information_report.html",
        _finalize_admin_context(
            request,
            _portal_context(
                "admin",
                "Member information",
                admin_page_slug="reports",
                page_guide_key="member-information",
                hub_url=reverse("portal_admin_page", kwargs={"page": "reports"}),
                hub_label="Organization reports",
                show_unit_filter=True,
                report_filters=filters,
                **bundle,
            ),
        ),
    )


def _admin_attendance_sheet(request, kind, title, template):
    extras = _attendance_sheet_page_extras(request, kind=kind, admin=True)
    if kind == "weekly" and request.GET.get("format") == "csv":
        return _weekly_attendance_csv(
            extras.get("weekly_rows") or [],
            extras.get("week_days") or [],
            "weekly-attendance.csv",
            present_label=_sheet_present_label(extras.get("care_label")),
        )
    return render(
        request,
        template,
        _finalize_admin_context(
            request,
            _portal_context("admin", title, admin_page_slug="reports", **extras),
        ),
    )


@require_GET
@admin_login_required
def admin_weekly_attendance_report(request):
    return _admin_attendance_sheet(
        request, "weekly", "Weekly attendance summary", "portal/staff/weekly_attendance_report.html"
    )


@require_GET
@admin_login_required
def admin_before_care_report(request):
    from .care_program import before_care_roster_bundle

    filters = _before_care_filters(request)
    if _portal_data_live():
        bundle = before_care_roster_bundle(filters=filters, admin=True)
    else:
        bundle = {
            "report_rows": [],
            "listed_count": 0,
            "generated_date": date.today().strftime("%B %d, %Y"),
            "selected_unit_name": "All units",
            "filter_options": {"units": []},
        }
    if request.GET.get("format") == "csv":
        return _before_care_csv(bundle["report_rows"], "before-care-roster.csv")
    return render(
        request,
        "portal/staff/before_care_report.html",
        _finalize_admin_context(
            request,
            _portal_context(
                "admin",
                "Before care",
                admin_page_slug="reports",
                page_guide_key="before-care",
                hub_url=reverse("portal_admin_page", kwargs={"page": "reports"}),
                hub_label="Organization reports",
                show_unit_filter=True,
                report_filters=filters,
                **bundle,
            ),
        ),
    )


@require_GET
@admin_login_required
def admin_attendance_report(request):
    return _admin_attendance_sheet(
        request, "daily", "Daily attendance sheet", "portal/staff/attendance_report.html"
    )


@require_GET
@admin_login_required
def admin_attendance_blank_daily(request):
    return _admin_attendance_sheet(
        request, "daily-blank", "Daily attendance — blank sheet", "portal/staff/attendance_blank_daily.html"
    )


@require_GET
@admin_login_required
def admin_attendance_blank_weekly(request):
    return _admin_attendance_sheet(
        request, "weekly-blank", "Weekly attendance — blank sheet", "portal/staff/attendance_blank_weekly.html"
    )


@require_GET
@admin_login_required
def admin_application_blank(request):
    from .application_blank import blank_application_page_context

    extras = blank_application_page_context(admin=True)
    return render(
        request,
        "portal/staff/application_blank.html",
        _finalize_admin_context(
            request,
            _portal_context(
                "admin",
                "Application (blank)",
                admin_page_slug="reports",
                **extras,
            ),
        ),
    )


@require_GET
@admin_login_required
def admin_attendance_grade_report(request):
    target = reverse("portal_admin_weekly_attendance_report")
    query = request.GET.urlencode()
    return redirect(f"{target}?{query}" if query else target)


@require_GET
@admin_login_required
def admin_emergency_contact_report(request):
    filters = _emergency_contact_filters(request)
    bundle = _emergency_contact_report_bundle(filters=filters, admin=True)
    from .admin_reports import unit_options

    return render(
        request,
        "portal/staff/emergency_contact_report.html",
        _finalize_admin_context(
            request,
            _portal_context(
                "admin",
                "Emergency contact list",
                admin_page_slug="reports",
                page_guide_key="emergency-contacts",
                hub_url=reverse("portal_admin_page", kwargs={"page": "reports"}),
                hub_label="Organization reports",
                show_unit_filter=True,
                unit_choices=unit_options() if _portal_data_live() else [
                    (item["slug"], item["name"]) for item in bundle["filter_options"].get("units") or []
                ],
                report_filters=filters,
                **bundle,
            ),
        ),
    )


@require_GET
@admin_login_required
def admin_owed_weeks_report(request):
    from .owed_weeks import owed_weeks_csv_response, owed_weeks_report

    filters = _owed_weeks_filters(request)
    if _portal_data_live():
        report = owed_weeks_report(filters, admin=True)
    else:
        report = {
            "rows": [],
            "programs": [],
            "units": [],
            "summary": "No live data in preview mode.",
            "late_fee_amount": "15.00",
            "outstanding": "0.00",
        }
    if request.GET.get("format") == "csv":
        return owed_weeks_csv_response(report)
    return render(
        request,
        "portal/admin/owed_weeks_report.html",
        _finalize_admin_context(
            request,
            _portal_context(
                "admin",
                "Who still owes — by week",
                admin_page_slug="reports",
                page_guide_key="owed-weeks",
                hub_url=reverse("portal_admin_page", kwargs={"page": "reports"}),
                hub_label="Organization reports",
                show_unit_filter=True,
                report_filters=filters,
                report=report,
            ),
        ),
    )


@require_GET
@admin_login_required
def admin_four_cs_payout_report(request):
    from .four_cs_report import four_cs_payout_csv_response, four_cs_payout_report_bundle

    filters = _four_cs_payout_filters(request)
    if _portal_data_live():
        bundle = four_cs_payout_report_bundle(filters=filters, admin=True)
    else:
        bundle = _empty_four_cs_payout_bundle("No live data in preview mode.")
    if request.GET.get("format") == "csv":
        return four_cs_payout_csv_response(bundle)
    return render(
        request,
        "portal/staff/four_cs_payout_report.html",
        _finalize_admin_context(
            request,
            _portal_context(
                "admin",
                "4Cs expected amounts",
                admin_page_slug="reports",
                page_guide_key="four-cs-payout",
                hub_url=reverse("portal_admin_page", kwargs={"page": "reports"}),
                hub_label="Organization reports",
                show_unit_filter=True,
                report_filters=filters,
                **bundle,
            ),
        ),
    )


@require_GET
@admin_login_required
def admin_financial_report(request):
    if _portal_data_live():
        from .admin_services import get_admin_dashboard_live, get_member_families_live

        families = get_member_families_live()
        dashboard = get_admin_dashboard_live()
    else:
        families = ADMIN_MEMBER_FAMILIES
        dashboard = ADMIN_DASHBOARD
    overdue = [f for f in families if float(f.get("balance", "0") or 0) > 0]
    return render(
        request,
        "portal/admin/financial_report.html",
        _finalize_admin_context(
            request,
            _portal_context(
                "admin",
                "Cross-unit financial summary",
                admin_page_slug="reports",
                families=families,
                overdue_families=overdue,
                dashboard=dashboard,
            ),
        ),
    )


@require_GET
@admin_login_required
def admin_member_policies_print(request):
    from .staff_services import get_family_policies_for_staff

    families_data = []
    if _portal_data_live():
        from .admin_services import get_member_policy_summaries_live

        for summary in get_member_policy_summaries_live():
            data = get_family_policies_for_staff(summary["slug"])
            if data:
                families_data.append(data)
    else:
        for summary in get_member_policy_summaries(ADMIN_MEMBER_FAMILIES):
            data = get_family_policies(summary["slug"])
            if data:
                families_data.append(data)
    return render(
        request,
        "portal/admin/member_policies_print.html",
        _finalize_admin_context(
            request,
            _portal_context(
                "admin",
                "Member policies — print all",
                families_data=families_data,
                print_scope="All units",
                policies_per_child=POLICIES_PER_CHILD,
            ),
        ),
    )


PARENT_PREVIEW_TEMPLATES = {
    "dashboard": "portal/parent/dashboard.html",
    "profile": "portal/parent/profile.html",
    "applications": "portal/parent/applications.html",
    "policies": "portal/parent/policies.html",
    "billing": "portal/parent/billing.html",
    "receipts": "portal/parent/receipts.html",
    "drop-in": "portal/parent/drop_in.html",
    "drop-off": "portal/parent/drop_off.html",
    "field-trips": "portal/parent/field_trips.html",
    "account": "portal/parent/account.html",
    "tax-statements": "portal/parent/tax_statements.html",
    "support": "portal/support/support.html",
    "contact-us": "portal/parent/contact.html",
    "emergency-contacts": "portal/parent/emergency_contacts.html",
    "help": "portal/parent/help.html",
}


@require_GET
@admin_login_required
def admin_parent_preview(request, family_slug, page="dashboard"):
    """Admin troubleshooting view — browse parent portal pages with sensitive data masked."""
    from enrollment.models import EnrollmentApplication

    from .models import PortalFamily, PortalParentAccount
    from enrollment.portal_integration import parent_application_list_items
    from .parent_services import (
        build_parent_preview_live,
        get_account_live,
        get_drop_in_live,
        get_parent_announcement_live,
        get_parent_policy_data_live,
        get_receipts_live,
        get_tax_eligibility_live,
    )

    template = PARENT_PREVIEW_TEMPLATES.get(page)
    if not template:
        return render(request, "portal/404.html", status=404)

    from .member_admin import resolve_family
    from .support_view import (
        mask_billing_card_mentions,
        mask_parent_account_cards,
        mask_receipt_card_mentions,
        start_support_view,
    )

    family = resolve_family(family_slug=family_slug, family_id=_family_id_from_request(request) or None)
    if _portal_data_live() and not family:
        messages.error(request, "Family not found.")
        return redirect("portal_admin_page", page="families")
    if _portal_data_live() and family:
        account = PortalParentAccount.objects.filter(family=family).select_related("user").first()
        preview = build_parent_preview_live(family, account)
        account_data = mask_parent_account_cards(get_account_live(account) if account else {})
        if request.user.is_authenticated:
            start_support_view(family, request.user)
        context = _portal_context(
            "parent",
            page.replace("-", " ").title(),
            admin_page_slug="communications",
            admin_support_preview=True,
            admin_preview_family_slug=family.slug,
            admin_preview_family_id=family.pk,
            hide_card_details=True,
            parent_preview=preview,
            parent_page_slug=page,
            parent_pay_query="",
            parent_announcement=get_parent_announcement_live(family),
            receipts=mask_receipt_card_mentions(get_receipts_live(family) if account else []),
            drop_in=get_drop_in_live(account) if account else {},
            account=account_data,
            policy_data=get_parent_policy_data_live(family),
            policies_per_child=POLICIES_PER_CHILD,
            parent_stripe_enabled=False,
            parent_authenticated=True,
            portal_live=False,
            parent_avatar={
                "initials": family.name[:2].upper(),
                "photo_url": "",
                "display_name": family.primary_contact or family.name,
            },
            parent_can_manage_photo=False,
            pending_profile_changes=get_pending_profile_changes(account) if account else [],
            preview_family_name=family.name,
            parent_preview_key=preview_key_for_family(family),
        )
        context.update(
            _family_neighbor_nav(
                request,
                "admin",
                family.slug,
                "parentview",
                family.pk,
                parent_page=page,
            )
        )
        if page == "billing":
            context["billing"] = mask_billing_card_mentions(preview["billing"])
        if page == "profile":
            context["profile"] = preview["profile"]
        if page == "dashboard":
            context["dashboard"] = preview["dashboard"]
        if page == "field-trips":
            from .field_trip_services import get_family_field_trips

            context["field_trips"] = get_family_field_trips(family)
        from .drop_off_services import family_has_drop_off, parent_drop_off_page

        context["show_drop_off_tab"] = family_has_drop_off(family)
        if page == "drop-off":
            if not context["show_drop_off_tab"]:
                return render(request, "portal/404.html", status=404)
            selected = None
            raw_date = request.GET.get("date")
            if raw_date:
                try:
                    selected = date.fromisoformat(raw_date)
                except ValueError:
                    selected = None
            context["drop_off"] = parent_drop_off_page(family, selected)
        if page == "applications" and account:
            context["parent_applications"] = parent_application_list_items(account.family)
        if page == "policies":
            _attach_parent_policy_print_urls(context["policy_data"])
            context["policies_signed_count"] = context["policy_data"]["signed_count"]
            context["policies_total"] = context["policy_data"]["total_count"]
        if page == "tax-statements":
            context["tax_settings"] = TAX_STATEMENT_SETTINGS
            context["tax_eligibility"] = get_tax_eligibility_live(family)
        if page == "support":
            context = _support_context(
                "parent",
                "Support",
                request,
                preview_family=family.slug,
                family=family,
                base_context=context,
            )
            context["admin_support_preview"] = True
            context["admin_preview_family_slug"] = family.slug
            context["admin_preview_family_id"] = family.pk
            context["hide_card_details"] = True
            context["parent_page_slug"] = "support"
            context["portal_area"] = "parent"
            context["preview_family_name"] = family.name
            context.update(
                _family_neighbor_nav(
                    request,
                    "admin",
                    family.slug,
                    "parentview",
                    family.pk,
                    parent_page=page,
                )
            )
        if page == "contact-us":
            context.update(_parent_contact_page_extras(request, account))
        if page == "emergency-contacts":
            context.update(_parent_emergency_contacts_extras(request, context))
        return render(request, template, _attach_parent_ui(request, context, family=family))

    preview_key = {"jacobs": "private-pay", "martinez": "4cs", "williams": "scholarship"}.get(family_slug, "private-pay")
    request.GET = request.GET.copy()
    request.GET["pay"] = preview_key
    context = _parent_context(
        request,
        page.replace("-", " ").title(),
        page_slug=page,
        admin_support_preview=True,
        admin_preview_family_slug=family_slug,
        preview_family_name=family_slug.title(),
        hide_card_details=True,
        portal_live=False,
    )
    context["account"] = mask_parent_account_cards(context.get("account") or {})
    context["receipts"] = mask_receipt_card_mentions(context.get("receipts") or [])
    context["parent_stripe_enabled"] = False
    if page == "billing":
        context["billing"] = mask_billing_card_mentions(context["parent_preview"]["billing"])
    if page == "profile":
        context["profile"] = context["parent_preview"]["profile"]
    if page == "dashboard":
        context["dashboard"] = context["parent_preview"]["dashboard"]
    if page == "support":
        context = _support_context(
            "parent",
            "Support",
            request,
            preview_family=family_slug,
            base_context=context,
        )
        context["admin_support_preview"] = True
        context["admin_preview_family_slug"] = family_slug
        context["parent_page_slug"] = "support"
        context["hide_card_details"] = True
        context["portal_live"] = False
    if page == "contact-us":
        context.update(_parent_contact_page_extras(request))
    if page == "emergency-contacts":
        context.update(_parent_emergency_contacts_extras(request, context))
    context.update(
        _family_neighbor_nav(
            request,
            "admin",
            family_slug,
            "parentview",
            _family_id_from_request(request) or None,
            parent_page=page,
        )
    )
    return render(request, template, _attach_parent_ui(request, context))


@require_GET
@admin_login_required
def admin_parent_preview_sample(request, page="dashboard"):
    """Open the demo parent portal so admins can check updates without a parent login."""
    template = PARENT_PREVIEW_TEMPLATES.get(page)
    if not template:
        return render(request, "portal/404.html", status=404)
    request.GET = request.GET.copy()
    request.GET["pay"] = request.GET.get("pay") or "private-pay"
    context = _parent_context(
        request,
        page.replace("-", " ").title(),
        page_slug=page,
        admin_support_preview=True,
        admin_preview_sample=True,
        hide_card_details=True,
        preview_family_name="Sample parent portal",
        portal_live=False,
    )
    from .support_view import mask_billing_card_mentions, mask_parent_account_cards, mask_receipt_card_mentions

    context["account"] = mask_parent_account_cards(context.get("account") or {})
    context["receipts"] = mask_receipt_card_mentions(context.get("receipts") or [])
    context["parent_stripe_enabled"] = False
    context["admin_preview_family_slug"] = ""
    if page == "billing":
        context["billing"] = mask_billing_card_mentions(context["parent_preview"]["billing"])
    if page == "profile":
        context["profile"] = context["parent_preview"]["profile"]
    if page == "dashboard":
        context["dashboard"] = context["parent_preview"]["dashboard"]
    if page == "contact-us":
        context.update(_parent_contact_page_extras(request))
    if page == "emergency-contacts":
        context.update(_parent_emergency_contacts_extras(request, context))
    return render(request, template, _attach_parent_ui(request, context))


@require_POST
@admin_login_required_post
def admin_practice_parent_open(request):
    from .practice_parent import practice_parent_available, start_practice_parent_session

    if not practice_parent_available():
        messages.error(
            request,
            "Practice parent is off. Turn it on under Settings → Billing permissions, or set ALLOW_PORTAL_PRACTICE=True locally.",
        )
        return redirect("portal_admin_page", page="communications")
    account = start_practice_parent_session(request)
    messages.success(
        request,
        f"Practice parent — {account.family.name}. Test payments only, not a real family.",
    )
    return redirect("portal_parent_page", page="dashboard")


@require_POST
def admin_practice_parent_end(request):
    from .practice_parent import restore_admin_from_practice

    if restore_admin_from_practice(request):
        messages.success(request, "Back in portal admin. Practice parent is closed.")
        return redirect("portal_admin_page", page="dashboard")
    messages.info(request, "Practice parent session ended.")
    return redirect("portal_admin_login")


@require_POST
@admin_login_required_post
def admin_practice_parent_toggle(request):
    from .models import PortalOrgSetting
    from .practice_parent import ensure_practice_parent_account

    if not _admin_needs_live_for_practice(request):
        return redirect("portal_admin_page", page="billing-permissions")
    setting = PortalOrgSetting.load()
    setting.practice_parent_enabled = request.POST.get("practice_parent_enabled") == "on"
    setting.save(update_fields=["practice_parent_enabled"])
    if setting.practice_parent_enabled:
        ensure_practice_parent_account()
        messages.success(request, "Practice parent is on. Open it from Parent comms or the header.")
    else:
        messages.success(request, "Practice parent is off. The sandbox family is unchanged.")
    return redirect("portal_admin_page", page="billing-permissions")


def _admin_needs_live_for_practice(request):
    from .attendance_service import portal_is_live

    if not portal_is_live():
        messages.error(request, "Portal admin saves are disabled in preview mode.")
        return False
    return True


@require_http_methods(["GET", "POST"])
@admin_login_required
def admin_parent_preview_end(request, family_slug):
    from .member_admin import resolve_family
    from .support_view import end_support_view

    family = resolve_family(
        family_slug=family_slug,
        family_id=request.POST.get("family_id") or _family_id_from_request(request) or None,
    )
    if family:
        end_support_view(family)
        messages.success(request, f"Ended the parent-portal support view for {family.name}.")
        return redirect("portal_admin_family_detail", family_slug=family.slug)
    messages.error(request, "Family not found.")
    return redirect("portal_admin_page", page="families")


@require_POST
@staff_or_admin_login_required_post
def staff_attendance_checkin(request):
    attendance_date = get_attendance_date(request)
    child_id = request.POST.get("child_id")
    _unit, program, redirect_response = _attendance_program_or_redirect(
        request, attendance_date, child_id=child_id
    )
    if redirect_response:
        return redirect_response
    method = request.POST.get("method", "Staff")
    note = request.POST.get("note", "")
    check_in_time = parse_time_input(request.POST.get("check_in_time"))
    from .care_program import normalize_care_filter

    care = normalize_care_filter(request.POST.get("care") or request.GET.get("care"))
    try:
        record = check_in_child(child_id, program, attendance_date, check_in_time, method, note, care=care)
        from .attendance_service import format_time_display as _format_time_display

        messages.success(
            request,
            f"Checked in {record.child.name} at {_format_time_display(record.check_in_time)}.",
        )
        from .activity_log import log_activity

        log_activity(
            request,
            action="attendance",
            action_label="Marked present",
            object_type="child",
            object_label=record.child.name,
            details=str(attendance_date),
        )
    except Exception as exc:
        messages.error(request, str(exc))
    return attendance_redirect(request, attendance_date)


@require_POST
@staff_or_admin_login_required_post
def staff_attendance_checkout(request):
    attendance_date = get_attendance_date(request)
    child_id = request.POST.get("child_id")
    _unit, program, redirect_response = _attendance_program_or_redirect(
        request, attendance_date, child_id=child_id
    )
    if redirect_response:
        return redirect_response
    check_out_time = parse_time_input(request.POST.get("check_out_time"))
    from .care_program import normalize_care_filter

    care = normalize_care_filter(request.POST.get("care") or request.GET.get("care"))
    try:
        record = check_out_child(child_id, program, attendance_date, check_out_time, care=care)
        messages.success(request, f"Checked out {record.child.name}.")
        from .activity_log import log_activity

        log_activity(
            request,
            action="attendance",
            action_label="Checked out",
            object_type="child",
            object_label=record.child.name,
            details=str(attendance_date),
        )
    except Exception as exc:
        messages.error(request, str(exc))
    return attendance_redirect(request, attendance_date)


@require_POST
@staff_or_admin_login_required_post
def staff_attendance_absent(request):
    attendance_date = get_attendance_date(request)
    child_id = request.POST.get("child_id")
    _unit, program, redirect_response = _attendance_program_or_redirect(
        request, attendance_date, child_id=child_id
    )
    if redirect_response:
        return redirect_response
    note = request.POST.get("note", "")
    from .care_program import normalize_care_filter

    care = normalize_care_filter(request.POST.get("care") or request.GET.get("care"))
    try:
        record = mark_absent(child_id, program, attendance_date, note, care=care)
        messages.success(request, f"Marked {record.child.name} absent.")
        from .activity_log import log_activity

        log_activity(
            request,
            action="attendance",
            action_label="Marked absent",
            object_type="child",
            object_label=record.child.name,
            details=str(attendance_date),
        )
    except Exception as exc:
        messages.error(request, str(exc))
    return attendance_redirect(request, attendance_date)


@require_POST
@staff_or_admin_login_required_post
def staff_attendance_undo_absent(request):
    attendance_date = get_attendance_date(request)
    child_id = request.POST.get("child_id")
    _unit, program, redirect_response = _attendance_program_or_redirect(
        request, attendance_date, child_id=child_id
    )
    if redirect_response:
        return redirect_response
    from .care_program import normalize_care_filter

    care = normalize_care_filter(request.POST.get("care") or request.GET.get("care"))
    try:
        record = undo_absent(child_id, program, attendance_date, care=care)
        messages.success(request, f"{record.child.name} marked as expected again.")
    except Exception as exc:
        messages.error(request, str(exc))
    return attendance_redirect(request, attendance_date)


def _attendance_next_or_redirect(request, attendance_date):
    next_url = (request.POST.get("next") or "").strip()
    if next_url.startswith("/") and not next_url.startswith("//"):
        from django.shortcuts import redirect

        return redirect(next_url)
    return attendance_redirect(request, attendance_date)


@require_POST
@staff_or_admin_login_required_post
def staff_attendance_mark(request):
    """Save one weekly/daily sheet check as before-care or after-care for that filter."""
    from .attendance_service import set_session_present
    from .care_program import (
        apps_by_family_for_children,
        attendance_session_label,
        child_can_save_attendance_session,
        normalize_care_filter,
    )
    from .member_report import _match_apps_for_child
    from .models import PortalChild

    attendance_date = get_attendance_date(request)
    child_id = request.POST.get("child_id")
    care = normalize_care_filter(request.POST.get("care") or request.GET.get("care"))
    present = (request.POST.get("present") or "").strip().lower() in {"1", "true", "yes", "on"}
    _unit, program, redirect_response = _attendance_program_or_redirect(
        request, attendance_date, child_id=child_id
    )
    if redirect_response:
        next_url = (request.POST.get("next") or "").strip()
        if next_url.startswith("/") and not next_url.startswith("//"):
            from django.shortcuts import redirect

            return redirect(next_url)
        return redirect_response
    try:
        child = PortalChild.objects.select_related("family", "unit").get(pk=child_id, is_active=True)
        apps = _match_apps_for_child(child, apps_by_family_for_children([child]).get(child.family_id, []))
        if not child_can_save_attendance_session(child, apps, care):
            messages.error(request, f"{child.name} is not on {attendance_session_label(care)}.")
            return _attendance_next_or_redirect(request, attendance_date)
        record = set_session_present(child, program, attendance_date, care, present)
        session_label = attendance_session_label(care)
        if present and record:
            messages.success(request, f"Marked {record.child.name} present for {session_label}.")
        else:
            messages.success(request, f"Cleared {child.name} for {session_label}.")
        from .activity_log import log_activity

        log_activity(
            request,
            action="attendance",
            action_label=f"Marked {'present' if present else 'not present'} ({session_label})",
            object_type="child",
            object_label=child.name,
            details=str(attendance_date),
        )
    except Exception as exc:
        messages.error(request, str(exc))
    return _attendance_next_or_redirect(request, attendance_date)


def _block_parent_attendance_delete(view_func):
    from functools import wraps

    from django.http import HttpResponseForbidden

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        from .parent_auth import get_parent_account
        from .staff_auth import get_staff_account

        if get_parent_account(request.user) and not get_staff_account(request.user):
            return HttpResponseForbidden("Parents cannot delete attendance.")
        return view_func(request, *args, **kwargs)

    return wrapper


@require_POST
@_block_parent_attendance_delete
@staff_or_admin_login_required_post
def staff_attendance_delete(request):
    """Remove a saved attendance mark. Portal admin always; others need the flag."""
    from django.http import HttpResponseForbidden

    from .activity_log import log_activity, require_delete_reason
    from .attendance_service import delete_attendance_records, portal_is_live
    from .care_program import attendance_session_label, normalize_care_filter
    from .models import PortalActivityEvent, PortalChild
    from .parent_auth import get_parent_account
    from .staff_auth import (
        can_delete_attendance,
        get_staff_account,
        is_admin_portal_authenticated,
    )
    from .unit_visibility import child_belongs_to_unit

    if get_parent_account(request.user) and not get_staff_account(request.user):
        return HttpResponseForbidden("Parents cannot delete attendance.")

    account = get_staff_account(request.user)
    area = "admin" if is_admin_portal_authenticated(request) else "staff"
    if not can_delete_attendance(account, portal_area=area, user=request.user):
        return HttpResponseForbidden("You do not have permission to delete attendance.")

    attendance_date = get_attendance_date(request)
    if not portal_is_live():
        messages.error(request, "Attendance cannot be deleted in preview mode.")
        return _attendance_next_or_redirect(request, attendance_date)

    try:
        reason = require_delete_reason(request)
    except ValueError as exc:
        messages.error(request, str(exc))
        return _attendance_next_or_redirect(request, attendance_date)

    child_id = request.POST.get("child_id")
    raw_care = (request.POST.get("care") or "").strip().lower()
    if raw_care in {"both", "all"}:
        care = "both"
        session_label = "before-care and after-care"
    else:
        care = normalize_care_filter(raw_care)
        session_label = attendance_session_label(care)

    child = (
        PortalChild.objects.select_related("family", "unit", "family__unit").filter(pk=child_id).first()
    )
    if not child:
        messages.error(request, "Child not found.")
        return _attendance_next_or_redirect(request, attendance_date)

    if area == "staff":
        unit = _staff_unit(request)
        if unit and not child_belongs_to_unit(child, unit):
            return HttpResponseForbidden("You can only delete attendance for children at your unit.")

    deleted = delete_attendance_records(child, attendance_date, care)
    if not deleted:
        messages.info(
            request,
            f"No attendance record to delete for {child.name} on {attendance_date.isoformat()}.",
        )
        return _attendance_next_or_redirect(request, attendance_date)

    messages.success(
        request,
        f"Deleted {session_label} attendance for {child.name} on {attendance_date.isoformat()}.",
    )
    child_unit = getattr(child, "unit", None) or getattr(child.family, "unit", None)
    log_activity(
        request,
        action=PortalActivityEvent.ACTION_DELETE,
        action_label="Deleted attendance",
        object_type="attendance",
        object_label=child.name,
        details=f"{attendance_date.isoformat()} · {session_label}",
        delete_reason=reason,
        unit=child_unit,
    )
    return _attendance_next_or_redirect(request, attendance_date)


@require_POST
@staff_or_admin_login_required_post
def staff_attendance_bulk_checkin(request):
    attendance_date = get_attendance_date(request)
    default_unit, default_program = _resolve_attendance_scope(request)
    child_ids = request.POST.getlist("child_ids")
    method = request.POST.get("method", "Staff")
    count = 0
    for child_id in child_ids:
        program = default_program
        if program is None:
            _unit, program = _resolve_attendance_scope(request, child_id=child_id)
        if not program:
            continue
        time_value = request.POST.get(f"check_in_time_{child_id}") or request.POST.get("program_time")
        from .care_program import normalize_care_filter

        care = normalize_care_filter(request.POST.get("care") or request.GET.get("care"))
        try:
            check_in_child(
                child_id, program, attendance_date, parse_time_input(time_value), method, care=care
            )
            count += 1
        except Exception:
            continue
    messages.success(request, f"Checked in {count} child{'ren' if count != 1 else ''}.")
    return attendance_redirect(request, attendance_date)


@require_POST
@staff_or_admin_login_required_post
def staff_attendance_bulk_checkout(request):
    attendance_date = get_attendance_date(request)
    default_unit, default_program = _resolve_attendance_scope(request)
    child_ids = request.POST.getlist("child_ids")
    count = 0
    for child_id in child_ids:
        program = default_program
        if program is None:
            _unit, program = _resolve_attendance_scope(request, child_id=child_id)
        if not program:
            continue
        time_value = request.POST.get(f"check_out_time_{child_id}") or request.POST.get("program_time")
        from .care_program import normalize_care_filter

        care = normalize_care_filter(request.POST.get("care") or request.GET.get("care"))
        try:
            check_out_child(child_id, program, attendance_date, parse_time_input(time_value), care=care)
            count += 1
        except Exception:
            continue
    messages.success(request, f"Checked out {count} child{'ren' if count != 1 else ''}.")
    return attendance_redirect(request, attendance_date)
