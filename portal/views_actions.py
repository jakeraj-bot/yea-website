import logging
from datetime import date

from django.contrib import messages
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_time
from django.views.decorators.http import require_http_methods, require_POST

from .parent_auth import parent_login_required_post
from .staff_auth import admin_login_required_post, staff_login_required_post, staff_or_admin_login_required_post

from .attendance_service import portal_is_live, get_unit
from .live_services import (
    create_incident_live,
    create_message_thread_live,
    create_support_ticket_live,
    reply_support_ticket_live,
    save_announcement_live,
    save_newsletter_live,
    send_team_message_live,
)


PREVIEW_FAMILY_SLUG = {
    "private-pay": "jacobs",
    "4cs": "martinez",
    "scholarship": "williams",
}


def _needs_live(request):
    if not portal_is_live():
        messages.error(request, "This action is not available in design preview mode.")
        return False
    return True


def _admin_needs_live(request):
    if not portal_is_live():
        messages.error(request, "Portal admin saves are disabled in preview mode.")
        return False
    return True


def _family_id_param(request):
    return request.POST.get("family_id") or request.GET.get("id") or request.GET.get("family_id")


def _with_family_id(url, family):
    if not family:
        return url
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}id={family.pk}"


def _portal_next_url(request, fallback):
    nxt = (request.POST.get("next") or "").strip()
    if nxt.startswith("/portal/"):
        return nxt
    return fallback


def _posted_agency_profile(request, area):
    from .models import PortalAgencyProfile
    from .staff_auth import resolve_staff_unit

    qs = PortalAgencyProfile.objects.select_related("family", "child", "unit")
    if area != "admin":
        unit = resolve_staff_unit(request)
        if not unit:
            return None
        qs = qs.filter(unit=unit)
    return qs.filter(pk=request.POST.get("profile_id")).first()


def _log_activity(request, action, **kwargs):
    from .activity_log import log_activity

    try:
        log_activity(request, action=action, **kwargs)
    except Exception:
        pass


def _require_delete_reason(request):
    from .activity_log import require_delete_reason

    return require_delete_reason(request)


def _unauthenticated_portal_redirect(request):
    from django.conf import settings

    from .staff_auth import get_portal_auth

    area = get_portal_auth(request)
    if area == "admin":
        login_url = getattr(settings, "PORTAL_ADMIN_LOGIN_URL", "/portal/admin/login/")
    elif area == "staff":
        login_url = getattr(settings, "PORTAL_STAFF_LOGIN_URL", "/portal/staff/login/")
    else:
        login_url = getattr(settings, "PORTAL_PARENT_LOGIN_URL", "/portal/login/")
    return redirect(f"{login_url}?next={request.get_full_path()}")


def _resolve_support_actor(request):
    """Trusted identity for support and team messages. Never from POST."""
    from .parent_auth import get_parent_account, portal_preview_mode
    from .staff_auth import get_portal_auth, get_staff_account, resolve_internal_portal_area

    if portal_preview_mode():
        return None
    area = resolve_internal_portal_area(request)
    if area in ("admin", "staff"):
        account = get_staff_account(request.user)
        if not account:
            return None
        return {"kind": area, "staff": account, "parent": None}
    if (
        request.user.is_authenticated
        and get_parent_account(request.user)
        and get_portal_auth(request) == "parent"
    ):
        return {"kind": "parent", "staff": None, "parent": get_parent_account(request.user)}
    return None


def _support_ticket_for_actor(ticket_id, actor):
    from .models import SupportTicket
    from .staff_auth import staff_accessible_units

    ticket = (
        SupportTicket.objects.select_related("family", "unit")
        .filter(ticket_id=ticket_id)
        .first()
    )
    if not ticket or not actor:
        return None
    if actor["kind"] == "parent":
        family = actor["parent"].family
        if ticket.family_id == family.pk:
            return ticket
        if ticket.from_area == "parent" and ticket.preview_family_slug == family.slug:
            return ticket
        return None
    if actor["kind"] == "admin":
        return ticket
    units = staff_accessible_units(actor["staff"].user)
    if units.filter(pk=ticket.unit_id).exists():
        return ticket
    return None


def _team_thread_for_actor(thread_id, actor):
    from .models import MessageThread
    from .staff_auth import staff_accessible_units

    thread = MessageThread.objects.select_related("unit").filter(legacy_id=thread_id).first()
    if not thread or not actor or actor["kind"] == "parent":
        return None
    if actor["kind"] == "admin":
        return thread
    units = staff_accessible_units(actor["staff"].user)
    if units.filter(pk=thread.unit_id).exists():
        return thread
    return None


def _require_4cs_write(request):
    """Login, billing visibility, and session area for 4Cs record writes."""
    from django.conf import settings

    from .parent_auth import portal_preview_mode
    from .staff_auth import (
        is_admin_portal_authenticated,
        resolve_internal_portal_area,
        staff_billing_forbidden,
    )

    if portal_preview_mode():
        return "admin" if is_admin_portal_authenticated(request) else "staff", None
    area = resolve_internal_portal_area(request)
    if not area:
        login_url = getattr(settings, "PORTAL_STAFF_LOGIN_URL", "/portal/staff/login/")
        return None, redirect(f"{login_url}?next={request.get_full_path()}")
    if area != "admin":
        blocked = staff_billing_forbidden(request, portal_area=area)
        if blocked:
            return None, blocked
    return area, None


def _membership_charge_from_request(request):
    from enrollment.application_review import parse_member_start_date, parse_membership_amount

    amount = None
    if "membership_amount" in request.POST:
        amount = parse_membership_amount(request.POST.get("membership_amount"))
    return {
        "membership_amount": amount,
        "membership_description": request.POST.get("membership_description", ""),
        "start_date": parse_member_start_date(request.POST.get("member_start_date"), required=True),
        "require_start_date": True,
    }


def _add_after_school_from_review(request, app, area):
    from enrollment.add_program import can_add_after_school_for_application, create_after_school_from_application

    if not can_add_after_school_for_application(app):
        raise ValueError("After-care is already on file for this child, or is not available.")
    new_app = create_after_school_from_application(
        app,
        program_location=request.POST.get("program_location", "").strip() or None,
    )
    child_name = f"{app.student_first_name} {app.student_last_name}".strip()
    messages.success(
        request,
        f"After-care added for {child_name} from their existing record. No new application was required. "
        "They are in the after-school review queue. Before-care waitlist is unchanged.",
    )
    detail_name = "portal_admin_application_detail" if area == "admin" else "portal_staff_application_detail"
    fallback = reverse(detail_name, kwargs={"app_slug": str(new_app.reference)})
    return redirect(_portal_next_url(request, fallback))


def _application_after_review_url(area, app, action, unit=None):
    from enrollment.portal_integration import next_reviewable_application

    if action == "waitlist":
        nxt = next_reviewable_application(app, unit=unit)
        if nxt:
            name = "portal_admin_application_detail" if area == "admin" else "portal_staff_application_detail"
            return reverse(name, kwargs={"app_slug": str(nxt.reference)})
        list_name = "portal_admin_page" if area == "admin" else "portal_staff_page"
        return reverse(list_name, kwargs={"page": "waitlist"})
    if action in {"approve", "reject"}:
        nxt = next_reviewable_application(app, unit=unit)
        if nxt:
            name = "portal_admin_application_detail" if area == "admin" else "portal_staff_application_detail"
            return reverse(name, kwargs={"app_slug": str(nxt.reference)})
        list_name = "portal_admin_page" if area == "admin" else "portal_staff_page"
        return reverse(list_name, kwargs={"page": "applications"})
    name = "portal_admin_application_detail" if area == "admin" else "portal_staff_application_detail"
    return reverse(name, kwargs={"app_slug": str(app.reference)})


@require_POST
@staff_login_required_post
def staff_incident_save(request):
    if not _needs_live(request):
        return redirect("portal_staff_page", page="incidents")
    parent_notified = request.POST.get("parent_notified") == "yes"
    notified_time = parse_time(request.POST.get("parent_notified_time") or "") if parent_notified else None
    try:
        incident = create_incident_live(
            {
                "child_name": request.POST.get("child_name"),
                "date": parse_date(request.POST.get("date")),
                "time": parse_time(request.POST.get("time") or ""),
                "incident_type": request.POST.get("incident_type"),
                "severity": request.POST.get("severity"),
                "summary": request.POST.get("summary"),
                "location": request.POST.get("location", ""),
                "details": request.POST.get("details", ""),
                "follow_up": request.POST.get("follow_up", ""),
                "parent_notified": parent_notified,
                "parent_notified_time": notified_time,
            }
        )
        messages.success(request, f"Saved incident for {incident['child']}.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_staff_page", page="incidents")


@require_POST
def support_ticket_create(request):
    from .staff_auth import resolve_staff_unit, staff_actor_label

    actor = _resolve_support_actor(request)
    if not actor:
        return _unauthenticated_portal_redirect(request)
    if not _needs_live(request):
        return redirect("portal_home")
    area = actor["kind"]
    family = None
    preview_family = ""
    unit = None
    if area == "parent":
        family = actor["parent"].family
        preview_family = family.slug
        unit = family.unit
        from_name = actor["parent"].user.get_full_name() or family.primary_contact or "Parent"
        role = "Parent"
        from_detail = family.name
    else:
        unit = resolve_staff_unit(request)
        from_name, role = staff_actor_label(actor["staff"], area)
        from_detail = actor["staff"].role or ""
    try:
        create_support_ticket_live(
            area,
            preview_family,
            {
                "subject": request.POST.get("subject"),
                "body": request.POST.get("body"),
                "category": request.POST.get("category", "other"),
                "from_name": from_name,
                "from_detail": from_detail,
                "role": role,
            },
            files=request.FILES.getlist("attachments"),
            unit=unit,
            family=family,
        )
        messages.success(request, "Support ticket submitted.")
    except Exception as exc:
        messages.error(request, str(exc))
    if area == "parent":
        return redirect(reverse("portal_parent_page", kwargs={"page": "support"}))
    if area == "admin":
        return redirect("portal_admin_page", page="support")
    return redirect("portal_staff_page", page="support")


@require_POST
def support_ticket_reply(request):
    from .staff_auth import staff_actor_label

    actor = _resolve_support_actor(request)
    if not actor:
        return _unauthenticated_portal_redirect(request)
    ticket_id = request.POST.get("ticket_id")
    if not _needs_live(request):
        return redirect("portal_home")
    ticket = _support_ticket_for_actor(ticket_id, actor)
    if not ticket:
        messages.error(request, "Support ticket not found.")
        if actor["kind"] == "parent":
            return redirect(reverse("portal_parent_page", kwargs={"page": "support"}))
        if actor["kind"] == "admin":
            return redirect("portal_admin_page", page="support")
        return redirect("portal_staff_page", page="support")
    is_admin = actor["kind"] == "admin"
    if actor["kind"] == "parent":
        author = actor["parent"].user.get_full_name() or actor["parent"].family.primary_contact or "Parent"
        role = "Parent"
    else:
        author, role = staff_actor_label(actor["staff"], actor["kind"])
    try:
        reply_support_ticket_live(
            ticket.ticket_id,
            request.POST.get("body", ""),
            is_admin=is_admin,
            author=author,
            role=role,
            files=request.FILES.getlist("attachments"),
        )
        messages.success(request, "Reply sent.")
    except Exception as exc:
        messages.error(request, str(exc))
    if actor["kind"] == "parent":
        url = reverse("portal_parent_page", kwargs={"page": "support"})
        if ticket_id:
            url = f"{url}?ticket={ticket_id}"
        return redirect(url)
    if actor["kind"] == "admin":
        return redirect(f"{reverse('portal_admin_page', kwargs={'page': 'support'})}?ticket={ticket_id}")
    return redirect(f"{reverse('portal_staff_page', kwargs={'page': 'support'})}?ticket={ticket_id}")


@require_POST
def team_message_send(request):
    from .staff_auth import resolve_staff_unit, staff_actor_label

    actor = _resolve_support_actor(request)
    if not actor:
        return _unauthenticated_portal_redirect(request)
    if actor["kind"] == "parent":
        from django.http import HttpResponseForbidden

        return HttpResponseForbidden("Team messages are for staff and administrators.")
    if not _needs_live(request):
        return redirect("portal_home")
    area = actor["kind"]
    thread_id = request.POST.get("thread_id")
    body = request.POST.get("body", "")
    author, role = staff_actor_label(actor["staff"], area)
    try:
        if thread_id:
            thread = _team_thread_for_actor(thread_id, actor)
            if not thread:
                messages.error(request, "Message thread not found.")
            else:
                send_team_message_live(
                    thread.legacy_id,
                    body,
                    is_admin=(area == "admin"),
                    author=author,
                    role=role,
                )
                messages.success(request, "Message sent.")
        else:
            unit = resolve_staff_unit(request)
            create_message_thread_live(
                {
                    "subject": request.POST.get("subject"),
                    "body": body,
                    "category": request.POST.get("category", "general"),
                    "priority": request.POST.get("priority", "normal"),
                    "author": author,
                    "role": role,
                },
                is_admin=(area == "admin"),
                unit=unit,
            )
            messages.success(request, "Message sent.")
    except Exception as exc:
        messages.error(request, str(exc))
    if area == "admin":
        url = reverse("portal_admin_page", kwargs={"page": "messages"})
    else:
        url = reverse("portal_staff_page", kwargs={"page": "messages"})
    if thread_id:
        url = f"{url}?thread={thread_id}"
    return redirect(url)


@admin_login_required_post
@require_POST
def admin_announcement_save(request):
    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="communications")
    legacy_id = request.POST.get("legacy_id") or None
    channels = []
    if request.POST.get("channel_banner"):
        channels.append("Portal banner")
    if request.POST.get("channel_email"):
        channels.append("Email")
    try:
        status = request.POST.get("status", "Draft")
        posted_date = parse_date(request.POST.get("posted_date") or "")
        if status == "Published" and not posted_date:
            posted_date = timezone.localdate()
        save_announcement_live(
            {
                "title": request.POST.get("title"),
                "body": request.POST.get("body", ""),
                "body_html": request.POST.get("body_html", ""),
                "audience": request.POST.get("audience", ""),
                "channels": channels or ["Portal banner"],
                "status": status,
                "style": request.POST.get("style", "info"),
                "posted_date": posted_date if status == "Published" else None,
            },
            legacy_id=legacy_id,
        )
        messages.success(request, "Announcement saved.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="communications")


@admin_login_required_post
@require_POST
def admin_newsletter_save(request):
    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="communications")
    legacy_id = request.POST.get("legacy_id") or None
    try:
        status = request.POST.get("status", "Draft")
        sent_date = parse_date(request.POST.get("sent_date") or "")
        if status == "Sent" and not sent_date:
            sent_date = timezone.localdate()
        save_newsletter_live(
            {
                "title": request.POST.get("title"),
                "template_id": request.POST.get("template_id", "weekly-unit"),
                "subject": request.POST.get("subject", ""),
                "body": request.POST.get("body", ""),
                "sections": [
                    {
                        "title": request.POST.get("section_1_title", ""),
                        "body": request.POST.get("section_1_body", ""),
                        "image": request.POST.get("section_1_image", ""),
                    },
                    {
                        "title": request.POST.get("section_2_title", ""),
                        "body": request.POST.get("section_2_body", ""),
                        "image": request.POST.get("section_2_image", ""),
                    },
                ],
                "status": status,
                "sent_date": sent_date if status == "Sent" else None,
                "recipients_label": request.POST.get("recipients_label", "—"),
            },
            legacy_id=legacy_id,
        )
        messages.success(request, "Newsletter saved.")
    except Exception as exc:
        messages.error(request, str(exc))
    edit = request.POST.get("legacy_id")
    if edit:
        return redirect(f"{reverse('portal_admin_page', kwargs={'page': 'communications'})}?edit={edit}")
    return redirect("portal_admin_page", page="communications")


@admin_login_required_post
@require_POST
def admin_announcement_delete(request):
    from .models import PortalAnnouncement

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="communications")
    legacy_id = request.POST.get("legacy_id")
    try:
        reason = _require_delete_reason(request)
        deleted, _ = PortalAnnouncement.objects.filter(legacy_id=legacy_id).delete()
        if deleted:
            _log_activity(
                request,
                "delete",
                action_label="Deleted announcement",
                object_type="announcement",
                object_label=legacy_id or "announcement",
                delete_reason=reason,
            )
            messages.success(request, "Announcement deleted.")
        else:
            messages.error(request, "Announcement not found.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="communications")


def _perm_yes(post, key):
    return post.get(key, "no") in ("yes", "on", "1", "true")


@admin_login_required_post
@require_POST
def admin_billing_permissions(request):
    from .admin_config import get_charge_types_admin
    from .admin_services import save_billing_permissions
    from .models import PortalStaffAccount

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="billing-permissions")
    charge_types = get_charge_types_admin()
    updated = 0
    try:
        for account in PortalStaffAccount.objects.all():
            sid = account.pk
            charge_perms = {}
            for ct in charge_types:
                charge_perms[ct["value"]] = _perm_yes(request.POST, f"charge_{ct['value']}_{sid}")
            save_billing_permissions(
                sid,
                _perm_yes(request.POST, f"add_charge_{sid}"),
                _perm_yes(request.POST, f"delete_charge_{sid}"),
                _perm_yes(request.POST, f"add_credit_{sid}"),
                _perm_yes(request.POST, f"edit_plans_{sid}"),
                charge_perms,
                _perm_yes(request.POST, f"approve_apps_{sid}"),
                _perm_yes(request.POST, f"approve_waitlist_{sid}"),
                can_delete_attendance=_perm_yes(request.POST, f"delete_attendance_{sid}"),
                can_edit_applications=_perm_yes(request.POST, f"edit_apps_{sid}"),
            )
            updated += 1
        messages.success(request, f"Billing permissions saved for {updated} staff member(s).")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="billing-permissions")


@admin_login_required_post
@require_POST
def admin_program_director_billing_toggle(request):
    from .models import PortalOrgSetting

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="billing-permissions")
    setting = PortalOrgSetting.load()
    setting.program_director_can_see_billing = request.POST.get("program_director_can_see_billing") == "on"
    setting.save(update_fields=["program_director_can_see_billing"])
    if setting.program_director_can_see_billing:
        messages.success(request, "Program directors can now see billing.")
    else:
        messages.success(request, "Program director billing is off. Individual accounts can still be turned on.")
    return redirect("portal_admin_page", page="billing-permissions")


@admin_login_required_post
@require_POST
def admin_email_settings_save(request):
    from django.core.exceptions import ValidationError
    from django.core.validators import validate_email

    from .models import PortalOrgSetting

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="email-settings")
    sending = (request.POST.get("portal_sending_email") or "").strip()
    bcc = (request.POST.get("portal_bcc_email") or "").strip()
    try:
        if sending:
            validate_email(sending)
        if bcc:
            validate_email(bcc)
    except ValidationError:
        messages.error(request, "Enter a valid email address for the portal sending and copy fields.")
        return redirect("portal_admin_page", page="email-settings")
    setting = PortalOrgSetting.load()
    setting.portal_sending_email = sending
    setting.portal_bcc_email = bcc
    setting.send_charge_posted_emails = request.POST.get("send_charge_posted_emails") == "on"
    setting.save(
        update_fields=["portal_sending_email", "portal_bcc_email", "send_charge_posted_emails"]
    )
    messages.success(
        request,
        "Portal email settings saved. Automated mail will use that From address, and copies of parent emails go to the BCC inbox.",
    )
    return redirect("portal_admin_page", page="email-settings")


@admin_login_required_post
@require_POST
def admin_staff_invite(request):
    from .admin_services import invite_staff_user

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="staff")
    role = request.POST.get("role", "Unit staff")
    password = request.POST.get("password", "").strip()
    if password and len(password) < 8:
        messages.error(request, "Password must be at least 8 characters.")
        return redirect("portal_admin_page", page="staff")
    try:
        account, created, temp_password, username = invite_staff_user(
            request.POST.get("name", "").strip(),
            request.POST.get("email", "").strip(),
            role,
            unit_slug=request.POST.get("unit_slug") or None,
            unit_slugs=request.POST.getlist("unit_slugs"),
            all_units_access=request.POST.get("all_units_access") == "on" or role == "Portal admin",
            password=password or None,
            can_see_billing=request.POST.get("can_see_billing") == "on",
            can_delete_attendance=request.POST.get("can_delete_attendance") == "on",
        )
        portal_type = "admin" if role == "Portal admin" else "staff"
        emailed = False
        if temp_password:
            from .email_templates import send_staff_welcome_email

            emailed = bool(send_staff_welcome_email(account, username, temp_password, portal_type))
        if created and temp_password:
            login_path = "/portal/admin/login/" if portal_type == "admin" else "/portal/staff/login/"
            portal_label = "admin portal" if portal_type == "admin" else "staff portal"
            extra = (
                f" Login email sent to {account.user.email}."
                if emailed
                else " Login email could not be sent — share the password privately."
            )
            messages.success(
                request,
                f"Account created for {account.display_name}. "
                f"Sign-in username: {username} · Password: {temp_password} "
                f"(sign in at {login_path} for the {portal_label}).{extra}",
            )
        elif temp_password:
            extra = f" Login email sent to {account.user.email}." if emailed else ""
            messages.success(
                request,
                f"Updated {account.display_name} and set a new password.{extra}",
            )
        else:
            messages.success(request, f"Staff account updated for {account.display_name}.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="staff")


@admin_login_required_post
@require_POST
def admin_admin_invite(request):
    from .admin_services import invite_admin_user

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="staff")
    password = request.POST.get("password", "").strip()
    if password and len(password) < 8:
        messages.error(request, "Password must be at least 8 characters.")
        return redirect("portal_admin_page", page="staff")
    try:
        account, created, temp_password, username = invite_admin_user(
            request.POST.get("name", "").strip(),
            request.POST.get("username", "").strip(),
            request.POST.get("email", "").strip(),
            password=password or None,
        )
        from .email_templates import send_staff_welcome_email

        emailed = bool(send_staff_welcome_email(account, username, temp_password, "admin"))
        extra = (
            f" Login email sent to {account.user.email}."
            if emailed
            else " Login email could not be sent — share the password privately."
        )
        messages.success(
            request,
            f"Admin portal login created for {account.display_name}. "
            f"Sign-in username: {username} · Password: {temp_password} "
            f"(sign in at /portal/admin/login/).{extra}",
        )
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="staff")


@admin_login_required_post
@require_POST
def admin_staff_delete(request):
    from .admin_services import delete_staff_login

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="staff")
    try:
        reason = _require_delete_reason(request)
        label = delete_staff_login(request.POST.get("staff_id"), current_user_id=request.user.pk)
        _log_activity(
            request,
            "delete",
            action_label="Deleted staff login",
            object_type="staff",
            object_label=label,
            delete_reason=reason,
        )
        messages.success(request, f"Deleted portal login for {label}.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="staff")


@admin_login_required_post
@require_POST
def admin_parent_delete(request):
    from .admin_services import delete_parent_login

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="billing-settings")
    try:
        reason = _require_delete_reason(request)
        label = delete_parent_login(request.POST.get("parent_account_id"))
        _log_activity(
            request,
            "delete",
            action_label="Deleted parent login",
            object_type="parent login",
            object_label=label,
            delete_reason=reason,
        )
        messages.success(request, f"Deleted parent login for {label}.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="billing-settings")


@admin_login_required_post
@require_POST
def admin_bulk_billing_post(request):
    from django.urls import reverse

    from .billing_services import build_bulk_charge_preview, default_entry_date, post_bulk_charges

    redirect_url = reverse("portal_admin_page", kwargs={"page": "member-billing"})
    if not _admin_needs_live(request):
        return redirect(redirect_url)

    unit_slug = request.POST.get("unit", "").strip() or None
    charge_mode = request.POST.get("mode", "weekly_tuition")
    billing_filter = request.POST.get("billing_type", "").strip()
    custom_amount = request.POST.get("custom_amount", "")
    custom_description = request.POST.get("custom_description", "")
    entry_date = parse_date(request.POST.get("date") or "") or default_entry_date()

    try:
        rows = build_bulk_charge_preview(
            unit_slug=unit_slug,
            charge_mode=charge_mode,
            billing_filter=billing_filter,
            custom_amount=custom_amount or None,
            custom_description=custom_description,
        )
        if not rows:
            raise ValueError("No matching members to charge. Adjust filters and try again.")
        posted = post_bulk_charges(rows, entry_date)
        total = sum(row["amount"] for row in rows)
        messages.success(
            request,
            f"Posted {posted} charge(s) totaling ${total:.2f} for {entry_date.isoformat()}.",
        )
    except ValueError as exc:
        messages.error(request, str(exc))

    return redirect(redirect_url)


@admin_login_required_post
@require_POST
def admin_post_due_plan_charges(request):
    from django.http import HttpResponseForbidden
    from django.urls import reverse

    from .ai_assistant import request_is_ai_account
    from .billing_scheduler import describe_billing_run, execute_scheduled_billing

    redirect_url = reverse("portal_admin_page", kwargs={"page": "member-billing"})
    if request_is_ai_account(request):
        return HttpResponseForbidden("The AI assistant cannot post charges.")
    if not _admin_needs_live(request):
        return redirect(redirect_url)
    run = execute_scheduled_billing(trigger="admin")
    kind, text = describe_billing_run(run)
    {
        "error": messages.error,
        "warning": messages.warning,
        "success": messages.success,
        "info": messages.info,
    }.get(kind, messages.info)(request, text)
    return redirect(redirect_url)


@admin_login_required_post
@require_POST
def admin_charge_descriptions_apply(request):
    from urllib.parse import urlencode

    from django.http import HttpResponseForbidden
    from django.urls import reverse

    from .ai_assistant import request_is_ai_account
    from .ledger_description_corrections import apply_description_corrections

    params = {
        "unit": request.POST.get("unit", ""),
        "date_from": request.POST.get("date_from", ""),
        "date_to": request.POST.get("date_to", ""),
        "cadence": request.POST.get("cadence", ""),
        "program": request.POST.get("program", ""),
        "preview": "1",
    }
    redirect_url = reverse("portal_admin_page", kwargs={"page": "charge-descriptions"})
    redirect_url = f"{redirect_url}?{urlencode(params)}"
    if request_is_ai_account(request):
        return HttpResponseForbidden("The AI assistant cannot change charge descriptions.")
    if not _admin_needs_live(request):
        return redirect(redirect_url)
    tokens = []
    for raw_id in request.POST.getlist("entry_id"):
        token = request.POST.get(f"token_{raw_id}", "")
        if token:
            tokens.append(token)
    if not tokens:
        messages.error(request, "Select at least one proposed correction.")
        return redirect(redirect_url)
    try:
        result = apply_description_corrections(tokens, request=request)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(redirect_url)
    applied = len(result["applied"])
    skipped = len(result["skipped"])
    if applied:
        messages.success(
            request,
            f"Updated {applied} charge description(s). Amounts, dates, and balances were not changed.",
        )
    if skipped:
        messages.warning(
            request,
            f"{skipped} selected charge(s) were skipped because they changed after preview or were not eligible.",
        )
    if not applied and not skipped:
        messages.info(request, "No descriptions were changed.")
    return redirect(redirect_url)


@admin_login_required_post
@require_POST
def admin_staff_edit(request):
    from .admin_services import update_staff_user

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="staff")
    try:
        account, new_password = update_staff_user(request.POST.get("staff_id"), request.POST)
        if new_password:
            messages.success(request, f"Updated {account.display_name} and set a new password.")
        else:
            messages.success(request, f"Updated {account.display_name}.")
    except Exception as exc:
        messages.error(request, str(exc))
    edit_id = request.POST.get("staff_id")
    if edit_id:
        return redirect(f"{reverse('portal_admin_page', kwargs={'page': 'staff'})}?edit={edit_id}")
    return redirect("portal_admin_page", page="staff")


@admin_login_required_post
@require_POST
def admin_staff_role_create(request):
    from .admin_config import save_custom_role

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="staff")
    try:
        role, created = save_custom_role(request.POST.get("role_name", ""))
        if created:
            messages.success(request, f"Role “{role.name}” created. Set default permissions in Billing permissions.")
        else:
            messages.info(request, f"Role “{role.name}” already exists.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="staff")


@admin_login_required_post
@require_POST
def admin_default_rule_save(request):
    from .admin_config import save_default_billing_rule

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="billing-permissions")
    try:
        save_default_billing_rule(request.POST)
        messages.success(request, "Default rule saved.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="billing-permissions")


@admin_login_required_post
@require_POST
def admin_waive_charge(request):
    from .admin_config import waive_absence_charge

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="dashboard")
    try:
        waive_absence_charge(
            request.POST.get("family_slug", ""),
            request.POST.get("child_name", ""),
            request.POST.get("week_label", ""),
            request.POST.get("charge_description", ""),
            request.POST.get("amount", "0"),
        )
        messages.success(request, "Charge waived for this week.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="dashboard")


@admin_login_required_post
@require_POST
def admin_unit_save(request):
    from .admin_config import save_unit

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="units")
    try:
        unit_pk = request.POST.get("unit_id") or None
        save_unit(request.POST, unit_pk=int(unit_pk) if unit_pk else None)
        messages.success(request, "Unit saved.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="units")


@admin_login_required_post
@require_POST
def admin_unit_action(request):
    from .admin_config import delete_unit, set_unit_active

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="units")
    action = request.POST.get("action", "")
    unit_id = request.POST.get("unit_id")
    try:
        if action == "delete":
            reason = _require_delete_reason(request)
            delete_unit(unit_id)
            _log_activity(
                request,
                "delete",
                action_label="Deleted unit",
                object_type="unit",
                object_label=str(unit_id or ""),
                delete_reason=reason,
            )
            messages.success(request, "Unit deleted permanently.")
        else:
            set_unit_active(unit_id, action == "activate")
            messages.success(request, "Unit status updated.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="units")


@admin_login_required_post
@require_POST
def admin_program_save(request):
    from .admin_config import save_program

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="programs")
    try:
        data = request.POST.copy()
        data["unit_slugs"] = request.POST.getlist("unit_slugs")
        save_program(data, program_name=request.POST.get("program_name") or None)
        messages.success(request, "Program saved.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="programs")


@admin_login_required_post
@require_POST
def admin_program_delete(request):
    from .admin_config import delete_program

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="programs")
    try:
        reason = _require_delete_reason(request)
        ids = [int(x) for x in request.POST.getlist("program_ids") if str(x).isdigit()]
        delete_program(ids)
        _log_activity(
            request,
            "delete",
            action_label="Deleted program",
            object_type="program",
            object_label=", ".join(str(pk) for pk in ids) or "program",
            delete_reason=reason,
        )
        messages.success(request, "Program removed.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="programs")


@admin_login_required_post
@require_POST
def admin_agency_save(request):
    from .admin_config import save_agency

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="agencies")
    try:
        agency_pk = request.POST.get("agency_id") or None
        save_agency(request.POST, agency_pk=int(agency_pk) if agency_pk else None)
        messages.success(request, "Agency saved.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="agencies")


@admin_login_required_post
@require_POST
def admin_scholarship_save(request):
    from .admin_config import save_scholarship_assignment

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="scholarships")
    try:
        pk = request.POST.get("assignment_id") or None
        save_scholarship_assignment(request.POST, assignment_pk=int(pk) if pk else None)
        messages.success(request, "Scholarship assignment saved and added to the child's weekly plan.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="scholarships")


@admin_login_required_post
@require_POST
def admin_scholarship_fund_save(request):
    from .admin_config import save_scholarship_fund

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="scholarships")
    try:
        pk = request.POST.get("fund_id") or None
        save_scholarship_fund(request.POST, fund_pk=int(pk) if pk else None)
        messages.success(request, "Scholarship type saved. You can add it to a weekly plan from the child's Plans tab.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="scholarships")


@admin_login_required_post
@require_POST
def admin_fee_save(request):
    from .admin_config import save_fee_rule

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="fees")
    try:
        save_fee_rule(int(request.POST.get("fee_id")), request.POST)
        messages.success(request, "Fee rule updated.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="fees")


@admin_login_required_post
@require_POST
def admin_email_template_save(request):
    from .email_templates import save_email_template

    next_page = request.POST.get("next_page") or "fees"
    if next_page not in {"fees", "parent-emails", "staff"}:
        next_page = "fees"
    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page=next_page)
    try:
        template = save_email_template(
            request.POST.get("template_key"),
            request.POST.get("subject"),
            request.POST.get("body"),
            is_enabled=request.POST.get("is_enabled") == "on",
        )
        if request.POST.get("late_fee_amount"):
            from .owed_weeks import save_late_fee_amount

            save_late_fee_amount(request.POST.get("late_fee_amount"))
        messages.success(request, f"Saved “{template.name}” email template.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page=next_page)


@admin_login_required_post
@require_POST
def admin_payment_plan_save(request):
    from .admin_config import save_payment_plan

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="fees")
    pk = request.POST.get("plan_id") or None
    try:
        save_payment_plan(request.POST, plan_pk=int(pk) if pk else None)
        messages.success(request, "Payment plan saved.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="fees")


@admin_login_required_post
@require_POST
def admin_payment_plan_delete(request):
    from .admin_config import delete_payment_plan

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="fees")
    try:
        reason = _require_delete_reason(request)
        plan_id = request.POST.get("plan_id")
        delete_payment_plan(int(plan_id))
        _log_activity(
            request,
            "delete",
            action_label="Deleted payment plan",
            object_type="payment plan",
            object_label=str(plan_id or ""),
            delete_reason=reason,
        )
        messages.success(request, "Payment plan deleted.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="fees")


@admin_login_required_post
@require_POST
def admin_processing_fee_save(request):
    from .admin_config import save_processing_fee

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="fees")
    pk = request.POST.get("fee_id") or None
    try:
        save_processing_fee(request.POST, fee_pk=int(pk) if pk else None)
        messages.success(request, "Processing fee saved.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="fees")


@admin_login_required_post
@require_POST
def admin_processing_fee_delete(request):
    from .admin_config import delete_processing_fee

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="fees")
    try:
        reason = _require_delete_reason(request)
        fee_id = request.POST.get("fee_id")
        delete_processing_fee(int(fee_id))
        _log_activity(
            request,
            "delete",
            action_label="Deleted processing fee",
            object_type="processing fee",
            object_label=str(fee_id or ""),
            delete_reason=reason,
        )
        messages.success(request, "Processing fee deleted.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="fees")


@admin_login_required_post
@require_POST
def admin_tax_settings_save(request):
    from .admin_config import save_tax_settings

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="fees")
    try:
        save_tax_settings(request.POST)
        messages.success(request, "Tax statement settings saved.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="fees")


@admin_login_required_post
@require_POST
def admin_checkin_save(request):
    from .admin_config import save_checkin_settings

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="checkin-settings")
    try:
        save_checkin_settings(request.POST)
        messages.success(request, "Check-in settings saved.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="checkin-settings")


@admin_login_required_post
@require_POST
def admin_program_calendar_save(request):
    from .agency_weeks import save_program_calendar

    month = (request.POST.get("month") or "").strip()
    tab = (request.POST.get("tab") or "").strip()
    next_url = reverse("portal_admin_page", kwargs={"page": "program-calendar"})
    query = []
    if month:
        query.append(f"month={month}")
    if tab:
        query.append(f"tab={tab}")
    if query:
        next_url = f"{next_url}?{'&'.join(query)}"
    if not _admin_needs_live(request):
        return redirect(next_url)
    try:
        save_program_calendar(request.POST)
        messages.success(request, "Program calendar saved.")
        _log_activity(request, "save", action_label="Saved program calendar", object_type="calendar", object_label="Program calendar")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect(next_url)


@admin_login_required_post
@require_POST
def admin_program_week_save(request):
    from .agency_weeks import save_program_week_override

    month = (request.POST.get("month") or "").strip()
    tab = (request.POST.get("tab") or "").strip()
    next_url = reverse("portal_admin_page", kwargs={"page": "program-calendar"})
    query = []
    if month:
        query.append(f"month={month}")
    if tab:
        query.append(f"tab={tab}")
    if query:
        next_url = f"{next_url}?{'&'.join(query)}"
    if not _admin_needs_live(request):
        return redirect(next_url)
    try:
        week = save_program_week_override(request.POST)
        messages.success(request, f"Saved CC WK {week.week_number}.")
        _log_activity(
            request,
            "save",
            action_label="Saved program week",
            object_type="calendar",
            object_label=f"CC WK {week.week_number}",
        )
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect(next_url)


@admin_login_required_post
@require_POST
def admin_program_month_save(request):
    from .agency_weeks import save_program_month_override

    month = (request.POST.get("view_month") or request.POST.get("month") or "").strip()
    next_url = reverse("portal_admin_page", kwargs={"page": "program-calendar"})
    query = ["tab=months"]
    if month and "-" in month:
        query.insert(0, f"month={month}")
    next_url = f"{next_url}?{'&'.join(query)}"
    if not _admin_needs_live(request):
        return redirect(next_url)
    try:
        row = save_program_month_override(request.POST)
        label = date(row.year, row.month, 1).strftime("%B %Y")
        if row.overridden:
            messages.success(request, f"Saved {label} · {len(row.week_numbers or [])} weeks.")
        else:
            messages.success(request, f"Restored {label} to Thursday weeks.")
        _log_activity(
            request,
            "save",
            action_label="Saved program month",
            object_type="calendar",
            object_label=label,
        )
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect(next_url)


@staff_or_admin_login_required_post
@require_POST
def account_balance_mark_paid(request):
    from .admin_reports import set_account_balance_paid
    from .models import PortalChild
    from .staff_auth import (
        child_in_staff_balance_scope,
        get_staff_account,
        is_admin_portal_authenticated,
        staff_billing_forbidden,
    )

    if not is_admin_portal_authenticated(request):
        blocked = staff_billing_forbidden(request)
        if blocked:
            return blocked
    next_url = request.POST.get("next") or request.META.get("HTTP_REFERER") or reverse(
        "portal_admin_data_report", kwargs={"report_slug": "balances"}
    )
    if not _needs_live(request):
        return redirect(next_url)
    child_id = str(request.POST.get("child_id") or "").strip()
    child = PortalChild.objects.select_related("family", "unit").filter(pk=child_id).first()
    if not child:
        messages.error(request, "Could not find that child on Account Balance.")
        return redirect(next_url)
    if not is_admin_portal_authenticated(request):
        account = get_staff_account(request.user)
        if not child_in_staff_balance_scope(account, child):
            messages.error(request, "Could not find that child on Account Balance.")
            return redirect(next_url)
    is_paid = str(request.POST.get("is_paid") or "").strip() in ("1", "on", "true", "yes")
    who = ""
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        who = (user.get_full_name() or user.get_username() or "").strip()
    set_account_balance_paid(child, is_paid, updated_by=who)
    return redirect(next_url)


@admin_login_required_post
@require_POST
def admin_policy_create(request):
    from .admin_config import create_org_policy

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="member-policies")
    try:
        policy = create_org_policy(
            request.POST.get("title", ""),
            request.POST.get("body", ""),
            notify_families=request.POST.get("notify_parents") == "on",
        )
        messages.success(request, f"Policy “{policy.title}” added — parents will see a signing alert.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="member-policies")


@admin_login_required_post
@require_POST
def admin_field_trip_save(request):
    from .field_trip_services import create_field_trip

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="field-trips")
    try:
        trip = create_field_trip(
            {
                "title": request.POST.get("title", ""),
                "trip_date": parse_date(request.POST.get("trip_date") or ""),
                "location": request.POST.get("location", ""),
                "description": request.POST.get("description", ""),
                "fee_amount": request.POST.get("fee_amount", "0"),
                "permission_slip": request.POST.get("permission_slip", ""),
                "unit": request.POST.get("unit", ""),
            }
        )
        messages.success(
            request,
            f"Field trip “{trip.title}” published. Parents will sign the slip, then pay in Stripe.",
        )
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="field-trips")


@admin_login_required_post
@require_POST
def admin_newsletter_delete(request):
    from .models import PortalNewsletter

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="communications")
    legacy_id = request.POST.get("legacy_id")
    try:
        reason = _require_delete_reason(request)
        nl = PortalNewsletter.objects.filter(legacy_id=legacy_id).first()
        if nl:
            title = nl.title
            nl.delete()
            _log_activity(
                request,
                "delete",
                action_label="Deleted newsletter",
                object_type="newsletter",
                object_label=title,
                delete_reason=reason,
            )
            messages.success(request, "Newsletter deleted.")
        else:
            messages.error(request, "Newsletter not found.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="communications")


@admin_login_required_post
@require_POST
def admin_profile_change_action(request):
    from .admin_services import approve_profile_change

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="dashboard")
    change_id = request.POST.get("change_id")
    action = request.POST.get("action", "approve")
    try:
        change = approve_profile_change(change_id, approve=action == "approve")
        if action == "approve":
            messages.success(request, f"Profile change approved for {change.account.family.name}.")
        else:
            messages.info(request, f"Profile change declined for {change.account.family.name}.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="dashboard")


@require_http_methods(["GET", "POST"])
@parent_login_required_post
def parent_payment_checkout(request):
    from decimal import Decimal, InvalidOperation
    from urllib.parse import urlencode

    from django.http import HttpResponseRedirect
    from django.urls import reverse

    from .models import PortalPayment
    from .parent_auth import get_parent_account, portal_preview_mode
    from .stripe_services import (
        checkout_error_message,
        create_balance_checkout_session,
        create_dropin_checkout_session,
        stripe_configured,
    )

    if request.method != "POST":
        return redirect("portal_parent_payment")

    def _pay_redirect(url_name, **params):
        query = urlencode({key: value for key, value in params.items() if value not in (None, "")})
        url = reverse(url_name)
        return redirect(f"{url}?{query}" if query else url)

    is_dropin = request.POST.get("source") == "dropin"
    amount_raw = request.POST.get("amount", "0")
    dropin_params = {}
    if is_dropin:
        dropin_params = {
            "source": "dropin",
            "child": request.POST.get("child", ""),
            "program_label": request.POST.get("program_label") or request.POST.get("program", ""),
            "location": request.POST.get("location", ""),
            "date": request.POST.get("date", ""),
            "booking_id": request.POST.get("booking_id", ""),
        }

    if portal_preview_mode():
        messages.info(request, "Parent view — this does not charge a card.")
        return redirect("portal_parent_payment_complete")

    account = get_parent_account(request.user)
    if not account:
        messages.error(request, "Sign in to your parent account to pay online.")
        return redirect("portal_parent_login")

    from .practice_parent import (
        complete_practice_test_payment,
        is_practice_family,
        practice_can_use_stripe_checkout,
    )

    practice = is_practice_family(account.family)
    use_stripe = practice_can_use_stripe_checkout() if practice else stripe_configured()

    if not practice and not stripe_configured():
        messages.error(
            request,
            "Online card payments are not enabled yet. Contact YEA at 609-357-8608 to pay in the office.",
        )
        return _pay_redirect("portal_parent_payment", amount=amount_raw, **dropin_params)

    try:
        amount = Decimal(str(amount_raw).replace(",", ""))
    except (InvalidOperation, TypeError):
        amount = Decimal("0")
    if amount <= 0:
        messages.error(request, "Enter an amount to pay or add as account credit.")
        return redirect("portal_parent_payment")
    if amount < Decimal("0.50"):
        messages.error(request, "Enter at least $0.50 to pay by card.")
        return _pay_redirect("portal_parent_payment", amount=f"{amount:.2f}", **dropin_params)

    if practice and not use_stripe:
        payment = complete_practice_test_payment(
            account,
            amount,
            is_dropin=is_dropin,
            dropin={
                "child": request.POST.get("child", ""),
                "program": request.POST.get("program_label") or request.POST.get("program", ""),
                "location": request.POST.get("location", ""),
                "date": request.POST.get("date", ""),
            },
        )
        request.session["practice_last_payment_id"] = payment.pk
        return redirect("portal_parent_payment_success")

    payment = PortalPayment.objects.create(
        family=account.family,
        amount=amount,
        payment_kind="dropin" if is_dropin else "balance",
        dropin_child=request.POST.get("child", ""),
        dropin_program=request.POST.get("program_label") or request.POST.get("program", ""),
        dropin_location=request.POST.get("location", ""),
        dropin_date=request.POST.get("date", ""),
    )
    booking_id = request.POST.get("booking_id")
    if booking_id and is_dropin:
        from dropin.models import DropInBooking

        booking = DropInBooking.objects.filter(pk=booking_id, profile__user=account.user).first()
        if booking:
            payment.dropin_booking = booking
            payment.amount = Decimal(str(booking.amount_cents)) / Decimal("100")
            payment.dropin_child = str(booking.child)
            payment.dropin_program = booking.get_program_display()
            payment.dropin_location = booking.get_location_display()
            payment.dropin_date = booking.date.isoformat()
            payment.save()
            amount = payment.amount
    try:
        if is_dropin:
            session = create_dropin_checkout_session(request, payment, account=account)
        else:
            session = create_balance_checkout_session(request, payment, account=account)
        if not getattr(session, "url", None):
            raise ValueError("Stripe did not return a checkout page.")
    except Exception as exc:
        if practice:
            from .parent_services import record_successful_payment
            from .processing_fees import apply_fee_to_payment

            apply_fee_to_payment(payment)
            payment = record_successful_payment(
                payment,
                method_label="Stripe test (practice)",
                ledger_note="Practice parent test payment — Stripe test mode",
            )
            request.session["practice_last_payment_id"] = payment.pk
            messages.info(
                request,
                "Stripe test checkout was unavailable, so this practice payment was recorded locally.",
            )
            return redirect("portal_parent_payment_success")
        payment.delete()
        logging.getLogger(__name__).warning(
            "parent checkout failed family=%s",
            getattr(account.family, "slug", "") or account.family_id,
        )
        messages.error(request, checkout_error_message(exc))
        return _pay_redirect(
            "portal_parent_payment_preview",
            amount=f"{amount:.2f}",
            **dropin_params,
        )
    # Plan B: a Capacitor shell should open this Stripe URL in the system
    # browser (Safari/Chrome), not the in-app webview.
    checkout_redirect = HttpResponseRedirect(session.url)
    checkout_redirect.status_code = 303
    return checkout_redirect


@require_POST
@parent_login_required_post
def parent_card_setup(request):
    from .parent_auth import get_parent_account, portal_preview_mode
    from .stripe_services import create_setup_checkout_session, stripe_configured

    if portal_preview_mode():
        messages.info(request, "Design preview mode — card saves are simulated.")
        return redirect("portal_parent_page", page="account")

    account = get_parent_account(request.user)
    if not account:
        messages.error(request, "Sign in to manage payment methods.")
        return redirect("portal_parent_login")

    if not stripe_configured():
        messages.error(request, "Stripe is not configured yet.")
        return redirect("portal_parent_page", page="account")

    try:
        session = create_setup_checkout_session(request, account)
    except Exception as exc:
        messages.error(request, str(exc))
        return redirect("portal_parent_page", page="account")
    return redirect(session.url, code=303)


ALLOWED_PHOTO_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
MAX_PHOTO_BYTES = 5 * 1024 * 1024


@require_POST
@parent_login_required_post
def parent_profile_photo_upload(request):
    from .parent_auth import get_parent_account, portal_preview_mode

    if portal_preview_mode():
        messages.info(request, "Design preview mode — photo uploads are disabled.")
        return redirect("portal_parent_page", page="account")

    account = get_parent_account(request.user)
    if not account:
        messages.error(request, "Sign in to update your profile photo.")
        return redirect("portal_parent_login")

    photo = request.FILES.get("profile_photo")
    if not photo:
        messages.error(request, "Choose a photo to upload.")
        return redirect("portal_parent_page", page="account")

    if photo.content_type not in ALLOWED_PHOTO_TYPES:
        messages.error(request, "Use a JPG, PNG, WebP, or GIF image.")
        return redirect("portal_parent_page", page="account")

    if photo.size > MAX_PHOTO_BYTES:
        messages.error(request, "Photo must be 5 MB or smaller.")
        return redirect("portal_parent_page", page="account")

    if account.profile_photo:
        account.profile_photo.delete(save=False)
    account.profile_photo = photo
    account.save(update_fields=["profile_photo"])
    messages.success(request, "Profile photo updated.")
    return redirect("portal_parent_page", page="account")


@require_POST
@parent_login_required_post
def parent_profile_photo_remove(request):
    from .parent_auth import get_parent_account, portal_preview_mode

    if portal_preview_mode():
        messages.info(request, "Design preview mode — photo uploads are disabled.")
        return redirect("portal_parent_page", page="account")

    account = get_parent_account(request.user)
    if not account:
        messages.error(request, "Sign in to update your profile photo.")
        return redirect("portal_parent_login")

    if account.profile_photo:
        account.profile_photo.delete(save=False)
        account.profile_photo = ""
        account.save(update_fields=["profile_photo"])
    messages.success(request, "Profile photo removed.")
    return redirect("portal_parent_page", page="account")


@require_POST
@staff_login_required_post
def staff_application_review(request, app_slug):
    from enrollment.application_review import (
        approve_application,
        assign_application_location,
        place_on_waitlist,
        reject_application,
        request_application_changes,
        save_internal_note,
    )
    from enrollment.portal_integration import get_application_by_reference

    redirect_url = reverse("portal_staff_application_detail", kwargs={"app_slug": app_slug})
    app = get_application_by_reference(app_slug)
    if not app:
        messages.error(request, "Application not found.")
        return redirect("portal_staff_page", page="applications")

    action = request.POST.get("action", "")
    program_location = request.POST.get("program_location", "").strip()
    try:
        from .staff_auth import can_approve_enrollment_application, get_staff_account, staff_can_access_application

        if not staff_can_access_application(request.user, app):
            messages.error(request, "You don't have access to this application.")
            return redirect("portal_staff_page", page="applications")
        if action == "approve":
            if not can_approve_enrollment_application(get_staff_account(request.user), app, "staff"):
                messages.error(request, "You don't have permission to approve this application.")
                return redirect(redirect_url)
            from enrollment.application_review import parse_approve_billing_plan

            approve_application(
                app,
                program_location=program_location or None,
                plan=parse_approve_billing_plan(request.POST, app),
                **_membership_charge_from_request(request),
            )
            messages.success(request, f"Approved — {app.student_first_name} {app.student_last_name} is on the roster.")
        elif action == "waitlist":
            from .staff_auth import application_permissions_for_staff, get_staff_account

            perms = application_permissions_for_staff(get_staff_account(request.user), "staff")
            if not (perms.get("can_approve_applications") or perms.get("can_approve_waitlist")):
                messages.error(request, "You don't have permission to place this application on the waitlist.")
                return redirect(redirect_url)
            place_on_waitlist(app)
            messages.success(
                request,
                f"{app.student_first_name} {app.student_last_name} is on the waitlist. Approve them from the Waitlist tab when a spot opens.",
            )
        elif action == "update_location":
            assign_application_location(app, program_location)
            messages.success(request, "Application location updated.")
        elif action == "request_changes":
            request_application_changes(app, request.POST.get("staff_message", ""))
            messages.success(request, "Change request sent to the parent by email and in their portal.")
        elif action == "reject":
            reject_application(app, request.POST.get("staff_message", ""))
            messages.success(request, "Application declined. The parent was notified.")
        elif action == "save_note":
            save_internal_note(app, request.POST.get("internal_note", ""))
            messages.success(request, "Internal note saved.")
        elif action == "add_after_school":
            return _add_after_school_from_review(request, app, "staff")
        elif action == "update_application":
            from .member_admin import application_update_payload, update_application_fields
            from .staff_auth import can_edit_enrollment_application, get_staff_account

            if not can_edit_enrollment_application(get_staff_account(request.user), "staff"):
                messages.error(request, "You do not have permission to edit this application.")
                return redirect(redirect_url)
            update_application_fields(app, application_update_payload(app, request.POST))
            messages.success(request, "Application updated.")
        else:
            messages.error(request, "Unknown review action.")
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(redirect_url)

    from .staff_auth import resolve_staff_unit

    child = f"{app.student_first_name} {app.student_last_name}".strip()
    _log_activity(
        request,
        "application",
        action_label="Application review",
        object_type="application",
        object_label=child or app_slug,
        details=action,
    )
    return redirect(_portal_next_url(request, _application_after_review_url("staff", app, action, unit=resolve_staff_unit(request))))


@require_POST
@admin_login_required_post
def admin_application_review(request, app_slug):
    from enrollment.application_review import (
        approve_application,
        assign_application_location,
        place_on_waitlist,
        reject_application,
        request_application_changes,
        save_internal_note,
    )
    from enrollment.portal_integration import get_application_by_reference

    redirect_url = reverse("portal_admin_application_detail", kwargs={"app_slug": app_slug})
    app = get_application_by_reference(app_slug)
    if not app:
        messages.error(request, "Application not found.")
        return redirect("portal_admin_page", page="applications")

    action = request.POST.get("action", "")
    program_location = request.POST.get("program_location", "").strip()
    try:
        if action == "approve":
            from enrollment.application_review import parse_approve_billing_plan

            approve_application(
                app,
                program_location=program_location or None,
                plan=parse_approve_billing_plan(request.POST, app),
                **_membership_charge_from_request(request),
            )
            messages.success(request, f"Approved — {app.student_first_name} {app.student_last_name} is on the roster. Open the family Applications tab to view or edit their full application.")
        elif action == "waitlist":
            place_on_waitlist(app)
            messages.success(
                request,
                f"{app.student_first_name} {app.student_last_name} is on the waitlist. Approve them from the Waitlist tab when a spot opens.",
            )
        elif action == "update_location":
            assign_application_location(app, program_location)
            messages.success(request, "Application location updated.")
        elif action == "request_changes":
            request_application_changes(app, request.POST.get("staff_message", ""))
            messages.success(request, "Change request sent to the parent by email and in their portal.")
        elif action == "reject":
            reject_application(app, request.POST.get("staff_message", ""))
            messages.success(request, "Application declined. The parent was notified.")
        elif action == "save_note":
            save_internal_note(app, request.POST.get("internal_note", ""))
            messages.success(request, "Internal note saved.")
        elif action == "add_after_school":
            return _add_after_school_from_review(request, app, "admin")
        else:
            messages.error(request, "Unknown review action.")
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(redirect_url)

    child = f"{app.student_first_name} {app.student_last_name}".strip()
    _log_activity(
        request,
        "application",
        action_label="Application review",
        object_type="application",
        object_label=child or app_slug,
        details=action,
    )
    return redirect(_portal_next_url(request, _application_after_review_url("admin", app, action)))


@require_POST
def staff_billing_action(request, family_slug):
    from django.urls import reverse

    from .billing_services import (
        default_entry_date,
        delete_ledger_entry,
        get_family_for_billing,
        is_offline_staff_payment,
        post_charge,
        post_credit,
        post_payment,
        staff_payment_method_label,
        staff_payment_note,
        update_child_billing_plan,
        update_ledger_description,
        update_ledger_credit,
        update_offline_payment,
        delete_child_billing_plan,
    )
    from .staff_auth import (
        billing_permissions_for_staff,
        get_staff_account,
        resolve_internal_portal_area,
        resolve_staff_unit,
        staff_billing_forbidden,
    )
    from .parent_auth import portal_preview_mode

    if portal_preview_mode():
        area = request.POST.get("portal_area", "staff")
    else:
        area = resolve_internal_portal_area(request)
        if not area:
            from django.conf import settings

            from .staff_auth import get_portal_auth

            login_url = getattr(settings, "PORTAL_STAFF_LOGIN_URL", "/portal/staff/login/")
            if get_portal_auth(request) == "admin":
                login_url = getattr(settings, "PORTAL_ADMIN_LOGIN_URL", "/portal/admin/login/")
            return redirect(f"{login_url}?next={request.get_full_path()}")
        if area != "admin":
            blocked = staff_billing_forbidden(request, portal_area=area)
            if blocked:
                return blocked

    if area == "admin":
        redirect_url = reverse("portal_admin_family_billing", kwargs={"family_slug": family_slug})
        permissions = billing_permissions_for_staff(None, portal_area="admin")
        unit = None
    else:
        redirect_url = reverse("portal_staff_family_billing", kwargs={"family_slug": family_slug})
        permissions = billing_permissions_for_staff(get_staff_account(request.user))
        unit = resolve_staff_unit(request)

    if not _needs_live(request):
        return redirect(redirect_url)

    family = get_family_for_billing(family_slug, unit, family_id=_family_id_param(request))
    if not family:
        messages.error(request, "Family not found.")
        if area == "admin":
            return redirect("portal_admin_page", page="billing-settings")
        return redirect("portal_staff_page", page="families")

    redirect_url = _with_family_id(redirect_url, family)

    action = request.POST.get("action", "")
    entry_date = parse_date(request.POST.get("date") or "") or default_entry_date()

    try:
        if action == "charge":
            if not permissions.get("can_add_charge"):
                raise ValueError("Your role cannot post charges.")
            child_name = request.POST.get("child_name", "").strip()
            if unit:
                from .unit_visibility import child_name_allowed_for_unit

                if not child_name_allowed_for_unit(family, child_name, unit):
                    raise ValueError("That child is not enrolled at this program site.")
            post_charge(
                family,
                request.POST.get("child_name", "").strip(),
                request.POST.get("charge_type", "manual"),
                request.POST.get("amount", ""),
                entry_date,
                request.POST.get("description", ""),
            )
            messages.success(request, "Charge posted to the family ledger.")
            _log_activity(
                request,
                "charge",
                action_label="Posted a charge",
                object_type="family",
                object_label=family.name,
                details=request.POST.get("description", ""),
            )
        elif action == "credit":
            if not permissions.get("can_add_credit"):
                raise ValueError("Your role cannot post credits.")
            post_credit(
                family,
                request.POST.get("child_name", "").strip(),
                request.POST.get("amount", ""),
                entry_date,
                request.POST.get("reason", ""),
            )
            messages.success(request, "Credit posted to the family ledger.")
        elif action == "payment":
            from .payment_refs import reject_raw_card_fields

            reject_raw_card_fields(request.POST)
            method = request.POST.get("method", "cash")
            if (method or "").strip().lower() in {"card", "card_number", "credit_card"}:
                raise ValueError(
                    "Do not type card numbers into the portal. Use Take a card payment so Stripe collects the card."
                )
            note, reference = staff_payment_note(
                method,
                request.POST.get("note", ""),
                check_number=request.POST.get("check_number", ""),
                money_order_number=request.POST.get("money_order_number", ""),
            )
            post_payment(
                family,
                request.POST.get("child_name", "").strip(),
                request.POST.get("amount", ""),
                entry_date,
                staff_payment_method_label(method),
                note,
                reference_number=reference,
            )
            messages.success(request, "Payment recorded.")
            _log_activity(
                request,
                "payment",
                action_label="Recorded a payment",
                object_type="family",
                object_label=family.name,
            )
        elif action == "card_checkout":
            from .payment_refs import reject_raw_card_fields
            from .stripe_services import create_staff_balance_checkout_session, stripe_configured

            reject_raw_card_fields(request.POST)
            if not stripe_configured():
                raise ValueError(
                    "Stripe is not set up yet. Card payments have to go through Stripe — staff cannot type a card number here."
                )
            child_name = request.POST.get("child_name", "").strip()
            if unit:
                from .unit_visibility import child_name_allowed_for_unit

                if child_name and not child_name_allowed_for_unit(family, child_name, unit):
                    raise ValueError("That child is not enrolled at this program site.")
            from .billing_services import _parse_amount
            from .models import PortalPayment

            amount = _parse_amount(request.POST.get("amount", ""))
            note = request.POST.get("note", "").strip()
            payment = PortalPayment.objects.create(
                family=family,
                amount=amount,
                payment_kind="balance",
                dropin_child=child_name,
                method_label="Card",
                status=PortalPayment.STATUS_PENDING,
            )
            path = redirect_url
            sep = "&" if "?" in path else "?"
            success_url = request.build_absolute_uri(path) + sep + "session_id={CHECKOUT_SESSION_ID}"
            cancel_url = request.build_absolute_uri(path)
            try:
                session = create_staff_balance_checkout_session(
                    request,
                    payment,
                    success_url=success_url,
                    cancel_url=cancel_url,
                    note=note,
                    child_name=child_name,
                )
            except Exception as exc:
                payment.delete()
                raise ValueError(str(exc)) from exc
            _log_activity(
                request,
                "payment",
                action_label="Started a card payment",
                object_type="family",
                object_label=family.name,
            )
            from django.http import HttpResponseRedirect

            checkout_redirect = HttpResponseRedirect(session.url)
            checkout_redirect.status_code = 303
            return checkout_redirect
        elif action == "edit_description":
            from .billing_services import update_ledger_amount
            from .models import PortalLedgerEntry

            entry = PortalLedgerEntry.objects.filter(family=family, pk=request.POST.get("entry_id")).first()
            notify_update = request.POST.get("notify_balance", "on") == "on"
            if entry and entry.entry_type == "credit":
                update_ledger_credit(
                    family,
                    request.POST.get("entry_id"),
                    description=request.POST.get("description", ""),
                    entry_date=parse_date(request.POST.get("date") or "") or None,
                    amount=request.POST.get("amount") or None,
                )
                messages.success(request, "Credit updated.")
                _log_activity(
                    request,
                    "payment",
                    action_label="Edited a credit",
                    object_type="credit",
                    object_label=f"{family.name} ledger #{entry.pk}",
                    details=request.POST.get("description", ""),
                )
            else:
                update_ledger_description(
                    family,
                    request.POST.get("entry_id"),
                    request.POST.get("description", ""),
                )
                new_amount = (request.POST.get("amount") or "").strip()
                amount_changed = False
                if new_amount:
                    before_amount = entry.amount if entry else None
                    update_ledger_amount(
                        family,
                        request.POST.get("entry_id"),
                        new_amount,
                        notify=notify_update,
                    )
                    if entry:
                        entry.refresh_from_db()
                        amount_changed = before_amount != entry.amount
                kind = (entry.entry_type if entry else "") or "ledger"
                if kind == "discount":
                    messages.success(
                        request,
                        "Scholarship updated." if amount_changed else "Scholarship description updated.",
                    )
                    action_label = "Edited a scholarship"
                else:
                    messages.success(request, "Ledger entry updated.")
                    action_label = "Edited a ledger entry"
                _log_activity(
                    request,
                    "charge" if kind in ("charge", "membership", "discount") else "payment",
                    action_label=action_label,
                    object_type=kind or "ledger",
                    object_label=f"{family.name} ledger #{request.POST.get('entry_id')}",
                    details=request.POST.get("description", ""),
                )
        elif action == "send_balance_email":
            from .email_templates import send_updated_balance_email

            send_updated_balance_email(family)
            messages.success(request, "Updated balance email sent to the parent.")
            _log_activity(
                request,
                "email",
                action_label="Sent updated balance email",
                object_type="family",
                object_label=family.name,
            )
        elif action == "edit_payment":
            from .models import PortalLedgerEntry

            entry = PortalLedgerEntry.objects.filter(family=family, pk=request.POST.get("entry_id")).first()
            if not entry or not is_offline_staff_payment(entry):
                raise ValueError("Only cash, check, or money order payments can be edited.")
            update_offline_payment(
                family,
                request.POST.get("entry_id"),
                payment_date=parse_date(request.POST.get("date") or "") or entry.date,
                check_number=request.POST.get("check_number", ""),
                money_order_number=request.POST.get("money_order_number", ""),
                description=request.POST.get("description"),
            )
            messages.success(request, "Payment updated.")
            _log_activity(
                request,
                "payment",
                action_label="Edited a payment",
                object_type="payment",
                object_label=f"{family.name} ledger #{entry.pk}",
                details=request.POST.get("date") or "",
            )
        elif action == "delete":
            from .models import PortalLedgerEntry

            entry_id = request.POST.get("entry_id")
            entry = PortalLedgerEntry.objects.filter(family=family, pk=entry_id).first()
            offline_payment = bool(entry and is_offline_staff_payment(entry))
            is_scholarship = bool(entry and entry.entry_type == "discount")
            if not offline_payment and not permissions.get("can_delete_charge"):
                raise ValueError("Your role cannot delete ledger entries.")
            reason = _require_delete_reason(request)
            notify_update = request.POST.get("notify_balance", "on") == "on"
            delete_ledger_entry(family, entry_id, notify=notify_update)
            if offline_payment:
                action_label = "Deleted payment"
                object_type = "payment"
            elif is_scholarship:
                action_label = "Deleted a scholarship"
                object_type = "discount"
            else:
                action_label = "Deleted charge"
                object_type = "charge"
            _log_activity(
                request,
                "delete",
                action_label=action_label,
                object_type=object_type,
                object_label=f"{family.name} ledger #{entry_id}",
                delete_reason=reason,
            )
            if offline_payment:
                messages.success(request, "Payment removed. The family balance was updated.")
            elif is_scholarship:
                messages.success(request, "Scholarship removed. The family balance was updated.")
            else:
                messages.success(request, "Ledger entry removed.")
        elif action == "refund":
            if area != "admin":
                raise ValueError("Only portal admin can send refunds.")
            from .billing_services import refund_family_payment

            refund_family_payment(
                family,
                request.POST.get("payment_id"),
                request.POST.get("amount", ""),
                request.POST.get("reason", ""),
            )
            messages.success(request, "Refund sent and the family balance was updated.")
        elif action == "check_refund":
            if area != "admin":
                raise ValueError("Only portal admin can post check refunds.")
            from .payment_refs import reject_raw_card_fields
            from .billing_services import post_check_refund

            reject_raw_card_fields(request.POST)
            post_check_refund(
                family,
                request.POST.get("amount", ""),
                request.POST.get("check_number", ""),
                entry_date,
                request.POST.get("reason", ""),
                request.POST.get("child_name", "").strip(),
            )
            messages.success(request, "Check refund posted to the family ledger.")
            _log_activity(
                request,
                "other",
                action_label="Posted a check refund",
                object_type="family",
                object_label=family.name,
                details=request.POST.get("check_number", ""),
            )
        elif action == "update_4cs_plan":
            if not permissions.get("can_edit_family_plans"):
                raise ValueError("Your role cannot edit family billing plans.")
            from .agency_weeks import apply_week_includes_from_form
            from .billing_services import agency_profile_for

            named = request.POST.get("child_name", "").strip()
            plan_child = family.children.filter(name=named).first() if named else None
            if plan_child:
                profile = agency_profile_for(plan_child)
                if profile:
                    apply_week_includes_from_form(profile, request.POST)
            next_charge_date = parse_date(request.POST.get("next_charge_date") or "") or None
            if request.POST.get("post_today") == "on":
                next_charge_date = timezone.localdate()
            _child, posted = update_child_billing_plan(
                family,
                request.POST.get("child_name", "").strip(),
                request.POST.get("billing_plan", "Weekly"),
                request.POST.get("billing_amount"),
                "4Cs",
                auto_charge=request.POST.get("auto_charge") == "on",
                next_charge_date=next_charge_date,
                charge_weekday=request.POST.get("charge_weekday"),
                charge_month_day=request.POST.get("charge_month_day"),
                scholarship_fund_id=request.POST.get("scholarship_fund_id"),
                scholarship_full_rate=request.POST.get("scholarship_full_rate"),
                scholarship_parent_amount=request.POST.get("scholarship_parent_amount"),
                description=request.POST.get("plan_description"),
                plan_id=request.POST.get("plan_id") or None,
            )
            if posted:
                count = len(posted)
                charge_word = "charge" if count == 1 else "charges"
                messages.success(
                    request,
                    f"4Cs copay plan saved. Posted {count} parent {charge_word} to the family ledger.",
                )
            else:
                messages.success(request, "4Cs copay plan saved. Amounts come from the parent copay weeks.")
            _log_activity(
                request,
                "agency",
                action_label="Saved 4Cs plan",
                object_type="family",
                object_label=family.name,
                details=request.POST.get("child_name", ""),
            )
        elif action == "update_plan":
            if not permissions.get("can_edit_family_plans"):
                raise ValueError("Your role cannot edit family billing plans.")
            _child, posted = update_child_billing_plan(
                family,
                request.POST.get("child_name", "").strip(),
                request.POST.get("billing_plan", "Weekly"),
                request.POST.get("billing_amount"),
                request.POST.get("billing_type"),
                auto_charge=request.POST.get("auto_charge") == "on",
                next_charge_date=parse_date(request.POST.get("next_charge_date") or "") or None,
                charge_weekday=request.POST.get("charge_weekday"),
                charge_month_day=request.POST.get("charge_month_day"),
                scholarship_fund_id=request.POST.get("scholarship_fund_id"),
                scholarship_full_rate=request.POST.get("scholarship_full_rate"),
                scholarship_parent_amount=request.POST.get("scholarship_parent_amount"),
                description=request.POST.get("plan_description"),
                plan_id=request.POST.get("plan_id") or None,
                create_new=request.POST.get("create_plan") == "1",
            )
            if posted:
                count = len(posted)
                charge_word = "charge" if count == 1 else "charges"
                messages.success(
                    request,
                    f"Billing plan updated. Posted {count} {charge_word} to the ledger.",
                )
                return redirect(redirect_url)
            messages.success(request, "Billing plan updated.")
            _log_activity(
                request,
                "plan",
                action_label="Saved billing plan",
                object_type="family",
                object_label=family.name,
                details=request.POST.get("child_name", ""),
            )
        elif action == "delete_plan":
            if not permissions.get("can_edit_family_plans"):
                raise ValueError("Your role cannot edit family billing plans.")
            delete_child_billing_plan(
                family,
                request.POST.get("child_name", "").strip(),
                request.POST.get("plan_id"),
            )
            messages.success(request, "Billing plan removed.")
            _log_activity(
                request,
                "plan",
                action_label="Removed billing plan",
                object_type="family",
                object_label=family.name,
                details=request.POST.get("child_name", ""),
            )
        elif action == "update_program":
            if area != "admin":
                raise ValueError("Only portal admin can change a member program.")
            from .drop_off_services import set_child_drop_off
            from .models import PortalChild

            child = PortalChild.objects.filter(
                family=family,
                name=request.POST.get("child_name", "").strip(),
            ).first()
            if not child:
                raise ValueError("Child not found on this account.")
            set_child_drop_off(child, request.POST.get("program") == "drop_off")
            if child.is_drop_off:
                messages.success(
                    request,
                    f"{child.name} is now on the drop-off program. The Drop-off tab is on their parent portal.",
                )
            else:
                messages.success(request, f"{child.name} is now on regular after-school.")
        else:
            messages.error(request, "Unknown billing action.")
    except ValueError as exc:
        messages.error(request, str(exc))

    return redirect(_portal_next_url(request, redirect_url))


@require_POST
def staff_update_child_school(request):
    from django.conf import settings

    from .member_admin import rename_children_school, resolve_family, update_child_school
    from .models import PortalChild
    from .staff_auth import (
        get_staff_account,
        is_admin_portal_authenticated,
        is_staff_portal_authenticated,
        resolve_staff_unit,
    )

    fallback = reverse("portal_staff_page", kwargs={"page": "families"})
    staff_ok = is_staff_portal_authenticated(request)
    admin_ok = is_admin_portal_authenticated(request)
    from .parent_auth import portal_preview_mode

    if not portal_preview_mode() and not staff_ok and not admin_ok:
        login_url = getattr(settings, "PORTAL_STAFF_LOGIN_URL", "/portal/staff/login/")
        return redirect(f"{login_url}?next={request.get_full_path()}")

    if not _needs_live(request):
        return redirect(_portal_next_url(request, fallback))

    unit = None
    if staff_ok and not admin_ok:
        unit = resolve_staff_unit(request)
        if not unit and get_staff_account(request.user):
            messages.error(request, "Portal unit not configured.")
            return redirect(_portal_next_url(request, fallback))

    school = request.POST.get("school", "").strip()
    action = request.POST.get("action", "update")
    try:
        if action == "rename_group":
            child_ids = [value for value in request.POST.getlist("child_ids") if value]
            count = rename_children_school(child_ids, school, unit=unit)
            if count == 1:
                messages.success(request, "School updated for 1 child.")
            else:
                messages.success(request, f"School updated for {count} children.")
        else:
            child = None
            application = None
            child_id = request.POST.get("child_id", "").strip()
            application_id = request.POST.get("application_id", "").strip()
            if child_id:
                children = PortalChild.objects.select_related("family", "unit")
                if unit:
                    from .unit_visibility import child_unit_q

                    children = children.filter(child_unit_q(unit))
                child = children.filter(pk=child_id).first()
            if application_id:
                from enrollment.models import EnrollmentApplication
                from enrollment.locations import enrollment_keys_for_unit

                applications = EnrollmentApplication.objects.select_related("portal_family")
                if unit:
                    applications = applications.filter(program_location__in=enrollment_keys_for_unit(unit))
                application = applications.filter(pk=application_id).first()
                if not child and application and application.portal_family:
                    family = resolve_family(
                        family_slug=application.portal_family.slug,
                        family_id=application.portal_family_id,
                        unit=unit,
                    )
                    if family:
                        child_name = f"{application.student_first_name} {application.student_last_name}".strip()
                        child = family.children.filter(name__iexact=child_name).first()
            if not child and not application:
                raise ValueError("Child not found.")
            update_child_school(child=child, application=application, school=school)
            messages.success(request, f"School updated to {school}.")
    except ValueError as exc:
        messages.error(request, str(exc))

    return redirect(_portal_next_url(request, fallback))


@require_POST
def family_email_send(request, family_slug):
    from django.conf import settings

    from .member_admin import parent_email_for_family, resolve_family, send_family_parent_email
    from .parent_auth import portal_preview_mode
    from .staff_auth import (
        get_staff_account,
        is_admin_portal_authenticated,
        is_staff_portal_authenticated,
        resolve_staff_unit,
    )

    staff_ok = is_staff_portal_authenticated(request)
    admin_ok = is_admin_portal_authenticated(request)
    if not portal_preview_mode() and not staff_ok and not admin_ok:
        login_url = getattr(settings, "PORTAL_STAFF_LOGIN_URL", "/portal/staff/login/")
        return redirect(f"{login_url}?next={request.get_full_path()}")

    if admin_ok and not staff_ok:
        fallback = reverse("portal_admin_family_email", kwargs={"family_slug": family_slug})
        unit = None
    else:
        fallback = reverse("portal_staff_family_email", kwargs={"family_slug": family_slug})
        unit = resolve_staff_unit(request)
        if not unit and get_staff_account(request.user) and not admin_ok:
            messages.error(request, "Portal unit not configured.")
            return redirect(fallback)

    if not _needs_live(request):
        return redirect(_portal_next_url(request, fallback))

    family = resolve_family(
        family_slug=family_slug,
        family_id=_family_id_param(request),
        unit=unit,
    )
    if not family:
        messages.error(request, "Family not found.")
        return redirect("portal_staff_page" if staff_ok and not admin_ok else "portal_admin_page", page="families")

    reply_to = ""
    if request.user.is_authenticated:
        reply_to = (request.user.email or "").strip()
    try:
        from .member_admin import parse_compose_cc
        from .parent_email_log import collect_email_attachments

        attachments = collect_email_attachments(request.FILES.getlist("attachments"))
        cc_emails = parse_compose_cc(request.POST)
        sent, total = send_family_parent_email(
            family,
            request.POST.get("subject"),
            request.POST.get("body"),
            reply_to=reply_to or None,
            attachments=attachments,
            sender=request.user if request.user.is_authenticated else None,
            cc=cc_emails,
            staff_sender=request.user if request.user.is_authenticated else None,
        )
        if sent:
            messages.success(request, f"Email sent to {parent_email_for_family(family)}.")
            _log_activity(
                request,
                "email",
                action_label="Sent email",
                object_type="family",
                object_label=family.name,
                details=request.POST.get("subject", ""),
            )
        else:
            messages.error(
                request,
                "The message was not sent. Email is not configured on this server yet.",
            )
    except ValueError as exc:
        messages.error(request, str(exc))

    return redirect(_portal_next_url(request, _with_family_id(fallback, family)))


@require_POST
def family_member_info_save(request, family_slug):
    from django.conf import settings

    from .member_admin import resolve_family, update_family_member_info
    from .parent_auth import portal_preview_mode
    from .staff_auth import (
        get_staff_account,
        is_admin_portal_authenticated,
        is_staff_portal_authenticated,
        resolve_staff_unit,
    )

    staff_ok = is_staff_portal_authenticated(request)
    admin_ok = is_admin_portal_authenticated(request)
    if not portal_preview_mode() and not staff_ok and not admin_ok:
        login_url = getattr(settings, "PORTAL_STAFF_LOGIN_URL", "/portal/staff/login/")
        return redirect(f"{login_url}?next={request.get_full_path()}")

    if admin_ok and not staff_ok:
        fallback = reverse("portal_admin_family_detail", kwargs={"family_slug": family_slug})
        unit = None
    else:
        fallback = reverse("portal_staff_family_detail", kwargs={"family_slug": family_slug})
        unit = resolve_staff_unit(request)
        if not unit and get_staff_account(request.user) and not admin_ok:
            messages.error(request, "Portal unit not configured.")
            return redirect(fallback)

    if not _needs_live(request):
        return redirect(_portal_next_url(request, fallback))

    family = resolve_family(
        family_slug=family_slug,
        family_id=_family_id_param(request),
        unit=unit,
    )
    if not family:
        messages.error(request, "Family not found.")
        return redirect("portal_staff_page" if staff_ok and not admin_ok else "portal_admin_page", page="families")

    actor = ""
    if request.user.is_authenticated:
        actor = (request.user.get_full_name() or request.user.username or "").strip()
    try:
        _info, changes = update_family_member_info(
            family,
            {
                "family_name": request.POST.get("family_name", ""),
                "home_address": request.POST.get("home_address", ""),
                "primary_first_name": request.POST.get("primary_first_name", ""),
                "primary_last_name": request.POST.get("primary_last_name", ""),
                "primary_email": request.POST.get("primary_email", ""),
                "primary_phone": request.POST.get("primary_phone", ""),
                "secondary_first_name": request.POST.get("secondary_first_name", ""),
                "secondary_last_name": request.POST.get("secondary_last_name", ""),
                "secondary_email": request.POST.get("secondary_email", ""),
                "secondary_phone": request.POST.get("secondary_phone", ""),
            },
            actor=actor,
        )
        if changes:
            messages.success(request, "Member information saved. Parent login email is up to date.")
        else:
            messages.success(request, "Member information is already up to date.")
        _log_activity(
            request,
            "save",
            action_label="Saved family",
            object_type="family",
            object_label=family.name,
            details="; ".join(changes) if changes else "",
        )
    except ValueError as exc:
        messages.error(request, str(exc))

    return redirect(_portal_next_url(request, _with_family_id(fallback, family)))


@require_POST
def family_child_status(request, family_slug):
    from django.conf import settings

    from .member_admin import resolve_family, set_child_active
    from .models import PortalChild
    from .parent_auth import portal_preview_mode
    from .staff_auth import (
        get_staff_account,
        is_admin_portal_authenticated,
        is_staff_portal_authenticated,
        resolve_staff_unit,
    )
    from .unit_visibility import child_belongs_to_unit

    staff_ok = is_staff_portal_authenticated(request)
    admin_ok = is_admin_portal_authenticated(request)
    if not portal_preview_mode() and not staff_ok and not admin_ok:
        login_url = getattr(settings, "PORTAL_STAFF_LOGIN_URL", "/portal/staff/login/")
        return redirect(f"{login_url}?next={request.get_full_path()}")

    if admin_ok and not staff_ok:
        fallback = reverse("portal_admin_family_detail", kwargs={"family_slug": family_slug})
        families_page = reverse("portal_admin_page", kwargs={"page": "families"})
        unit = None
    else:
        fallback = reverse("portal_staff_family_detail", kwargs={"family_slug": family_slug})
        families_page = reverse("portal_staff_page", kwargs={"page": "families"})
        unit = resolve_staff_unit(request)
        if not unit and get_staff_account(request.user) and not admin_ok:
            messages.error(request, "Portal unit not configured.")
            return redirect(fallback)

    if not _needs_live(request):
        return redirect(_portal_next_url(request, fallback))

    family = resolve_family(
        family_slug=family_slug,
        family_id=_family_id_param(request),
        unit=unit,
    )
    if not family:
        messages.error(request, "Family not found.")
        return redirect("portal_staff_page" if staff_ok and not admin_ok else "portal_admin_page", page="families")

    child = PortalChild.objects.filter(pk=request.POST.get("child_id"), family=family).first()
    if not child or not child_belongs_to_unit(child, unit):
        messages.error(request, "Child not found.")
        return redirect(_portal_next_url(request, _with_family_id(fallback, family)))

    make_active = request.POST.get("active") == "1"
    try:
        if make_active:
            from .withdrawal_services import reactivate_child

            program_key = (request.POST.get("program_key") or "").strip()
            billing_plan = (request.POST.get("billing_plan") or "").strip()
            amount = (request.POST.get("billing_amount") or "").strip()
            next_charge_date = (request.POST.get("next_charge_date") or "").strip()
            if not billing_plan or not next_charge_date:
                raise ValueError(
                    "Reactivation needs the program, rate, billing frequency, and a new billing start date."
                )
            reactivate_child(
                child,
                program_key=program_key,
                billing_plan=billing_plan,
                amount=amount or None,
                next_charge_date=next_charge_date,
                charge_weekday=request.POST.get("charge_weekday"),
                charge_month_day=request.POST.get("charge_month_day"),
            )
        else:
            withdrawal_date = (request.POST.get("withdrawal_date") or "").strip()
            withdrawal_reason = (request.POST.get("withdrawal_reason") or "").strip()
            if not withdrawal_date or not withdrawal_reason:
                raise ValueError("Withdrawal needs an effective date and a reason.")
            set_child_active(
                child,
                False,
                withdrawal_date=withdrawal_date,
                withdrawal_reason=withdrawal_reason,
                note=request.POST.get("withdrawal_note") or "",
            )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(_portal_next_url(request, _with_family_id(fallback, family)))

    if make_active:
        messages.success(
            request,
            f"{child.name} is active again. Confirm the new billing start date on Plans if you need to adjust it. "
            "No charges were posted for the inactive period.",
        )
        default_next = _with_family_id(fallback, family)
    else:
        messages.success(
            request,
            f"{child.name} is withdrawn. Their account, ledger, receipts, attendance history, and 4Cs contracts stay. "
            "Recurring billing for withdrawn programs is stopped. Open the Inactive tab to find them.",
        )
        default_next = families_page + "?tab=inactive"
    _log_activity(
        request,
        "save",
        action_label="Made child active" if make_active else "Made child inactive",
        object_type="child",
        object_label=child.name,
        details=family.name,
    )
    return redirect(_portal_next_url(request, default_next))


@require_POST
def family_child_unit(request, family_slug):
    from django.conf import settings

    from .member_admin import is_placeholder_unit, resolve_family, switch_child_unit
    from .models import PortalChild, PortalUnit
    from .parent_auth import portal_preview_mode
    from .staff_auth import (
        can_switch_member_unit,
        get_staff_account,
        is_admin_portal_authenticated,
        is_staff_portal_authenticated,
        resolve_staff_unit,
    )
    from .unit_visibility import child_belongs_to_unit, family_visible_to_unit

    staff_ok = is_staff_portal_authenticated(request)
    admin_ok = is_admin_portal_authenticated(request)
    if not portal_preview_mode() and not staff_ok and not admin_ok:
        login_url = getattr(settings, "PORTAL_STAFF_LOGIN_URL", "/portal/staff/login/")
        return redirect(f"{login_url}?next={request.get_full_path()}")

    if admin_ok and not staff_ok:
        fallback = reverse("portal_admin_family_detail", kwargs={"family_slug": family_slug})
        families_page = reverse("portal_admin_page", kwargs={"page": "families"})
        unit = None
        portal_area = "admin"
    else:
        fallback = reverse("portal_staff_family_detail", kwargs={"family_slug": family_slug})
        families_page = reverse("portal_staff_page", kwargs={"page": "families"})
        # Destination site is POST unit_slug. Do not treat that as the staff
        # person's current working school — program directors can see every
        # site, so that collision hid the child and skipped the move.
        unit = resolve_staff_unit(request, allow_posted_slug=False)
        portal_area = "staff"
        if not unit and get_staff_account(request.user) and not admin_ok:
            messages.error(request, "Portal unit not configured.")
            return redirect(fallback)

    if not can_switch_member_unit(get_staff_account(request.user), portal_area):
        messages.error(request, "You cannot change this child's program site.")
        return redirect(_portal_next_url(request, fallback))

    if not _needs_live(request):
        return redirect(_portal_next_url(request, fallback))

    family = resolve_family(
        family_slug=family_slug,
        family_id=_family_id_param(request),
        unit=unit,
    )
    if not family:
        messages.error(request, "Family not found.")
        return redirect("portal_staff_page" if staff_ok and not admin_ok else "portal_admin_page", page="families")

    child = PortalChild.objects.filter(pk=request.POST.get("child_id"), family=family).first()
    if not child or not child_belongs_to_unit(child, unit):
        messages.error(request, "Child not found.")
        return redirect(_portal_next_url(request, _with_family_id(fallback, family)))

    new_unit = PortalUnit.objects.filter(slug=(request.POST.get("unit_slug") or "").strip(), is_active=True).first()
    if not new_unit or is_placeholder_unit(new_unit):
        messages.error(request, "Choose a program site.")
        return redirect(_portal_next_url(request, _with_family_id(fallback, family)))

    try:
        result = switch_child_unit(child, new_unit)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(_portal_next_url(request, _with_family_id(fallback, family)))

    family = result["family"] or family
    child = result["child"]
    old_unit = result["old_unit"]
    old_label = old_unit.name if old_unit else "the previous site"
    if result["changed"]:
        messages.success(
            request,
            f"{child.name} now attends {new_unit.name}. They stay on this family account. "
            f"Ledger and attendance history stay. New attendance and reports use {new_unit.name}.",
        )
        _log_activity(
            request,
            "save",
            action_label="Changed child unit",
            object_type="child",
            object_label=child.name,
            details=f"{family.name}: {old_label} → {new_unit.name}",
            unit=new_unit,
        )
    else:
        messages.success(request, f"{child.name} is already at {new_unit.name}.")

    fallback = reverse(
        "portal_admin_family_detail" if portal_area == "admin" else "portal_staff_family_detail",
        kwargs={"family_slug": family.slug},
    )
    if unit and not family_visible_to_unit(family, unit):
        default_next = families_page
    else:
        default_next = _with_family_id(fallback, family)
    return redirect(_portal_next_url(request, default_next))


@require_POST
def application_program_status(request, app_slug):
    from django.conf import settings

    from enrollment.portal_integration import get_application_by_reference, program_display_for_application
    from portal.care_program import program_action_label
    from portal.member_admin import set_application_active
    from portal.parent_auth import portal_preview_mode
    from portal.staff_auth import (
        get_staff_account,
        is_admin_portal_authenticated,
        is_staff_portal_authenticated,
        resolve_staff_unit,
    )
    from portal.unit_visibility import application_belongs_to_unit

    staff_ok = is_staff_portal_authenticated(request)
    admin_ok = is_admin_portal_authenticated(request)
    if not portal_preview_mode() and not staff_ok and not admin_ok:
        login_url = getattr(settings, "PORTAL_STAFF_LOGIN_URL", "/portal/staff/login/")
        return redirect(f"{login_url}?next={request.get_full_path()}")

    if admin_ok and not staff_ok:
        fallback = reverse("portal_admin_application_detail", kwargs={"app_slug": app_slug})
        unit = None
    else:
        fallback = reverse("portal_staff_application_detail", kwargs={"app_slug": app_slug})
        unit = resolve_staff_unit(request)
        if not unit and get_staff_account(request.user) and not admin_ok:
            messages.error(request, "Portal unit not configured.")
            return redirect(fallback)

    if not _needs_live(request):
        return redirect(_portal_next_url(request, fallback))

    app = get_application_by_reference(app_slug)
    if not app:
        messages.error(request, "Application not found.")
        return redirect("portal_staff_page" if staff_ok and not admin_ok else "portal_admin_page", page="applications")

    if unit and not application_belongs_to_unit(app, unit) and not admin_ok:
        messages.error(request, "Application not found.")
        return redirect(fallback)

    make_active = request.POST.get("active") == "1"
    try:
        if make_active:
            from portal.withdrawal_services import reactivate_program

            billing_plan = (request.POST.get("billing_plan") or "").strip()
            amount = (request.POST.get("billing_amount") or "").strip()
            next_charge_date = (request.POST.get("next_charge_date") or "").strip()
            if not billing_plan or not next_charge_date:
                raise ValueError(
                    "Restoring this program needs the rate, billing frequency, and a new billing start date."
                )
            reactivate_program(
                app,
                billing_plan=billing_plan,
                amount=amount or None,
                next_charge_date=next_charge_date,
                charge_weekday=request.POST.get("charge_weekday"),
                charge_month_day=request.POST.get("charge_month_day"),
            )
        else:
            withdrawal_date = (request.POST.get("withdrawal_date") or "").strip()
            withdrawal_reason = (request.POST.get("withdrawal_reason") or "").strip()
            if not withdrawal_date or not withdrawal_reason:
                raise ValueError("Making this program inactive needs an effective date and a reason.")
            set_application_active(
                app,
                False,
                withdrawal_date=withdrawal_date,
                withdrawal_reason=withdrawal_reason,
                note=request.POST.get("withdrawal_note") or "",
            )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(_portal_next_url(request, fallback))

    child_name = f"{app.student_first_name} {app.student_last_name}".strip()
    program_label = program_display_for_application(app, short=True) or app.get_program_display() or "this program"
    program_short = program_action_label(app)
    if make_active:
        messages.success(
            request,
            f"{child_name}'s {program_label} application is active again. They will show on {program_short} attendance.",
        )
    else:
        messages.success(
            request,
            f"{child_name}'s {program_label} application is inactive. They stay off {program_short} attendance. "
            "Other programs for this child are unchanged. Use Make this application active to restore it.",
        )
    family = app.portal_family
    if family:
        if admin_ok and not staff_ok:
            fallback = reverse("portal_admin_family_detail", kwargs={"family_slug": family.slug})
        else:
            fallback = reverse("portal_staff_family_detail", kwargs={"family_slug": family.slug})
        fallback = _with_family_id(fallback, family)
    _log_activity(
        request,
        "save",
        action_label="Made application active" if make_active else "Made application inactive",
        object_type="application",
        object_label=f"{child_name} · {program_label}",
        details=family.name if family else program_label,
    )
    return redirect(_portal_next_url(request, fallback))


@require_POST
def family_parent_password_reset(request, family_slug):
    from django.conf import settings

    from .member_admin import (
        reset_parent_portal_password,
        resolve_family,
        send_parent_password_reset_link,
        staff_flash_from_password_reset,
        store_parent_password_reset_flash,
    )
    from .parent_auth import portal_preview_mode
    from .staff_auth import (
        get_staff_account,
        is_admin_portal_authenticated,
        is_staff_portal_authenticated,
        resolve_staff_unit,
    )

    staff_ok = is_staff_portal_authenticated(request)
    admin_ok = is_admin_portal_authenticated(request)
    if not portal_preview_mode() and not staff_ok and not admin_ok:
        login_url = getattr(settings, "PORTAL_STAFF_LOGIN_URL", "/portal/staff/login/")
        return redirect(f"{login_url}?next={request.get_full_path()}")

    if admin_ok and not staff_ok:
        fallback = reverse("portal_admin_family_detail", kwargs={"family_slug": family_slug})
        unit = None
    else:
        fallback = reverse("portal_staff_family_detail", kwargs={"family_slug": family_slug})
        unit = resolve_staff_unit(request)
        if not unit and get_staff_account(request.user) and not admin_ok:
            messages.error(request, "Portal unit not configured.")
            return redirect(fallback)

    if not _needs_live(request):
        return redirect(_portal_next_url(request, fallback))

    family = resolve_family(
        family_slug=family_slug,
        family_id=_family_id_param(request),
        unit=unit,
    )
    if not family:
        messages.error(request, "Family not found.")
        return redirect("portal_staff_page" if staff_ok and not admin_ok else "portal_admin_page", page="families")

    actor = ""
    if request.user.is_authenticated:
        actor = (request.user.get_full_name() or request.user.username or "").strip()
    sender = request.user if request.user.is_authenticated else None
    action = (request.POST.get("action") or "").strip()
    password = request.POST.get("password", "")
    confirm = request.POST.get("confirm_password", "")
    generate = request.POST.get("generate") == "1"
    send_link = action == "send_link" or (not action and not password and not generate)

    if send_link:
        try:
            reset = send_parent_password_reset_link(
                family,
                actor=actor,
                request=request,
                sender=sender,
            )
            store_parent_password_reset_flash(request, staff_flash_from_password_reset(reset))
            messages.success(
                request,
                f"We emailed {reset['email']} a link to create a new password. "
                f"The link expires in {reset['expires_hours']} hours and can be used once. "
                "You cannot see the old password.",
            )
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect(_portal_next_url(request, f"{_with_family_id(fallback, family)}#reset-parent-password"))
        return redirect(_portal_next_url(request, f"{_with_family_id(fallback, family)}#parent-password-once"))

    if not generate and password != confirm:
        messages.error(request, "The new password and confirmation do not match.")
        return redirect(_portal_next_url(request, f"{_with_family_id(fallback, family)}#reset-parent-password"))

    try:
        reset = reset_parent_portal_password(
            family,
            password,
            actor=actor,
            generate=generate,
        )
        store_parent_password_reset_flash(request, staff_flash_from_password_reset(reset))
        messages.success(
            request,
            "Temporary parent password set. Copy it now — it will not be shown again. "
            "You cannot look up the old password.",
        )
        _log_activity(
            request,
            "password_reset",
            action_label="Reset parent password",
            object_type="family",
            object_label=family.name,
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(_portal_next_url(request, f"{_with_family_id(fallback, family)}#reset-parent-password"))

    return redirect(_portal_next_url(request, f"{_with_family_id(fallback, family)}#parent-password-once"))


@require_POST
@staff_login_required_post
def staff_create_application(request):
    from enrollment.staff_application import create_staff_application

    redirect_url = reverse("portal_staff_page", kwargs={"page": "applications"})
    if not _needs_live(request):
        return redirect(redirect_url)

    from .staff_auth import resolve_staff_unit

    unit = resolve_staff_unit(request)
    if not unit:
        messages.error(request, "Portal unit not configured.")
        return redirect(redirect_url)

    form = {
        "family_name": request.POST.get("family_name", ""),
        "primary_parent_name": request.POST.get("primary_parent_name", ""),
        "email": request.POST.get("email", ""),
        "phone": request.POST.get("phone", ""),
        "home_address": request.POST.get("home_address", ""),
        "student_first_name": request.POST.get("student_first_name", ""),
        "student_last_name": request.POST.get("student_last_name", ""),
        "student_dob": parse_date(request.POST.get("student_dob") or ""),
        "grade": request.POST.get("grade", "1"),
        "returning_member": request.POST.get("returning_member", "no"),
        "payment_method": request.POST.get("payment_method", "private_pay"),
        "payment_method_other": request.POST.get("payment_method_other", ""),
        "action": request.POST.get("action", "submit"),
    }
    if not all([form["family_name"], form["email"], form["student_first_name"], form["student_last_name"]]):
        messages.error(request, "Family name, email, and child name are required.")
        return redirect("portal_staff_page", page="create-application")

    try:
        app = create_staff_application(form, unit)
        from core.email_service import email_is_configured
        from enrollment.notifications import send_application_submitted_emails

        staff_sent, parent_sent = send_application_submitted_emails(
            app,
            staff_created=True,
            save_draft=form.get("action") == "draft",
        )
        if not email_is_configured():
            messages.warning(
                request,
                "Application saved, but email is not configured on the server — no notifications were sent. "
                "Set EMAIL_HOST, EMAIL_HOST_USER, and EMAIL_HOST_PASSWORD in Render.",
            )
        elif not staff_sent and not parent_sent:
            messages.warning(
                request,
                "Application saved, but confirmation emails could not be sent. Check Render logs and SMTP settings.",
            )
        elif not parent_sent:
            messages.warning(
                request,
                f"Application created for {app.student_first_name} {app.student_last_name}. "
                "Staff was notified, but the parent confirmation email failed.",
            )
        elif not staff_sent:
            messages.warning(
                request,
                f"Application created for {app.student_first_name} {app.student_last_name}. "
                "Parent was notified, but the staff alert email failed.",
            )
        else:
            messages.success(
                request,
                f"Application created for {app.student_first_name} {app.student_last_name}. "
                "Staff and parent notified by email.",
            )
    except Exception as exc:
        messages.error(request, f"Could not create application: {exc}")
        return redirect("portal_staff_page", page="create-application")

    return redirect("portal_staff_application_detail", app_slug=str(app.reference))


@require_POST
@staff_login_required_post
def staff_agency_action(request):
    from django.utils.dateparse import parse_date

    from .agency_services import add_agency_child, post_agency_remittance
    from .billing_services import post_payment
    from .staff_auth import resolve_staff_unit

    redirect_url = reverse("portal_staff_page", kwargs={"page": "agency"})
    from .staff_auth import staff_billing_forbidden

    blocked = staff_billing_forbidden(request)
    if blocked:
        return blocked
    if not _needs_live(request):
        return redirect(redirect_url)

    unit = resolve_staff_unit(request)
    if not unit:
        messages.error(request, "Portal unit not configured.")
        return redirect(redirect_url)

    action = request.POST.get("action", "")
    try:
        if action == "add_child":
            add_agency_child(
                unit,
                request.POST.get("family_slug", "").strip(),
                request.POST.get("child_name", ""),
                request.POST.get("grade", ""),
                request.POST.get("auth_number", ""),
                request.POST.get("weekly_copay", "0"),
                request.POST.get("weekly_agency_rate", "0"),
                program_label=request.POST.get("program", ""),
                notes=request.POST.get("notes", ""),
                auth_start=parse_date(request.POST.get("auth_start") or "") if request.POST.get("auth_start") else None,
                auth_end=parse_date(request.POST.get("auth_end") or "") if request.POST.get("auth_end") else None,
            )
            messages.success(request, "4Cs child saved and linked to agency billing.")
            _log_activity(
                request,
                "agency",
                action_label="Saved 4Cs",
                object_type="child",
                object_label=request.POST.get("child_name", ""),
                unit=unit,
            )
        elif action == "remittance":
            allocations = []
            for key, value in request.POST.items():
                if key.startswith("alloc_") and value:
                    profile_id = key.replace("alloc_", "")
                    allocations.append({"profile_id": profile_id, "amount": value})
            post_agency_remittance(
                unit,
                parse_date(request.POST.get("date") or "") or timezone.localdate(),
                request.POST.get("reference", ""),
                request.POST.get("total_amount", ""),
                allocations,
            )
            messages.success(request, "Agency remittance posted to 4Cs accounts.")
        elif action == "copay":
            from .billing_services import get_family_for_billing

            family = get_family_for_billing(request.POST.get("family_slug", ""), unit)
            if not family:
                raise ValueError("Family not found.")
            from .billing_services import staff_payment_method_label, staff_payment_note
            from .payment_refs import reject_raw_card_fields

            reject_raw_card_fields(request.POST)
            method = request.POST.get("method") or request.POST.get("method_label", "cash")
            note, reference = staff_payment_note(
                method,
                request.POST.get("note", "Weekly copay"),
                check_number=request.POST.get("check_number", ""),
                money_order_number=request.POST.get("money_order_number", ""),
            )
            post_payment(
                family,
                request.POST.get("child_name", "").strip(),
                request.POST.get("amount", ""),
                parse_date(request.POST.get("date") or "") or timezone.localdate(),
                staff_payment_method_label(method),
                note,
                reference_number=reference,
            )
            messages.success(request, "Parent copay posted to regular family billing.")
        else:
            messages.error(request, "Unknown agency action.")
    except ValueError as exc:
        messages.error(request, str(exc))

    return redirect(redirect_url)


@require_POST
def agency_week_received(request):
    from .agency_weeks import mark_agency_week_received, refresh_agency_expected_balance
    from .models import PortalAgencyContractWeek
    from .staff_auth import staff_can_access_agency_profile

    area, denied = _require_4cs_write(request)
    fallback = reverse("portal_staff_page", kwargs={"page": "agency"})
    if (area or request.POST.get("portal_area")) == "admin":
        fallback = reverse("portal_admin_page", kwargs={"page": "agencies"})
    if denied:
        return denied
    if area == "admin":
        fallback = reverse("portal_admin_page", kwargs={"page": "agencies"})
    if not _needs_live(request):
        return redirect(_portal_next_url(request, fallback))
    week = (
        PortalAgencyContractWeek.objects.select_related("profile", "profile__family", "profile__child", "profile__unit")
        .filter(pk=request.POST.get("week_id"))
        .first()
    )
    if not week or not staff_can_access_agency_profile(request, week.profile, area):
        messages.error(request, "Agency week not found.")
        return redirect(_portal_next_url(request, fallback))
    received = request.POST.get("received") in ("1", "on", "true", "yes")
    mark_agency_week_received(week, received=received)
    refresh_agency_expected_balance(week.profile)
    if received:
        messages.success(
            request,
            f"Marked {week.profile.child.name} agency week as received. This stays on the 4Cs tab, not the parent ledger.",
        )
    else:
        messages.success(request, "Unchecked received for that agency week.")
    return redirect(_portal_next_url(request, fallback))


@require_POST
def agency_contract_dates(request):
    from .agency_services import update_agency_contract_dates
    from .staff_auth import staff_can_access_agency_profile

    area, denied = _require_4cs_write(request)
    fallback = reverse("portal_staff_page", kwargs={"page": "agency"})
    if (area or request.POST.get("portal_area")) == "admin":
        fallback = reverse("portal_admin_page", kwargs={"page": "agencies"})
    if denied:
        return denied
    if area == "admin":
        fallback = reverse("portal_admin_page", kwargs={"page": "agencies"})
    if not _needs_live(request):
        return redirect(_portal_next_url(request, fallback))
    profile = _posted_agency_profile(request, area)
    if not profile or not staff_can_access_agency_profile(request, profile, area):
        messages.error(request, "4Cs contract not found.")
        return redirect(_portal_next_url(request, fallback))
    try:
        update_agency_contract_dates(
            profile,
            parse_date(request.POST.get("auth_start") or "") or None,
            parse_date(request.POST.get("auth_end") or "") or None,
            child_name=request.POST.get("child_name"),
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(_portal_next_url(request, fallback))
    profile.refresh_from_db()
    messages.success(
        request,
        f"Updated {profile.child.name} contract. Weeks on this contract follow the start and end dates.",
    )
    _log_activity(
        request,
        "agency",
        action_label="Updated 4Cs contract",
        object_type="agency",
        object_label=f"{profile.child.name} {profile.auth_start}–{profile.auth_end}",
    )
    return redirect(_portal_next_url(request, fallback))


@require_POST
def agency_contract_delete(request):
    from .agency_services import delete_agency_profile
    from .staff_auth import staff_can_access_agency_profile

    area, denied = _require_4cs_write(request)
    fallback = reverse("portal_staff_page", kwargs={"page": "agency"})
    if (area or request.POST.get("portal_area")) == "admin":
        fallback = reverse("portal_admin_page", kwargs={"page": "agencies"})
    if denied:
        return denied
    if area == "admin":
        fallback = reverse("portal_admin_page", kwargs={"page": "agencies"})
    if not _needs_live(request):
        return redirect(_portal_next_url(request, fallback))
    profile = _posted_agency_profile(request, area)
    if not profile or not staff_can_access_agency_profile(request, profile, area):
        messages.error(request, "4Cs contract not found.")
        return redirect(_portal_next_url(request, fallback))
    family, _child, label = delete_agency_profile(profile)
    messages.success(
        request,
        f"Deleted the 4Cs contract for {label}. Agency weeks and the agency ledger for that contract are gone. Parent copay charges on Billing stay.",
    )
    _log_activity(
        request,
        "agency",
        action_label="Deleted 4Cs contract",
        object_type="agency",
        object_label=label,
    )
    if family:
        if area == "admin":
            fallback = reverse("portal_admin_family_agency", kwargs={"family_slug": family.slug})
            fallback = f"{fallback}?id={family.pk}"
        else:
            fallback = reverse("portal_staff_family_agency", kwargs={"family_slug": family.slug})
    return redirect(_portal_next_url(request, fallback))


@require_POST
@parent_login_required_post
def parent_profile_save(request):
    import json

    from .parent_auth import get_parent_account, portal_preview_mode
    from .parent_services import submit_profile_change_request

    if portal_preview_mode():
        return redirect("portal_parent_page", page="profile")
    account = get_parent_account(request.user)
    if not account:
        return redirect("portal_parent_login")

    changes = {}
    for key in (
        "home_address",
        "primary_name",
        "primary_phone",
        "primary_email",
        "secondary_name",
        "secondary_phone",
        "secondary_email",
    ):
        value = request.POST.get(key, "").strip()
        if value:
            changes[key] = value
    emergency = request.POST.get("emergency_contacts_json", "")
    if emergency:
        try:
            changes["emergency_contacts"] = json.loads(emergency)
        except json.JSONDecodeError:
            pass
    try:
        submit_profile_change_request(account, changes)
        messages.success(request, "Profile changes submitted for staff review.")
        _log_activity(
            request,
            "save",
            action_label="Saved family",
            object_type="family",
            object_label=account.family.name,
        )
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("portal_parent_page", page="profile")


@require_POST
@parent_login_required_post
def parent_emergency_contact_add(request):
    from .emergency_contact_services import add_parent_emergency_contact
    from .forms import ParentEmergencyContactForm
    from .parent_auth import get_parent_account, portal_preview_mode

    if portal_preview_mode():
        return redirect("portal_parent_page", page="emergency-contacts")
    account = get_parent_account(request.user)
    if not account:
        return redirect("portal_parent_login")
    form = ParentEmergencyContactForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Name and phone are required to add an emergency contact.")
        return redirect("portal_parent_page", page="emergency-contacts")
    try:
        contact = add_parent_emergency_contact(
            account.family,
            request.POST.get("child_id"),
            form.cleaned_data,
            account=account,
        )
        messages.success(
            request,
            f"Added {contact['name']} as an emergency contact. YEA was emailed so staff know.",
        )
        _log_activity(
            request,
            "save",
            action_label="Added emergency contact",
            object_type="emergency_contact",
            object_label=f"{contact['name']} · {account.family.name}",
            details=f"Parent added emergency contact {contact['name']} for a child on {account.family.name}.",
        )
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("portal_parent_page", page="emergency-contacts")


@require_POST
@parent_login_required_post
def parent_emergency_contact_delete(request):
    from .emergency_contact_services import delete_parent_emergency_contact
    from .parent_auth import get_parent_account, portal_preview_mode

    if portal_preview_mode():
        return redirect("portal_parent_page", page="emergency-contacts")
    account = get_parent_account(request.user)
    if not account:
        return redirect("portal_parent_login")
    if request.POST.get("confirm_delete") != "1":
        messages.error(request, "Confirm delete before removing an emergency contact.")
        return redirect("portal_parent_page", page="emergency-contacts")
    try:
        contact = delete_parent_emergency_contact(
            account.family,
            request.POST.get("child_id"),
            request.POST.get("contact_id"),
            account=account,
        )
        messages.success(
            request,
            f"Removed {contact['name']} from emergency contacts. YEA was emailed so staff know.",
        )
        _log_activity(
            request,
            "delete",
            action_label="Deleted emergency contact",
            object_type="emergency_contact",
            object_label=f"{contact['name']} · {account.family.name}",
            details=f"Parent deleted emergency contact {contact['name']} for a child on {account.family.name}.",
            delete_reason="Parent removed an outdated emergency contact.",
        )
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("portal_parent_page", page="emergency-contacts")


@require_POST
@parent_login_required_post
def parent_account_update(request):
    from django.contrib.auth import authenticate

    from .parent_auth import get_parent_account, portal_preview_mode
    from .parent_services import update_account_settings

    if portal_preview_mode():
        return redirect("portal_parent_page", page="account")
    account = get_parent_account(request.user)
    if not account:
        return redirect("portal_parent_login")

    action = request.POST.get("action", "settings")
    data = {
        "autopay_enabled": request.POST.get("autopay_enabled") == "on",
        "autopay_day": request.POST.get("autopay_day", ""),
        "email_receipts": request.POST.get("email_receipts") == "on",
        "email_reminders": request.POST.get("email_reminders") == "on",
        "sms_reminders": request.POST.get("sms_reminders") == "on",
    }
    if action == "password":
        if request.POST.get("new_password") != request.POST.get("confirm_password"):
            messages.error(request, "New passwords do not match.")
            return redirect("portal_parent_page", page="account")
        if not authenticate(username=account.user.username, password=request.POST.get("current_password", "")):
            messages.error(request, "Current password is incorrect.")
            return redirect("portal_parent_page", page="account")
        data["new_password"] = request.POST.get("new_password")
    elif action == "email":
        data["email"] = request.POST.get("email", "")
    try:
        update_account_settings(account, data)
        messages.success(request, "Account settings saved.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect("portal_parent_page", page="account")


@require_POST
@parent_login_required_post
def parent_policy_sign(request):
    from .parent_auth import get_parent_account, portal_preview_mode
    from .parent_services import sign_policy_for_family

    if portal_preview_mode():
        return redirect("portal_parent_page", page="policies")
    account = get_parent_account(request.user)
    if not account:
        return redirect("portal_parent_login")
    try:
        sign_policy_for_family(
            account.family,
            request.POST.get("child_name", ""),
            request.POST.get("policy_slug", ""),
            request.POST.get("signature_name", ""),
        )
        messages.success(request, "Policy signed successfully.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("portal_parent_page", page="policies")


@require_POST
@parent_login_required_post
def parent_field_trip_sign(request):
    from .field_trip_services import sign_field_trip, start_field_trip_payment
    from .parent_auth import get_parent_account, portal_preview_mode

    if portal_preview_mode():
        return redirect("portal_parent_page", page="field-trips")
    account = get_parent_account(request.user)
    if not account:
        return redirect("portal_parent_login")
    try:
        signup = sign_field_trip(
            account.family,
            request.POST.get("signup_id"),
            request.POST.get("signature_name", ""),
        )
        if signup.status == signup.STATUS_PAID:
            messages.success(request, f"Permission slip signed for {signup.child.name}.")
            return redirect("portal_parent_page", page="field-trips")
        session = start_field_trip_payment(request, account.family, signup)
        if session:
            return redirect(session.url, code=303)
        messages.success(request, "Permission slip signed.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("portal_parent_page", page="field-trips")


@require_POST
@parent_login_required_post
def parent_field_trip_pay(request):
    from .field_trip_services import start_field_trip_payment
    from .models import PortalFieldTripSignup
    from .parent_auth import get_parent_account, portal_preview_mode

    if portal_preview_mode():
        return redirect("portal_parent_page", page="field-trips")
    account = get_parent_account(request.user)
    if not account:
        return redirect("portal_parent_login")
    signup = PortalFieldTripSignup.objects.select_related("trip", "child", "family").filter(
        pk=request.POST.get("signup_id"),
        family=account.family,
    ).first()
    if not signup:
        messages.error(request, "Field trip not found.")
        return redirect("portal_parent_page", page="field-trips")
    if signup.status == signup.STATUS_PENDING:
        messages.error(request, "Sign the permission slip before paying.")
        return redirect("portal_parent_page", page="field-trips")
    try:
        session = start_field_trip_payment(request, account.family, signup)
        if session:
            return redirect(session.url, code=303)
        messages.success(request, "This trip does not require payment.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("portal_parent_page", page="field-trips")


@require_POST
@parent_login_required_post
def parent_dropin_register(request):
    from .parent_auth import get_parent_account, portal_preview_mode
    from .parent_services import ensure_dropin_profile

    if portal_preview_mode():
        return redirect("portal_parent_page", page="drop-in")
    account = get_parent_account(request.user)
    if not account:
        return redirect("portal_parent_login")
    ensure_dropin_profile(account)
    messages.success(request, "Drop-in registration submitted for staff review.")
    return redirect("portal_parent_page", page="drop-in")


@require_POST
@parent_login_required_post
def parent_dropin_book(request):
    from django.utils.dateparse import parse_date

    from .parent_auth import get_parent_account, portal_preview_mode
    from .parent_services import book_dropin_live

    if portal_preview_mode():
        return redirect("portal_parent_page", page="drop-in")
    account = get_parent_account(request.user)
    if not account:
        return redirect("portal_parent_login")
    care_date = parse_date(request.POST.get("date") or "")
    if not care_date:
        messages.error(request, "Select a valid date.")
        return redirect("portal_parent_page", page="drop-in")
    try:
        booking = book_dropin_live(
            account,
            request.POST.get("child", ""),
            request.POST.get("program", "after-school"),
            request.POST.get("location", ""),
            care_date,
        )
        from dropin import constants

        fee = constants.FEE_DOLLARS[booking.program]
        query = (
            f"?source=dropin&booking_id={booking.pk}&child={booking.child}"
            f"&program_label={booking.get_program_display()}&location={booking.get_location_display()}"
            f"&date={booking.date.isoformat()}&amount={fee}"
        )
        messages.success(request, "Drop-in day reserved — continue to payment.")
        return redirect(f"{reverse('portal_parent_payment')}{query}")
    except ValueError as exc:
        messages.warning(request, str(exc))
    return redirect("portal_parent_page", page="drop-in")


from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST


@csrf_exempt
@require_POST
def member_stripe_webhook(request):
    from .stripe_services import handle_member_stripe_webhook

    payload = request.body
    signature = request.META.get("HTTP_STRIPE_SIGNATURE", "")
    try:
        if handle_member_stripe_webhook(payload, signature):
            return HttpResponse(status=200)
        return HttpResponse(status=400)
    except Exception:
        # Stripe retries 500s and will disable the endpoint. Acknowledge the
        # delivery; payment confirmation can be recovered from Checkout.
        return HttpResponse(status=200)


@require_POST
@admin_login_required_post
def admin_member_ops(request):
    from enrollment.portal_integration import get_application_by_reference

    from .member_admin import (
        add_prior_balance,
        apply_discount_to_family,
        create_account_from_application,
        create_parent_account_for_family,
        delete_application_record,
        delete_family_record,
        link_application_to_family,
        link_prior_balance,
        parse_compose_cc,
        resolve_family,
        save_discount_plan,
        send_parent_emails,
        suspend_family,
        unsuspend_family,
        update_application_fields,
    )
    from .models import PortalDiscountPlan, PortalPriorBalance

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="families")

    action = request.POST.get("action", "")
    next_url = request.POST.get("next") or reverse("portal_admin_page", kwargs={"page": "families"})
    family = resolve_family(
        family_slug=request.POST.get("family_slug"),
        family_id=request.POST.get("family_id"),
    )

    try:
        if action == "add_prior_balance":
            add_prior_balance(
                request.POST.get("name", ""),
                request.POST.get("amount", ""),
                request.POST.get("child_name", ""),
                request.POST.get("notes", ""),
            )
            messages.success(request, "Prior balance added to collections.")
            next_url = reverse("portal_admin_page", kwargs={"page": "collections"})
        elif action == "link_prior_balance":
            if not family:
                raise ValueError("Choose a family to link this balance to.")
            link_prior_balance(request.POST.get("balance_id"), family)
            messages.success(request, f"Prior balance linked to {family.name} and posted to their ledger.")
            next_url = _with_family_id(
                reverse("portal_admin_family_billing", kwargs={"family_slug": family.slug}),
                family,
            )
        elif action == "delete_prior_balance":
            reason = _require_delete_reason(request)
            row = PortalPriorBalance.objects.filter(pk=request.POST.get("balance_id"), linked_family__isnull=True).first()
            if not row:
                raise ValueError("Unlinked collection record not found.")
            label = row.name
            row.delete()
            _log_activity(
                request,
                "delete",
                action_label="Deleted collection record",
                object_type="collection",
                object_label=label,
                delete_reason=reason,
            )
            messages.success(request, "Collection record deleted.")
            next_url = reverse("portal_admin_page", kwargs={"page": "collections"})
        elif action == "suspend":
            if not family:
                raise ValueError("Family not found.")
            sent = suspend_family(family, request.POST.get("reason"), request.POST.get("note", ""))
            if sent:
                messages.success(request, f"{family.name} is suspended. A notice was emailed to the primary parent.")
            else:
                messages.warning(request, f"{family.name} is suspended, but no parent email was on file to notify.")
            next_url = _with_family_id(
                reverse("portal_admin_family_billing", kwargs={"family_slug": family.slug}),
                family,
            )
        elif action == "unsuspend":
            if not family:
                raise ValueError("Family not found.")
            unsuspend_family(family)
            messages.success(request, f"{family.name} is no longer suspended.")
            next_url = _with_family_id(
                reverse("portal_admin_family_billing", kwargs={"family_slug": family.slug}),
                family,
            )
        elif action == "create_parent_account":
            if not family:
                raise ValueError("Family not found.")
            username, password = create_parent_account_for_family(
                family,
                request.POST.get("username", ""),
                request.POST.get("password", ""),
                request.POST.get("email", ""),
            )
            messages.success(request, f"Parent login created: {username}. Share the password with the family.")
        elif action == "create_account_from_application":
            app = get_application_by_reference(request.POST.get("app_slug", ""))
            if not app:
                raise ValueError("Application not found.")
            family, username = create_account_from_application(
                app,
                request.POST.get("username", "") or app.family_name or "parent",
                request.POST.get("password", "") or "ChangeMe123!",
            )
            messages.success(
                request,
                f"Portal account created for {family.name}. Username: {username}.",
            )
            next_url = reverse("portal_admin_application_detail", kwargs={"app_slug": str(app.reference)})
        elif action == "merge_family":
            if not family:
                raise ValueError("Family not found.")
            from .family_merge import merge_families
            from .models import PortalFamily

            source = PortalFamily.objects.filter(pk=request.POST.get("source_family_id")).first()
            if not source:
                raise ValueError("Choose the extra family account to merge in.")
            keep, dropped_name = merge_families(family, source)
            messages.success(
                request,
                f"Merged {dropped_name} into {keep.name}. Payments, attendance, applications, "
                "and children are on this one family account now.",
            )
            next_url = _with_family_id(
                reverse("portal_admin_family_detail", kwargs={"family_slug": keep.slug}),
                keep,
            )
        elif action == "delete_family":
            if not family:
                raise ValueError("Family not found.")
            reason = _require_delete_reason(request)
            label = delete_family_record(family)
            _log_activity(
                request,
                "delete",
                action_label="Deleted family",
                object_type="family",
                object_label=label,
                delete_reason=reason,
            )
            messages.success(request, f"Deleted family {label}.")
            next_url = reverse("portal_admin_page", kwargs={"page": "families"})
        elif action == "delete_application":
            reason = _require_delete_reason(request)
            app = get_application_by_reference(request.POST.get("app_slug", ""))
            if not app:
                raise ValueError("Application not found.")
            label = delete_application_record(app)
            _log_activity(
                request,
                "delete",
                action_label="Deleted application",
                object_type="application",
                object_label=label,
                delete_reason=reason,
            )
            messages.success(request, f"Deleted application for {label}.")
            next_url = reverse("portal_admin_page", kwargs={"page": "applications"})
        elif action == "update_application":
            app = get_application_by_reference(request.POST.get("app_slug", ""))
            if not app:
                raise ValueError("Application not found.")
            from .member_admin import application_update_payload

            update_application_fields(app, application_update_payload(app, request.POST))
            messages.success(request, "Application updated.")
            if not request.POST.get("next"):
                next_url = reverse("portal_admin_application_detail", kwargs={"app_slug": str(app.reference)})
        elif action == "link_application":
            app = get_application_by_reference(request.POST.get("app_slug", ""))
            if not app or not family:
                raise ValueError("Choose an application and family to link.")
            link_application_to_family(app, family)
            messages.success(request, f"Linked {app.student_first_name} {app.student_last_name} to {family.name}.")
            next_url = _with_family_id(
                reverse("portal_admin_family_applications", kwargs={"family_slug": family.slug}),
                family,
            )
        elif action == "send_parent_emails":
            from .models import PortalParentEmail
            from .parent_email_log import collect_email_attachments

            emails = request.POST.getlist("emails")
            attachments = collect_email_attachments(request.FILES.getlist("attachments"))
            reply_to = ""
            if request.user.is_authenticated:
                reply_to = (request.user.email or "").strip()
            sent, total = send_parent_emails(
                request.POST.get("subject"),
                request.POST.get("body"),
                emails,
                reply_to=reply_to or None,
                attachments=attachments,
                sender=request.user if request.user.is_authenticated else None,
                source=PortalParentEmail.SOURCE_BULK,
                cc=parse_compose_cc(request.POST),
                staff_sender=request.user if request.user.is_authenticated else None,
            )
            messages.success(request, f"Sent {sent} of {total} parent email(s).")
            next_url = _portal_next_url(request, reverse("portal_admin_page", kwargs={"page": "parent-emails"}))
        elif action == "send_first_day_reminder":
            from .email_templates import send_first_day_reminders

            emails = request.POST.getlist("emails")
            sent, total = send_first_day_reminders(
                emails or None,
                sender=request.user if request.user.is_authenticated else None,
            )
            messages.success(request, f"Sent the first-day reminder to {sent} of {total} parent(s).")
            next_url = _portal_next_url(request, reverse("portal_admin_page", kwargs={"page": "parent-emails"}))
        elif action == "send_late_payment_notices":
            from .email_templates import send_late_payment_notices

            emails = request.POST.getlist("emails")
            sent, total = send_late_payment_notices(
                emails or None,
                sender=request.user if request.user.is_authenticated else None,
            )
            messages.success(request, f"Sent the late payment reminder to {sent} of {total} parent(s) with a balance.")
            next_url = _portal_next_url(request, reverse("portal_admin_page", kwargs={"page": "parent-emails"}))
        elif action == "save_discount":
            plan = save_discount_plan(
                request.POST.get("name", ""),
                request.POST.get("kind", "amount"),
                request.POST.get("value", ""),
                request.POST.get("description", ""),
                plan_id=request.POST.get("plan_id") or None,
            )
            messages.success(request, f"Discount plan “{plan.name}” saved.")
            next_url = reverse("portal_admin_page", kwargs={"page": "discounts"})
        elif action == "toggle_discount":
            plan = PortalDiscountPlan.objects.filter(pk=request.POST.get("plan_id")).first()
            if not plan:
                raise ValueError("Discount plan not found.")
            plan.is_active = not plan.is_active
            plan.save(update_fields=["is_active"])
            messages.success(request, f"Discount plan “{plan.name}” {'activated' if plan.is_active else 'archived'}.")
            next_url = reverse("portal_admin_page", kwargs={"page": "discounts"})
        elif action == "apply_discount":
            if not family:
                raise ValueError("Choose a family.")
            apply_discount_to_family(family, request.POST.get("plan_id"), request.POST.get("child_name", ""))
            messages.success(request, f"Discount applied to {family.name}.")
            next_url = _with_family_id(
                reverse("portal_admin_family_billing", kwargs={"family_slug": family.slug}),
                family,
            )
        else:
            messages.error(request, "Unknown action.")
    except ValueError as exc:
        messages.error(request, str(exc))
    except Exception as exc:
        messages.error(request, str(exc))

    return redirect(next_url)


@require_POST
@parent_login_required_post
def parent_drop_off_book(request):
    from django.utils.dateparse import parse_date

    from .drop_off_services import create_drop_off_request, family_has_drop_off, start_drop_off_payment
    from .parent_auth import get_parent_account, portal_preview_mode

    if portal_preview_mode():
        return redirect("portal_parent_page", page="drop-off")
    account = get_parent_account(request.user)
    if not account:
        return redirect("portal_parent_login")
    if not family_has_drop_off(account.family):
        messages.error(request, "This account is not on the drop-off program.")
        return redirect("portal_parent_page", page="dashboard")
    care_date = parse_date(request.POST.get("care_date") or "")
    if not care_date:
        messages.error(request, "Pick a drop-off date.")
        return redirect("portal_parent_page", page="drop-off")
    try:
        booking = create_drop_off_request(
            account.family,
            request.POST.get("child_id"),
            request.POST.get("slot_id"),
            care_date,
        )
        session = start_drop_off_payment(request, booking)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(f"{reverse('portal_parent_page', kwargs={'page': 'drop-off'})}?date={care_date.isoformat()}")
    if session:
        messages.success(
            request,
            f"We have your drop-off request for {booking.child.name}. Finish payment to confirm pickup.",
        )
        return redirect(session.url)
    messages.success(
        request,
        f"We have your drop-off request for {booking.child.name} on {booking.care_date.strftime('%A, %b %-d')}. "
        "Staff can see it. Pay the drop-off rate here when card checkout is available, or we will confirm it after payment.",
    )
    return redirect(f"{reverse('portal_parent_page', kwargs={'page': 'drop-off'})}?date={care_date.isoformat()}")


@require_POST
@admin_login_required_post
def admin_drop_off_save(request):
    from .drop_off_services import save_settings

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="drop-off")
    try:
        save_settings(request.POST)
        messages.success(request, "Drop-off settings saved.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="drop-off")


@require_POST
@admin_login_required_post
def admin_drop_off_slot_save(request):
    from .drop_off_services import delete_slot, save_slots

    if not _admin_needs_live(request):
        return redirect("portal_admin_page", page="drop-off")
    action = request.POST.get("action") or "save"
    try:
        if action == "delete":
            delete_slot(request.POST.get("slot_id"))
            messages.success(request, "Time slot turned off.")
        else:
            slots = save_slots(request.POST)
            if len(slots) == 1:
                messages.success(request, "Drop-off time slot saved.")
            else:
                messages.success(request, f"Saved {len(slots)} drop-off time slots.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("portal_admin_page", page="drop-off")


@require_POST
def staff_drop_off_mark_paid(request):
    from django.conf import settings as django_settings

    from .drop_off_services import mark_booking_paid
    from .models import PortalDropOffBooking
    from .parent_auth import portal_preview_mode
    from .staff_auth import is_admin_portal_authenticated, is_staff_portal_authenticated

    if not portal_preview_mode() and not is_staff_portal_authenticated(request) and not is_admin_portal_authenticated(request):
        login_url = getattr(django_settings, "PORTAL_STAFF_LOGIN_URL", "/portal/staff/login/")
        return redirect(f"{login_url}?next={request.get_full_path()}")
    if not _needs_live(request):
        next_page = "drop-off-pickup"
        return redirect("portal_admin_page" if is_admin_portal_authenticated(request) else "portal_staff_page", page=next_page)
    booking = PortalDropOffBooking.objects.filter(pk=request.POST.get("booking_id")).first()
    if not booking:
        messages.error(request, "Drop-off request not found.")
    else:
        mark_booking_paid(booking, method_label=request.POST.get("method_label") or "In person")
        messages.success(request, f"{booking.child.name} is confirmed — pick them up at {booking.slot_label}.")
    if is_admin_portal_authenticated(request) and request.POST.get("portal_area") == "admin":
        return redirect("portal_admin_page", page="drop-off-pickup")
    return redirect("portal_staff_page", page="drop-off-pickup")


@require_POST
def owed_weeks_late_fee(request):
    from django.conf import settings as django_settings
    from urllib.parse import urlencode

    from .owed_weeks import post_late_fees
    from .parent_auth import portal_preview_mode
    from .staff_auth import (
        billing_permissions_for_staff,
        get_staff_account,
        is_admin_portal_authenticated,
        is_staff_portal_authenticated,
        resolve_staff_unit,
    )

    area = request.POST.get("portal_area", "staff")
    if not portal_preview_mode():
        if area == "admin" and not is_admin_portal_authenticated(request):
            login_url = getattr(django_settings, "PORTAL_ADMIN_LOGIN_URL", "/portal/admin/login/")
            return redirect(f"{login_url}?next={request.get_full_path()}")
        if area != "admin" and not is_staff_portal_authenticated(request):
            login_url = getattr(django_settings, "PORTAL_STAFF_LOGIN_URL", "/portal/staff/login/")
            return redirect(f"{login_url}?next={request.get_full_path()}")

    if area == "admin":
        redirect_url = reverse("portal_admin_owed_weeks_report")
        permissions = billing_permissions_for_staff(None, portal_area="admin")
        unit = None
    else:
        redirect_url = reverse("portal_staff_owed_weeks_report")
        permissions = billing_permissions_for_staff(get_staff_account(request.user))
        unit = resolve_staff_unit(request)

    query = {
        key: request.POST.get(key, "")
        for key in ("q", "unit", "program")
        if request.POST.get(key)
    }
    if query:
        redirect_url = f"{redirect_url}?{urlencode(query)}"

    if not _needs_live(request):
        return redirect(redirect_url)
    if not permissions.get("can_add_charge"):
        messages.error(request, "Your role cannot post charges.")
        return redirect(redirect_url)

    selected = request.POST.getlist("child_ids")
    if not selected:
        messages.error(request, "Check the children who should get the late fee.")
        return redirect(redirect_url)

    if unit:
        from .models import PortalChild
        from .unit_visibility import child_belongs_to_unit

        allowed = []
        for raw in selected:
            child = PortalChild.objects.select_related("family", "family__unit", "unit").filter(pk=raw).first()
            if child and child_belongs_to_unit(child, unit):
                allowed.append(raw)
        selected = allowed
        if not selected:
            messages.error(request, "None of those children are at this program site.")
            return redirect(redirect_url)

    try:
        posted = post_late_fees(selected, notify=True)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(redirect_url)
    messages.success(request, f"Posted a late fee on {len(posted)} selected child(ren).")
    return redirect(redirect_url)


def _family_notes_auth(request, family_slug):
    from django.conf import settings

    from .member_admin import resolve_family
    from .parent_auth import portal_preview_mode
    from .staff_auth import (
        get_staff_account,
        is_admin_portal_authenticated,
        is_staff_portal_authenticated,
        resolve_staff_unit,
    )

    staff_ok = is_staff_portal_authenticated(request)
    admin_ok = is_admin_portal_authenticated(request)
    if not portal_preview_mode() and not staff_ok and not admin_ok:
        login_url = getattr(settings, "PORTAL_STAFF_LOGIN_URL", "/portal/staff/login/")
        return None, redirect(f"{login_url}?next={request.get_full_path()}")

    if admin_ok and not staff_ok:
        fallback = reverse("portal_admin_family_notes", kwargs={"family_slug": family_slug})
        unit = None
        families_page = "portal_admin_page"
    else:
        fallback = reverse("portal_staff_family_notes", kwargs={"family_slug": family_slug})
        unit = resolve_staff_unit(request)
        families_page = "portal_staff_page" if staff_ok and not admin_ok else "portal_admin_page"
        if not unit and get_staff_account(request.user) and not admin_ok:
            messages.error(request, "Portal unit not configured.")
            return None, redirect(fallback)

    if not _needs_live(request):
        return None, redirect(_portal_next_url(request, fallback))

    family = resolve_family(
        family_slug=family_slug,
        family_id=_family_id_param(request),
        unit=unit,
    )
    if not family:
        messages.error(request, "Family not found.")
        return None, redirect(families_page, page="families")
    return {
        "family": family,
        "unit": unit,
        "fallback": _with_family_id(fallback, family),
    }, None


@require_POST
def family_note_add(request, family_slug):
    from .family_notes import add_family_note, resolve_note_child
    from .models import PortalActivityEvent

    auth, denied = _family_notes_auth(request, family_slug)
    if denied:
        return denied
    family = auth["family"]
    unit = auth["unit"]
    fallback = auth["fallback"]
    try:
        child = resolve_note_child(family, request.POST.get("child_id"), unit=unit)
        note = add_family_note(
            family,
            body=request.POST.get("body"),
            user=request.user,
            child=child,
            unit=unit,
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(_portal_next_url(request, fallback))
    _log_activity(
        request,
        PortalActivityEvent.ACTION_SAVE,
        action_label="Added a family note",
        object_type="family note",
        object_label=family.name,
        details=(note.body or "")[:200],
        unit=note.unit or unit,
    )
    messages.success(request, "Note saved.")
    return redirect(_portal_next_url(request, fallback))


@require_POST
def family_note_delete(request, family_slug, note_id):
    from .family_notes import delete_family_note
    from .models import PortalFamilyNote

    auth, denied = _family_notes_auth(request, family_slug)
    if denied:
        return denied
    family = auth["family"]
    unit = auth["unit"]
    fallback = auth["fallback"]
    note = (
        PortalFamilyNote.objects.select_related("family", "child", "child__family", "unit")
        .filter(pk=note_id, family=family)
        .first()
    )
    if not note:
        messages.error(request, "Note not found.")
        return redirect(_portal_next_url(request, fallback))
    try:
        delete_family_note(note, request, unit=unit)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(_portal_next_url(request, fallback))
    messages.success(request, "Note deleted.")
    return redirect(_portal_next_url(request, fallback))

