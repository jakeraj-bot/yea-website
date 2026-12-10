from django.utils import translation

from .activity_log import log_from_middleware
from .parent_i18n import (
    get_parent_language,
    is_parent_portal_request,
    language_cookie_kwargs,
    set_parent_language,
)


class ParentLanguageMiddleware:
    """Activate EN/ES for parent portal pages from the yea_parent_lang cookie."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        parent_request = is_parent_portal_request(request)
        if parent_request:
            lang = get_parent_language(request)
            set_parent_language(request, lang)
            translation.activate(lang)
            request.LANGUAGE_CODE = lang
        else:
            request.parent_lang = "en"
        response = self.get_response(request)
        if parent_request:
            cookie = language_cookie_kwargs(getattr(request, "parent_lang", "en"))
            if request.COOKIES.get(cookie["key"]) != cookie["value"]:
                response.set_cookie(**cookie)
            translation.deactivate()
        return response


class AIAssistantGuardMiddleware:
    """Fence the AI assistant: view-only except proposing requests. No self-approval."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.contrib import messages
        from django.http import HttpResponseForbidden
        from django.shortcuts import redirect

        from .ai_assistant import (
            is_ai_account,
            is_ai_suspended,
            log_ai_event,
            path_is_allowed_ai_write,
            path_is_blocked_get,
        )
        from .staff_auth import get_staff_account_any

        user = getattr(request, "user", None)
        account = get_staff_account_any(user) if user and getattr(user, "is_authenticated", False) else None
        if not is_ai_account(account):
            return self.get_response(request)
        path = request.path or ""
        if is_ai_suspended(user):
            if path.startswith("/portal/admin/logout/") or path.startswith("/portal/staff/logout/"):
                return self.get_response(request)
            log_ai_event(request, event_type="access_blocked", details="Suspended AI assistant.")
            return HttpResponseForbidden("The AI assistant account is suspended.")
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and not path_is_allowed_ai_write(path):
            log_ai_event(
                request,
                event_type="write_blocked",
                details=f"Blocked {request.method} {path}. Propose a request for Jakera instead.",
            )
            if request.headers.get("HX-Request") or request.headers.get("X-Requested-With"):
                return HttpResponseForbidden("The AI assistant cannot change records directly.")
            messages.error(
                request,
                "The AI assistant cannot change records directly. Submit a request for Jakera Jacobs to approve.",
            )
            return redirect("portal_ai_assistant")
        if request.method in {"GET", "HEAD"} and path_is_blocked_get(path):
            log_ai_event(request, event_type="read_blocked", details=f"Blocked GET {path}.")
            return HttpResponseForbidden("This record is not available to the AI assistant.")
        return self.get_response(request)


class PortalActivityMiddleware:
    """Log successful portal writes that views did not log explicitly."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        try:
            log_from_middleware(request, response)
        except Exception:
            pass
        return response
