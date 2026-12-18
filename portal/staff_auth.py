from functools import wraps

from django.conf import settings
from django.http import HttpResponseForbidden
from django.shortcuts import redirect

from .attendance_service import DEFAULT_UNIT_SLUG, get_unit
from .demo_data import ADMIN_BILLING_PERMISSIONS, STAFF_BILLING_PERMISSIONS
from .models import PortalOrgSetting, PortalStaffAccount, PortalUnit
from .parent_auth import portal_preview_mode

PORTAL_AUTH_SESSION_KEY = "portal_auth_area"

ROLE_PORTAL_ADMIN = "Portal admin"
ROLE_PROGRAM_DIRECTOR = "Program director"
ROLE_UNIT_DIRECTOR = "Unit director"
ROLE_FRONT_DESK = "Front desk staff"
ROLE_FRONT_DESK_ALIAS = "Front desk"
ROLE_UNIT_STAFF = "Unit staff"

FRONT_DESK_ROLES = {ROLE_FRONT_DESK, ROLE_FRONT_DESK_ALIAS}
PAYMENT_REPORT_SLUGS = {"balances", "4cs", "owed-weeks", "inactive-children"}


def set_portal_auth(request, area):
    request.session[PORTAL_AUTH_SESSION_KEY] = area


def get_portal_auth(request):
    return request.session.get(PORTAL_AUTH_SESSION_KEY)


def clear_portal_auth(request):
    request.session.pop(PORTAL_AUTH_SESSION_KEY, None)


def is_admin_portal_authenticated(request):
    from .ai_assistant import is_ai_assistant_user

    return (
        request.user.is_authenticated
        and (is_portal_admin(request.user) or is_ai_assistant_user(request.user))
        and get_portal_auth(request) == "admin"
    )


def is_staff_portal_authenticated(request):
    return (
        request.user.is_authenticated
        and get_staff_account(request.user)
        and get_portal_auth(request) == "staff"
    )


def can_open_staff_portal(user):
    return bool(get_staff_account(user))


def can_open_admin_portal(user):
    from .ai_assistant import is_ai_assistant_user

    return is_portal_admin(user) or is_ai_assistant_user(user)


def activate_portal_area(request, area):
    """Flip the session to staff or admin without signing out."""
    if area == "staff" and can_open_staff_portal(request.user):
        set_portal_auth(request, "staff")
        return True
    if area == "admin" and can_open_admin_portal(request.user):
        set_portal_auth(request, "admin")
        return True
    return False


def portal_switch_flags(user):
    if portal_preview_mode():
        return {"can_open_staff_portal": True, "can_open_admin_portal": True}
    return {
        "can_open_staff_portal": can_open_staff_portal(user),
        "can_open_admin_portal": can_open_admin_portal(user),
    }


def get_staff_account(user):
    if not user.is_authenticated:
        return None
    if hasattr(user, "_yea_staff_account"):
        return user._yea_staff_account
    account = (
        PortalStaffAccount.objects.filter(user=user, is_active=True)
        .select_related("unit", "user")
        .first()
    )
    user._yea_staff_account = account
    return account


def get_staff_account_any(user):
    """Staff account including a suspended AI assistant (is_active=False)."""
    if not user or not getattr(user, "is_authenticated", False):
        return None
    if hasattr(user, "_yea_staff_account_any"):
        return user._yea_staff_account_any
    account = (
        PortalStaffAccount.objects.filter(user=user)
        .select_related("unit", "user")
        .first()
    )
    user._yea_staff_account_any = account
    return account


def is_program_director(account):
    return bool(account and account.role == ROLE_PROGRAM_DIRECTOR)


def is_front_desk(account):
    return bool(account and account.role in FRONT_DESK_ROLES)


def is_portal_admin(user):
    account = get_staff_account(user)
    if not account:
        return False
    if getattr(account, "is_ai_account", False):
        return False
    if is_program_director(account) or is_front_desk(account):
        return False
    return account.role == ROLE_PORTAL_ADMIN or account.all_units_access


def sync_django_backend_access(user):
    """Let portal org admins use Django /admin/. Never grant this to parents."""
    if user is None or not getattr(user, "pk", None):
        return user
    if hasattr(user, "_yea_staff_account"):
        delattr(user, "_yea_staff_account")
    if hasattr(user, "_yea_staff_account_any"):
        delattr(user, "_yea_staff_account_any")
    account = get_staff_account(user)
    if getattr(get_staff_account_any(user), "is_ai_account", False):
        fields = []
        if user.is_superuser:
            user.is_superuser = False
            fields.append("is_superuser")
        if user.is_staff:
            user.is_staff = False
            fields.append("is_staff")
        if fields:
            user.save(update_fields=fields)
        return user
    if not is_portal_admin(user):
        return user
    fields = []
    if not user.is_staff:
        user.is_staff = True
        fields.append("is_staff")
    if not user.is_superuser:
        user.is_superuser = True
        fields.append("is_superuser")
    if fields:
        user.save(update_fields=fields)
    return user


def org_program_director_can_see_billing():
    return bool(PortalOrgSetting.load().program_director_can_see_billing)


def staff_can_see_billing(account, portal_area="staff"):
    if portal_area == "admin":
        return True
    if not account:
        return True
    if is_program_director(account):
        return bool(account.can_see_billing or org_program_director_can_see_billing())
    return True


def staff_billing_forbidden(request, portal_area="staff"):
    if portal_preview_mode():
        return None
    if is_admin_portal_authenticated(request):
        return None
    account = get_staff_account(request.user)
    if staff_can_see_billing(account, portal_area=portal_area):
        return None
    return HttpResponseForbidden("Billing is not available for this account.")


def can_manage_outside_programs(account, portal_area="staff"):
    if portal_area == "admin":
        return True
    if portal_preview_mode():
        return True
    return is_program_director(account) or (account and account.role == ROLE_PORTAL_ADMIN)


def staff_assigned_units(account):
    """Units on the staff record (home unit + accessible_units).

    Does not expand for Program director or Portal admin roles. Account Balance
    on the staff portal uses this so School 18 staff never see School 26.
    """
    if not account:
        return PortalUnit.objects.none()
    unit_ids = set()
    extra = account.accessible_units.filter(is_active=True)
    unit_ids.update(extra.values_list("pk", flat=True))
    if account.unit_id:
        unit_ids.add(account.unit_id)
    return PortalUnit.objects.filter(pk__in=unit_ids, is_active=True).order_by("name")


def staff_account_balance_unit_scope(account, requested_slug=""):
    """Assigned units plus the unit slug to filter Account Balance.

    A requested slug is honored only when it is assigned. Otherwise the report
    stays on the one assigned unit, or all assigned units when there are several.
    """
    units = list(staff_assigned_units(account))
    slugs = [unit.slug for unit in units]
    requested = (requested_slug or "").strip()
    if requested and requested in slugs:
        return units, requested
    if len(slugs) == 1:
        return units, slugs[0]
    return units, ""


def _real_staff_units(qs):
    """Drop placeholder sites such as Main location — they have no members."""
    from .member_admin import PLACEHOLDER_UNIT_SLUGS, is_placeholder_unit

    qs = qs.exclude(slug__in=PLACEHOLDER_UNIT_SLUGS)
    keep_ids = [unit.pk for unit in qs if not is_placeholder_unit(unit)]
    return PortalUnit.objects.filter(pk__in=keep_ids, is_active=True).order_by("name")


def staff_accessible_units(user):
    account = get_staff_account(user)
    if not account:
        if portal_preview_mode():
            return _real_staff_units(PortalUnit.objects.filter(is_active=True))
        return PortalUnit.objects.none()
    if getattr(account, "is_ai_account", False) and account.is_active and not account.ai_suspended:
        return _real_staff_units(PortalUnit.objects.filter(is_active=True))
    if account.all_units_access or account.role == ROLE_PORTAL_ADMIN or is_program_director(account):
        return _real_staff_units(PortalUnit.objects.filter(is_active=True))
    extra = account.accessible_units.filter(is_active=True)
    if extra.exists():
        unit_ids = list(extra.values_list("pk", flat=True))
        if account.unit_id and account.unit_id not in unit_ids:
            unit_ids.append(account.unit_id)
        return _real_staff_units(PortalUnit.objects.filter(pk__in=unit_ids, is_active=True))
    return _real_staff_units(PortalUnit.objects.filter(pk=account.unit_id, is_active=True))


def _remember_staff_unit(request, unit):
    if not unit:
        return
    if request.session.get("staff_unit_slug") != unit.slug:
        request.session["staff_unit_slug"] = unit.slug
        request.session.modified = True


def _requested_staff_unit_slug(request, *, allow_posted_slug=True):
    """School the staff menu asked for, then the session, then nothing."""
    posted = ""
    if allow_posted_slug and request.method == "POST":
        posted = (request.POST.get("unit_slug") or "").strip()
    get_slug = (request.GET.get("unit_slug") or "").strip() if allow_posted_slug else ""
    return posted or get_slug or (request.session.get("staff_unit_slug") or "").strip()


def resolve_staff_unit(request, *, allow_posted_slug=True):
    accessible = staff_accessible_units(request.user)
    slug = _requested_staff_unit_slug(request, allow_posted_slug=allow_posted_slug)
    if slug:
        unit = accessible.filter(slug=slug).first()
        if unit:
            _remember_staff_unit(request, unit)
            return unit
    if portal_preview_mode():
        from .member_admin import is_placeholder_unit

        preview = get_unit()
        if preview and not is_placeholder_unit(preview) and accessible.filter(pk=preview.pk).exists():
            _remember_staff_unit(request, preview)
            return preview
        unit = accessible.filter(slug=DEFAULT_UNIT_SLUG).first() or accessible.first()
        _remember_staff_unit(request, unit)
        return unit
    account = get_staff_account(request.user)
    if account and account.unit_id:
        home = accessible.filter(pk=account.unit_id).first()
        if home:
            _remember_staff_unit(request, home)
            return home
    unit = accessible.filter(slug=DEFAULT_UNIT_SLUG).first() or accessible.first()
    _remember_staff_unit(request, unit)
    return unit


def _can_access_unit(user, unit):
    return staff_accessible_units(user).filter(pk=unit.pk).exists()


def billing_permissions_for_staff(account=None, portal_area="staff"):
    if account and getattr(account, "is_ai_account", False):
        return {
            "can_add_charge": False,
            "can_delete_charge": False,
            "can_add_credit": False,
            "can_edit_family_plans": False,
            "role_label": account.role,
        }
    if portal_area == "admin" or (
        account
        and (account.role == ROLE_PORTAL_ADMIN or account.all_units_access)
        and not is_program_director(account)
        and not is_front_desk(account)
    ):
        perms = dict(ADMIN_BILLING_PERMISSIONS)
        perms["can_edit_family_plans"] = True
        return perms
    if not account:
        return {**STAFF_BILLING_PERMISSIONS, "can_edit_family_plans": False}
    return {
        "can_add_charge": account.can_add_charge,
        "can_delete_charge": account.can_delete_charge,
        "can_add_credit": account.can_add_credit,
        "can_edit_family_plans": account.can_edit_family_plans,
        "role_label": account.role,
    }


def is_org_admin_account(account):
    """Jakera's Portal admin role (not Program director or front desk)."""
    if account and getattr(account, "is_ai_account", False):
        return False
    return bool(
        account
        and (account.role == ROLE_PORTAL_ADMIN or account.all_units_access)
        and not is_program_director(account)
        and not is_front_desk(account)
    )


def can_delete_attendance(account=None, portal_area="staff", user=None):
    """Portal admin always can. Other staff only when the flag is granted."""
    if account and getattr(account, "is_ai_account", False):
        return False
    if portal_area == "admin":
        return True
    if portal_preview_mode():
        return True
    if user is not None and getattr(user, "is_superuser", False) and is_portal_admin(user):
        return True
    if is_org_admin_account(account):
        return True
    return bool(account and account.can_delete_attendance)


def can_edit_enrollment_application(account, portal_area="staff"):
    """Fix names, school, contacts, and program fields on an application.

    Portal admin always can. Other staff need Edit applications on
    Staff permissions — including front desk and program director.
    Admin portal sessions are already portal-admin-authenticated.
    """
    if account and getattr(account, "is_ai_account", False):
        return False
    if portal_area == "admin":
        return True
    if portal_preview_mode():
        return True
    if is_org_admin_account(account):
        return True
    return bool(account and account.can_edit_applications)


def can_switch_member_unit(account, portal_area="staff"):
    """Move a child to another program site on the same family account.

    Same people who can edit enrollment: portal admin and program director.
    Front desk only if they can already edit enrollment.
    """
    return can_edit_enrollment_application(account, portal_area)


def application_permissions_for_staff(account=None, portal_area="staff"):
    if account and getattr(account, "is_ai_account", False):
        return {
            "can_approve_applications": False,
            "can_approve_waitlist": False,
            "can_edit_applications": False,
        }
    can_edit = can_edit_enrollment_application(account, portal_area)
    if portal_area == "admin" or (account and (account.role == "Portal admin" or account.all_units_access)):
        return {
            "can_approve_applications": True,
            "can_approve_waitlist": True,
            "can_edit_applications": can_edit,
        }
    if not account:
        return {
            "can_approve_applications": False,
            "can_approve_waitlist": False,
            "can_edit_applications": False,
        }
    return {
        "can_approve_applications": bool(account.can_approve_applications),
        "can_approve_waitlist": bool(account.can_approve_waitlist),
        "can_edit_applications": can_edit,
    }


def can_approve_enrollment_application(account, app, portal_area="staff"):
    perms = application_permissions_for_staff(account, portal_area)
    status = getattr(app, "status", "") or ""
    if status == "waitlist":
        return perms["can_approve_waitlist"]
    return perms["can_approve_applications"]


def resolve_internal_portal_area(request):
    """Staff vs admin area from the trusted session, never from POST."""
    if is_admin_portal_authenticated(request):
        return "admin"
    if is_staff_portal_authenticated(request):
        return "staff"
    if activate_portal_area(request, "admin"):
        return "admin"
    if activate_portal_area(request, "staff"):
        return "staff"
    return ""


def staff_actor_label(account, area="staff"):
    if account and getattr(account, "display_name", ""):
        return account.display_name, (account.role or ("Admin" if area == "admin" else "Staff"))
    if area == "admin":
        return "YEA Support", "Admin"
    return "Staff", "Staff"


def staff_can_access_application(user, app):
    """True when the application belongs to a school site the staff account can use."""
    if not app:
        return False
    from enrollment.locations import applications_queryset_for_unit

    for unit in staff_accessible_units(user):
        if applications_queryset_for_unit(unit).filter(pk=app.pk).exists():
            return True
    return False


def child_in_staff_balance_scope(account, child):
    """Account Balance writes follow assigned sites, not all-units expansion."""
    if not child:
        return False
    assigned_ids = set(staff_assigned_units(account).values_list("pk", flat=True))
    if not assigned_ids:
        return False
    child_unit_id = getattr(child, "unit_id", None) or getattr(getattr(child, "family", None), "unit_id", None)
    return child_unit_id in assigned_ids


def staff_can_access_agency_profile(request, profile, area):
    if not profile:
        return False
    if area == "admin":
        return True
    unit = resolve_staff_unit(request)
    if not unit:
        return False
    return profile.unit_id == unit.pk


def staff_login_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if portal_preview_mode():
            return view_func(request, *args, **kwargs)
        if is_staff_portal_authenticated(request):
            return view_func(request, *args, **kwargs)
        if activate_portal_area(request, "staff"):
            return view_func(request, *args, **kwargs)
        login_url = getattr(settings, "PORTAL_STAFF_LOGIN_URL", "/portal/staff/login/")
        return redirect(f"{login_url}?next={request.get_full_path()}")

    return wrapper


def staff_login_required_post(view_func):
    login_url = getattr(settings, "PORTAL_STAFF_LOGIN_URL", "/portal/staff/login/")

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if portal_preview_mode():
            return view_func(request, *args, **kwargs)
        if is_staff_portal_authenticated(request):
            return view_func(request, *args, **kwargs)
        if activate_portal_area(request, "staff"):
            return view_func(request, *args, **kwargs)
        return redirect(f"{login_url}?next={request.get_full_path()}")

    return wrapper


def staff_or_admin_login_required_post(view_func):
    """POST attendance actions used by both staff and admin review screens."""

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if portal_preview_mode():
            return view_func(request, *args, **kwargs)
        if is_staff_portal_authenticated(request) or is_admin_portal_authenticated(request):
            return view_func(request, *args, **kwargs)
        if activate_portal_area(request, "staff") or activate_portal_area(request, "admin"):
            return view_func(request, *args, **kwargs)
        area = get_portal_auth(request)
        login_url = getattr(settings, "PORTAL_ADMIN_LOGIN_URL", "/portal/admin/login/")
        if area != "admin":
            login_url = getattr(settings, "PORTAL_STAFF_LOGIN_URL", "/portal/staff/login/")
        return redirect(f"{login_url}?next={request.get_full_path()}")

    return wrapper


def admin_login_required(view_func):
    login_url = getattr(settings, "PORTAL_ADMIN_LOGIN_URL", "/portal/admin/login/")

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if portal_preview_mode():
            return view_func(request, *args, **kwargs)
        if is_admin_portal_authenticated(request):
            return view_func(request, *args, **kwargs)
        if activate_portal_area(request, "admin"):
            return view_func(request, *args, **kwargs)
        return redirect(f"{login_url}?next={request.get_full_path()}")

    return wrapper


def admin_login_required_post(view_func):
    login_url = getattr(settings, "PORTAL_ADMIN_LOGIN_URL", "/portal/admin/login/")

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if portal_preview_mode():
            return view_func(request, *args, **kwargs)
        if is_admin_portal_authenticated(request):
            return view_func(request, *args, **kwargs)
        if activate_portal_area(request, "admin"):
            return view_func(request, *args, **kwargs)
        return redirect(f"{login_url}?next={request.get_full_path()}")

    return wrapper
