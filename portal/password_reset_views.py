import logging
from urllib.parse import urlparse

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.views import (
    PasswordResetCompleteView,
    PasswordResetConfirmView,
    PasswordResetDoneView,
    PasswordResetView,
)

from core.spam_protection import (
    is_rate_limited,
    is_value_rate_limited,
    record_attempt,
    record_value_attempt,
)

from .forms import PortalPasswordResetForm

logger = logging.getLogger(__name__)

PASSWORD_RESET_SEND_ERROR = (
    "We could not send the reset email right now. Try again in a few minutes, "
    "or contact Youth Education Academy at info@yeanj.org / 609-357-8608."
)


class PortalPasswordResetView(PasswordResetView):
    form_class = PortalPasswordResetForm
    template_name = "portal/password_reset/request.html"
    email_template_name = "portal/password_reset/email_body.txt"
    subject_template_name = "portal/password_reset/email_subject.txt"
    portal_type = "parent"
    portal_label = "parent portal"
    login_url_name = "portal_parent_login"
    reset_confirm_url_name = "portal_parent_password_reset_confirm"
    reset_done_url_name = "portal_parent_password_reset_done"

    @property
    def extra_email_context(self):
        """Django reads this attribute (not get_extra_email_context) when sending mail."""
        parsed = urlparse(getattr(settings, "SITE_URL", "") or "")
        context = {
            "portal_label": self.portal_label,
            "reset_confirm_url_name": self.reset_confirm_url_name,
            "login_url_name": self.login_url_name,
        }
        if parsed.netloc:
            context["domain"] = parsed.netloc
            if parsed.scheme:
                context["protocol"] = parsed.scheme
        return context

    def form_valid(self, form):
        limit = getattr(settings, "PORTAL_PASSWORD_RESET_RATE_LIMIT", 5)
        window = getattr(settings, "PORTAL_PASSWORD_RESET_RATE_WINDOW_SECONDS", 3600)
        identifier = (self.request.POST.get("email") or "").strip()
        id_prefix = f"portal-password-reset-id:{self.portal_type}"
        if is_rate_limited(self.request, "portal-password-reset", limit, window) or is_value_rate_limited(
            id_prefix, identifier, limit, window
        ):
            messages.error(self.request, "Too many password reset attempts. Please try again later.")
            return self.form_invalid(form)
        record_attempt(self.request, "portal-password-reset", window)
        if identifier:
            record_value_attempt(id_prefix, identifier, window)
        try:
            return super().form_valid(form)
        except Exception:
            logger.exception("Password reset email failed for %s portal", self.portal_type)
            messages.error(self.request, PASSWORD_RESET_SEND_ERROR)
            return self.form_invalid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["portal_label"] = self.portal_label
        context["login_url_name"] = self.login_url_name
        context["portal_type"] = self.portal_type
        context["portal_area"] = "public"
        return context

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["portal_type"] = self.portal_type
        return kwargs

    def get_success_url(self):
        from django.urls import reverse

        return reverse(self.reset_done_url_name)


class PortalPasswordResetDoneView(PasswordResetDoneView):
    template_name = "portal/password_reset/done.html"
    portal_type = "parent"
    portal_label = "parent portal"
    login_url_name = "portal_parent_login"
    reset_request_url_name = "portal_parent_password_reset"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["portal_label"] = self.portal_label
        context["login_url_name"] = self.login_url_name
        context["reset_request_url_name"] = self.reset_request_url_name
        context["portal_type"] = self.portal_type
        context["portal_area"] = "public"
        return context


class PortalPasswordResetConfirmView(PasswordResetConfirmView):
    template_name = "portal/password_reset/confirm.html"
    portal_type = "parent"
    portal_label = "parent portal"
    login_url_name = "portal_parent_login"
    reset_complete_url_name = "portal_parent_password_reset_complete"

    def dispatch(self, request, *args, **kwargs):
        if request.method == "POST":
            limit = getattr(settings, "PORTAL_PASSWORD_RESET_CONFIRM_RATE_LIMIT", 10)
            window = getattr(settings, "PORTAL_PASSWORD_RESET_RATE_WINDOW_SECONDS", 3600)
            prefix = f"portal-password-reset-confirm:{self.portal_type}"
            if is_rate_limited(request, prefix, limit, window):
                messages.error(request, "Too many password reset attempts. Please try again later.")
                from django.shortcuts import redirect
                from django.urls import reverse

                return redirect(reverse(self.login_url_name))
            record_attempt(request, prefix, window)
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["portal_label"] = self.portal_label
        context["portal_area"] = "public"
        context["login_url_name"] = self.login_url_name
        return context

    def get_success_url(self):
        from django.urls import reverse

        return reverse(self.reset_complete_url_name)


class PortalPasswordResetCompleteView(PasswordResetCompleteView):
    template_name = "portal/password_reset/complete.html"
    portal_type = "parent"
    portal_label = "parent portal"
    login_url_name = "portal_parent_login"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["portal_label"] = self.portal_label
        context["login_url_name"] = self.login_url_name
        context["portal_area"] = "public"
        return context


class ParentPasswordResetView(PortalPasswordResetView):
    portal_type = "parent"
    portal_label = "parent portal"
    login_url_name = "portal_parent_login"
    reset_confirm_url_name = "portal_parent_password_reset_confirm"
    reset_done_url_name = "portal_parent_password_reset_done"


class ParentPasswordResetDoneView(PortalPasswordResetDoneView):
    portal_type = "parent"
    portal_label = "parent portal"
    login_url_name = "portal_parent_login"
    reset_request_url_name = "portal_parent_password_reset"


class ParentPasswordResetConfirmView(PortalPasswordResetConfirmView):
    portal_type = "parent"
    portal_label = "parent portal"
    reset_complete_url_name = "portal_parent_password_reset_complete"


class ParentPasswordResetCompleteView(PortalPasswordResetCompleteView):
    portal_type = "parent"
    portal_label = "parent portal"
    login_url_name = "portal_parent_login"


class StaffPasswordResetView(PortalPasswordResetView):
    portal_type = "staff"
    portal_label = "staff portal"
    login_url_name = "portal_staff_login"
    reset_confirm_url_name = "portal_staff_password_reset_confirm"
    reset_done_url_name = "portal_staff_password_reset_done"


class StaffPasswordResetDoneView(PortalPasswordResetDoneView):
    portal_type = "staff"
    portal_label = "staff portal"
    login_url_name = "portal_staff_login"
    reset_request_url_name = "portal_staff_password_reset"


class StaffPasswordResetConfirmView(PortalPasswordResetConfirmView):
    portal_type = "staff"
    portal_label = "staff portal"
    login_url_name = "portal_staff_login"
    reset_complete_url_name = "portal_staff_password_reset_complete"


class StaffPasswordResetCompleteView(PortalPasswordResetCompleteView):
    portal_type = "staff"
    portal_label = "staff portal"
    login_url_name = "portal_staff_login"


class AdminPasswordResetView(PortalPasswordResetView):
    portal_type = "admin"
    portal_label = "portal admin"
    login_url_name = "portal_admin_login"
    reset_confirm_url_name = "portal_admin_password_reset_confirm"
    reset_done_url_name = "portal_admin_password_reset_done"


class AdminPasswordResetDoneView(PortalPasswordResetDoneView):
    portal_type = "admin"
    portal_label = "portal admin"
    login_url_name = "portal_admin_login"
    reset_request_url_name = "portal_admin_password_reset"


class AdminPasswordResetConfirmView(PortalPasswordResetConfirmView):
    portal_type = "admin"
    portal_label = "portal admin"
    login_url_name = "portal_admin_login"
    reset_complete_url_name = "portal_admin_password_reset_complete"


class AdminPasswordResetCompleteView(PortalPasswordResetCompleteView):
    portal_type = "admin"
    portal_label = "portal admin"
    login_url_name = "portal_admin_login"
