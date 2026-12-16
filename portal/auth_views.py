from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.text import slugify
from django.views.decorators.http import require_GET, require_http_methods

from core.spam_protection import (
    clear_failed_logins,
    is_honeypot_triggered,
    is_rate_limited,
    login_is_locked,
    record_attempt,
    record_failed_login,
)
from enrollment.portal_integration import (
    family_display_label,
    find_existing_family_for_parent,
    link_applications_by_email,
)

from .forms import ParentSignupForm, PortalAuthenticationForm
from .models import PortalFamily, PortalParentAccount, PortalUnit
from .parent_auth import get_parent_account, portal_preview_mode
from .usernames import portal_username

LOGIN_LOCK_MESSAGE = "Too many sign-in attempts. Please wait a few minutes and try again."
LOGIN_INVALID_MESSAGE = "Invalid username or password."


def _posted_username(request, portal_type):
    from .usernames import resolve_auth_username

    raw = (request.POST.get("username") or "").strip()
    if not raw:
        return ""
    return resolve_auth_username(portal_type, raw)


def _login_is_locked(request, portal_type):
    return login_is_locked(request, portal_type, _posted_username(request, portal_type))


def _record_failed_login(request, portal_type):
    record_failed_login(request, portal_type, _posted_username(request, portal_type))


def _clear_failed_login(request, portal_type):
    clear_failed_logins(request, portal_type, _posted_username(request, portal_type))


@require_http_methods(["GET", "POST"])
def parent_login(request):
    if portal_preview_mode():
        messages.info(request, "Design preview mode — parent login is not required.")
        return redirect("portal_parent_page", page="dashboard")

    if request.user.is_authenticated and get_parent_account(request.user):
        from .staff_auth import get_portal_auth

        if get_portal_auth(request) == "parent":
            return redirect(_login_redirect(request))

    form = PortalAuthenticationForm(request, data=request.POST or None, portal_type="parent")
    if request.method == "POST":
        if _login_is_locked(request, "parent"):
            messages.error(request, LOGIN_LOCK_MESSAGE)
        elif form.is_valid():
            user = form.get_user()
            account = get_parent_account(user)
            if not account:
                _record_failed_login(request, "parent")
                messages.error(request, LOGIN_INVALID_MESSAGE)
            else:
                login(request, user)
                _clear_failed_login(request, "parent")
                from .staff_auth import set_portal_auth

                set_portal_auth(request, "parent")
                from .activity_log import log_activity

                log_activity(
                    request,
                    action="login",
                    action_label="Signed in",
                    object_type="portal",
                    object_label="Parent portal",
                )
                messages.success(request, f"Welcome back, {family_display_label(account.family)} family.")
                return redirect(_login_redirect(request))
        else:
            _record_failed_login(request, "parent")

    return render(
        request,
        "portal/login.html",
        {
            "form": form,
            "page_title": "Parent login",
            "portal_area": "public",
            "parent_pwa": True,
        },
    )


@require_http_methods(["GET", "POST"])
def parent_signup(request):
    if portal_preview_mode():
        messages.info(request, "Design preview mode — sign up is not required.")
        return redirect("portal_parent_page", page="dashboard")

    if request.user.is_authenticated and get_parent_account(request.user):
        from .staff_auth import get_portal_auth

        if get_portal_auth(request) == "parent":
            return redirect("portal_parent_page", page="dashboard")

    form = ParentSignupForm(request.POST or None)
    if request.method == "POST":
        signup_limit = getattr(settings, "PORTAL_SIGNUP_RATE_LIMIT", 3)
        signup_window = getattr(settings, "PORTAL_SIGNUP_RATE_WINDOW_SECONDS", 3600)
        if is_rate_limited(request, "portal-signup", signup_limit, signup_window):
            messages.error(request, "Too many account attempts from this network. Please try again later.")
        elif form.is_valid() and is_honeypot_triggered(form.cleaned_data):
            return redirect("portal_parent_login")
        elif form.is_valid():
            record_attempt(request, "portal-signup", signup_window)
            unit = PortalUnit.objects.filter(is_active=True).order_by("name").first()
            if not unit:
                messages.error(
                    request,
                    "Parent signup is not open yet — your organization has not added any locations. "
                    "Contact YEA staff or try again later.",
                )
                return render(
                    request,
                    "portal/signup.html",
                    {"form": form, "page_title": "Create parent account", "portal_area": "public"},
                )

            family_name = form.cleaned_data["family_name"].strip()
            email = form.cleaned_data["email"].strip()
            from enrollment.models import EnrollmentApplication

            matching_app = (
                EnrollmentApplication.objects.filter(primary_email__iexact=email)
                .select_related("portal_family", "portal_family__unit")
                .order_by("-submitted_at")
                .first()
            )
            existing_family = find_existing_family_for_parent(email=email)
            if existing_family is None and matching_app is not None:
                existing_family = matching_app.portal_family
            if existing_family and PortalParentAccount.objects.filter(family=existing_family).exists():
                messages.error(
                    request,
                    "This application already has a parent login. Try logging in or use Forgot password.",
                )
                return render(
                    request,
                    "portal/signup.html",
                    {"form": form, "page_title": "Create parent account", "portal_area": "public"},
                )

            with transaction.atomic():
                if existing_family:
                    family = existing_family
                    if not family.primary_contact:
                        family.primary_contact = form.cleaned_data["your_name"].strip()
                        family.save(update_fields=["primary_contact"])
                else:
                    base_slug = slugify(family_name) or "family"
                    slug = base_slug
                    suffix = 2
                    while PortalFamily.objects.filter(unit=unit, slug=slug).exists():
                        slug = f"{base_slug}-{suffix}"
                        suffix += 1
                    family = PortalFamily.objects.create(
                        unit=unit,
                        slug=slug,
                        name=family_name,
                        primary_contact=form.cleaned_data["your_name"].strip(),
                        balance=0,
                        billing_type="Private pay",
                        status="Pending enrollment",
                    )
                user = get_user_model().objects.create_user(
                    username=portal_username("parent", form.cleaned_data["username"].strip()),
                    email=email,
                    password=form.cleaned_data["password1"],
                    first_name=form.cleaned_data["your_name"].strip(),
                )
                PortalParentAccount.objects.create(user=user, family=family)
                link_applications_by_email(family, email)
                login(request, user)
                from .staff_auth import set_portal_auth

                set_portal_auth(request, "parent")

            messages.success(
                request,
                f"Account created for the {family_name} family. You can update your profile and billing anytime.",
            )
            return redirect("portal_parent_page", page="dashboard")

    return render(
        request,
        "portal/signup.html",
        {
            "form": form,
            "page_title": "Create parent account",
            "portal_area": "public",
        },
    )


@require_http_methods(["GET", "POST"])
def staff_login(request):
    from .staff_auth import (
        activate_portal_area,
        get_portal_auth,
        get_staff_account,
        is_staff_portal_authenticated,
        set_portal_auth,
    )

    if portal_preview_mode():
        messages.info(request, "Design preview mode — staff login is not required.")
        return redirect("portal_staff_page", page="dashboard")

    if is_staff_portal_authenticated(request):
        return redirect(_staff_login_redirect(request))

    if request.method == "GET" and activate_portal_area(request, "staff"):
        return redirect(_staff_login_redirect(request))

    form = PortalAuthenticationForm(request, data=request.POST or None, portal_type="staff")
    if request.method == "POST":
        if _login_is_locked(request, "staff"):
            messages.error(request, LOGIN_LOCK_MESSAGE)
        elif form.is_valid():
            user = form.get_user()
            account = get_staff_account(user)
            if not account:
                _record_failed_login(request, "staff")
                messages.error(request, LOGIN_INVALID_MESSAGE)
            else:
                login(request, user)
                _clear_failed_login(request, "staff")
                set_portal_auth(request, "staff")
                from .activity_log import log_activity

                log_activity(
                    request,
                    action="login",
                    action_label="Signed in",
                    object_type="portal",
                    object_label="Staff portal",
                    unit=account.unit,
                )
                messages.success(request, f"Welcome back, {account.display_name}.")
                return redirect(_staff_login_redirect(request))
        else:
            _record_failed_login(request, "staff")

    other_portal = get_portal_auth(request)
    return render(
        request,
        "portal/staff_login.html",
        {
            "form": form,
            "page_title": "Staff login",
            "portal_area": "public",
            "other_portal_signed_in": other_portal if other_portal and other_portal != "staff" else "",
        },
    )


@require_http_methods(["GET", "POST"])
def admin_login(request):
    from .staff_auth import (
        activate_portal_area,
        get_portal_auth,
        get_staff_account,
        is_admin_portal_authenticated,
        is_portal_admin,
        set_portal_auth,
    )

    if portal_preview_mode():
        messages.info(request, "Design preview mode — admin login is not required.")
        return redirect("portal_admin_page", page="dashboard")

    if is_admin_portal_authenticated(request):
        return redirect(_admin_login_redirect(request))

    if request.method == "GET" and activate_portal_area(request, "admin"):
        return redirect(_admin_login_redirect(request))

    form = PortalAuthenticationForm(request, data=request.POST or None, portal_type="admin")
    if request.method == "POST":
        if _login_is_locked(request, "admin"):
            messages.error(request, LOGIN_LOCK_MESSAGE)
        elif form.is_valid():
            user = form.get_user()
            account = get_staff_account(user)
            from .ai_assistant import is_ai_account, is_ai_assistant_user, is_ai_suspended, log_ai_event
            from .staff_auth import get_staff_account_any

            if is_ai_account(get_staff_account_any(user)) and is_ai_suspended(user):
                _record_failed_login(request, "admin")
                log_ai_event(request, user=user, event_type="login_blocked", details="AI assistant is suspended.")
                messages.error(request, LOGIN_INVALID_MESSAGE)
            elif not account or not (is_portal_admin(user) or is_ai_assistant_user(user)):
                _record_failed_login(request, "admin")
                messages.error(request, LOGIN_INVALID_MESSAGE)
            else:
                login(request, user)
                _clear_failed_login(request, "admin")
                set_portal_auth(request, "admin")
                from .activity_log import log_activity

                log_activity(
                    request,
                    action="login",
                    action_label="Signed in",
                    object_type="portal",
                    object_label="Admin portal",
                    unit=account.unit,
                )
                messages.success(request, f"Welcome back, {account.display_name}.")
                return redirect(_admin_login_redirect(request))
        else:
            _record_failed_login(request, "admin")

    other_portal = get_portal_auth(request)
    return render(
        request,
        "portal/admin_login.html",
        {
            "form": form,
            "page_title": "Portal admin login",
            "portal_area": "public",
            "other_portal_signed_in": other_portal if other_portal and other_portal != "admin" else "",
        },
    )


@require_GET
def admin_logout(request):
    from .staff_auth import clear_portal_auth

    clear_portal_auth(request)
    logout(request)
    messages.success(request, "You have been signed out of portal admin.")
    return redirect("portal_home")


def _admin_login_redirect(request):
    next_url = request.GET.get("next") or request.POST.get("next")
    if next_url and next_url.startswith("/portal/admin"):
        return next_url
    return reverse("portal_admin_page", kwargs={"page": "dashboard"})


@require_GET
def staff_logout(request):
    from .staff_auth import clear_portal_auth

    clear_portal_auth(request)
    logout(request)
    messages.success(request, "You have been signed out of the staff portal.")
    return redirect("portal_home")


def _staff_login_redirect(request):
    next_url = request.GET.get("next") or request.POST.get("next")
    if next_url and next_url.startswith("/portal/staff"):
        return next_url
    return reverse("portal_staff_page", kwargs={"page": "dashboard"})


@require_GET
def parent_logout(request):
    from .practice_parent import is_practice_parent_session, restore_admin_from_practice
    from .staff_auth import clear_portal_auth

    if is_practice_parent_session(request) and restore_admin_from_practice(request):
        messages.success(request, "Practice parent closed. You are back in portal admin.")
        return redirect("portal_admin_page", page="dashboard")

    clear_portal_auth(request)
    logout(request)
    messages.success(request, "You have been signed out of the parent portal.")
    return redirect("portal_home")


def _strip_site_prefix(next_url):
    """Accept yeanj.org and www.yeanj.org even when SITE_URL is only one host."""
    site = str(getattr(settings, "SITE_URL", None) or "").rstrip("/")
    prefixes = []
    if site:
        prefixes.append(site)
        if "://www." in site:
            prefixes.append(site.replace("://www.", "://", 1))
        elif "://" in site:
            scheme, rest = site.split("://", 1)
            prefixes.append(f"{scheme}://www.{rest}")
    for prefix in prefixes:
        if next_url.startswith(prefix):
            return next_url[len(prefix) :] or "/"
    return next_url


def _rewrite_post_only_parent_next(path):
    """POST-only actions 405 after login. Send the parent to the GET page instead."""
    normalized = (path or "").split("?", 1)[0].rstrip("/") + "/"
    if normalized == "/portal/parent/payment/checkout/":
        return "/portal/parent/payment/"
    if normalized in {"/portal/parent/card/setup/", "/portal/parent/profile-photo/"}:
        return "/portal/parent/account/"
    return None


def _safe_parent_next(next_url):
    """Keep email Pay now links on the payment page after login.

    Accepts a portal path or an absolute SITE_URL link so https://yeanj.org
    payment URLs are not dropped on the dashboard.
    """
    next_url = (next_url or "").strip()
    if not next_url:
        return None
    next_url = _strip_site_prefix(next_url)
    if not (next_url.startswith("/portal/") or next_url.startswith("/apply/")):
        return None
    rewritten = _rewrite_post_only_parent_next(next_url)
    return rewritten or next_url


def _login_redirect(request):
    next_url = _safe_parent_next(request.GET.get("next") or request.POST.get("next"))
    if next_url:
        return next_url
    return reverse("portal_parent_page", kwargs={"page": "dashboard"})
