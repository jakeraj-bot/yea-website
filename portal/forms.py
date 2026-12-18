from django import forms
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.template import loader

from core.forms import ContactForm


class ParentContactForm(ContactForm):
    """Same fields as the public contact form, with parent-portal topics first."""

    TOPIC_CHOICES = [
        ("billing", "Billing and portal questions"),
        ("programming", "Programming questions"),
        ("after_school", "After-school program"),
        ("summer_camp", "Summer camp"),
        ("general", "General"),
    ]
    TOPIC_KEYS = [
        ("billing", "contact_topic_billing"),
        ("programming", "contact_topic_programming"),
        ("after_school", "program_after_school_full"),
        ("summer_camp", "program_summer"),
        ("general", "contact_topic_general"),
    ]

    topic = forms.ChoiceField(choices=TOPIC_CHOICES)

    def __init__(self, *args, lang="en", **kwargs):
        super().__init__(*args, **kwargs)
        from .parent_i18n import translate

        self.fields["topic"].choices = [(value, translate(lang, key)) for value, key in self.TOPIC_KEYS]
        for name, field in self.fields.items():
            if name == "company":
                continue
            css = field.widget.attrs.get("class", "")
            field.widget.attrs["class"] = f"{css} portal-input".strip()


class ParentEmergencyContactForm(forms.Form):
    first_name = forms.CharField(max_length=80, label="First name")
    last_name = forms.CharField(max_length=80, label="Last name")
    phone = forms.CharField(max_length=30, label="Phone")
    relationship = forms.CharField(max_length=80, required=False, label="Relationship to child")
    authorized_pickup = forms.BooleanField(required=False, label="Authorized to pick up")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name == "authorized_pickup":
                continue
            css = field.widget.attrs.get("class", "")
            field.widget.attrs["class"] = f"{css} portal-input".strip()


class PortalAuthenticationForm(AuthenticationForm):
    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "Invalid username or password.",
        "inactive": "Invalid username or password.",
    }

    def __init__(self, *args, portal_type="parent", **kwargs):
        self.portal_type = portal_type
        super().__init__(*args, **kwargs)

    def clean_username(self):
        username = self.cleaned_data.get("username")
        from .usernames import resolve_auth_username

        return resolve_auth_username(self.portal_type, username)


class DjangoAdminAuthenticationForm(AdminAuthenticationForm):
    """Django /admin/ login — map typed yeaadmin to stored admin:yeaadmin.

    AdminSite uses this form even if AUTHENTICATION_BACKENDS is only ModelBackend.
    confirm_login_allowed still requires is_staff, so portal org admins are
    flipped to staff+superuser here (parents are left alone).
    """

    def clean_username(self):
        username = (self.cleaned_data.get("username") or "").strip()
        from .usernames import resolve_auth_username

        resolved = resolve_auth_username("admin", username)
        User = get_user_model()
        if User.objects.filter(username__iexact=resolved).exists():
            return resolved
        if User.objects.filter(username__iexact=username).exists():
            return username
        return resolved

    def confirm_login_allowed(self, user):
        from .staff_auth import sync_django_backend_access

        sync_django_backend_access(user)
        super().confirm_login_allowed(user)


class ParentSignupForm(forms.Form):
    family_name = forms.CharField(
        max_length=120,
        label="Family / last name",
        widget=forms.TextInput(attrs={"placeholder": "e.g. Smith"}),
    )
    your_name = forms.CharField(
        max_length=120,
        label="Your full name",
        widget=forms.TextInput(attrs={"placeholder": "e.g. Jamie Smith"}),
    )
    email = forms.EmailField(widget=forms.EmailInput(attrs={"placeholder": "you@email.com"}))
    username = forms.CharField(
        max_length=150,
        widget=forms.TextInput(attrs={"placeholder": "Choose a username"}),
    )
    password1 = forms.CharField(
        label="Password",
        widget=forms.PasswordInput(attrs={"placeholder": "At least 8 characters"}),
    )
    password2 = forms.CharField(
        label="Confirm password",
        widget=forms.PasswordInput,
    )
    website = forms.CharField(required=False, widget=forms.TextInput(attrs={"autocomplete": "off", "tabindex": "-1"}))

    def clean_username(self):
        from .usernames import portal_username_taken

        username = self.cleaned_data["username"].strip()
        if portal_username_taken("parent", username):
            raise ValidationError(
                "That parent portal username is already registered — try logging in or use Forgot password below."
            )
        return username

    def clean_email(self):
        from enrollment.models import EnrollmentApplication

        from .parent_auth import get_parent_account

        email = self.cleaned_data["email"].strip().lower()
        for user in get_user_model().objects.filter(email__iexact=email):
            if get_parent_account(user):
                raise ValidationError("A parent account with this email already exists — try logging in.")
        if not EnrollmentApplication.objects.filter(primary_email__iexact=email).exists():
            raise ValidationError(
                "We don't have an enrollment application for this email. "
                "Apply on the website first, or ask YEA staff to create your login."
            )
        return email

    def clean(self):
        cleaned = super().clean()
        password1 = cleaned.get("password1")
        password2 = cleaned.get("password2")
        if password1 and password2 and password1 != password2:
            raise ValidationError("Passwords do not match.")
        if password1 and len(password1) < 8:
            raise ValidationError("Password must be at least 8 characters.")
        return cleaned


class PortalPasswordResetForm(PasswordResetForm):
    """Accept username or email. Parents often type the login name, not the inbox."""

    email = forms.CharField(
        label="Username or email",
        max_length=254,
        widget=forms.TextInput(
            attrs={
                "class": "portal-input",
                "autocomplete": "username",
                "autocapitalize": "none",
                "spellcheck": "false",
                "placeholder": "Username or email",
            }
        ),
    )

    def __init__(self, *args, portal_type="parent", **kwargs):
        self.portal_type = portal_type
        super().__init__(*args, **kwargs)

    def get_users(self, email):
        identifier = (email or "").strip()
        for user in self._lookup_users(identifier):
            delivery = self._delivery_email(user, identifier)
            if not delivery:
                continue
            if (user.email or "").strip() != delivery:
                user.email = delivery
            yield user

    def _lookup_users(self, identifier):
        User = get_user_model()
        seen = set()

        def add(user):
            if not user or user.pk in seen or not user.is_active:
                return
            if not self._user_matches_portal(user):
                return
            seen.add(user.pk)
            users.append(user)

        users = []
        if not identifier:
            return users
        for user in User.objects.filter(email__iexact=identifier, is_active=True):
            add(user)
        from .usernames import resolve_auth_username

        stored = resolve_auth_username(self.portal_type, identifier)
        add(User.objects.filter(username__iexact=stored, is_active=True).first())
        if self.portal_type == "parent" and "@" in identifier:
            from django.db.models import Q

            from enrollment.models import EnrollmentApplication
            from .models import PortalParentAccount

            family_ids = EnrollmentApplication.objects.filter(
                Q(primary_email__iexact=identifier) | Q(primary_email_address__iexact=identifier),
                portal_family_id__isnull=False,
            ).values_list("portal_family_id", flat=True)
            for account in PortalParentAccount.objects.filter(family_id__in=family_ids).select_related(
                "user"
            ):
                add(account.user)
        return users

    def _delivery_email(self, user, identifier):
        typed = (identifier or "").strip()
        stored = (user.email or "").strip()
        family_emails = self._family_emails(user)
        if "@" in typed:
            typed_key = typed.lower()
            if stored.lower() == typed_key:
                return stored
            for candidate in family_emails:
                if candidate.lower() == typed_key:
                    return typed
        return stored or (family_emails[0] if family_emails else "")

    def _family_emails(self, user):
        if self.portal_type != "parent":
            return []
        from .parent_auth import get_parent_account

        account = get_parent_account(user)
        family = getattr(account, "family", None) if account else None
        if not family:
            return []
        emails = []
        seen = set()

        def add(value):
            email = (value or "").strip()
            key = email.lower()
            if not email or key in seen:
                return
            seen.add(key)
            emails.append(email)

        add(getattr(user, "email", ""))
        from enrollment.models import EnrollmentApplication

        for app in EnrollmentApplication.objects.filter(portal_family=family).order_by("-submitted_at"):
            add(app.primary_email)
            add(getattr(app, "primary_email_address", ""))
        return emails

    def _user_matches_portal(self, user):
        from .parent_auth import get_parent_account
        from .staff_auth import get_staff_account, is_portal_admin

        if self.portal_type == "parent":
            return bool(get_parent_account(user))
        if self.portal_type == "staff":
            return bool(get_staff_account(user))
        if self.portal_type == "admin":
            return is_portal_admin(user)
        return False

    def send_mail(
        self,
        subject_template_name,
        email_template_name,
        context,
        from_email,
        to_email,
        html_email_template_name=None,
    ):
        from core.email_service import formatted_portal_from, parent_copy_bcc
        from .usernames import display_username

        user = context.get("user")
        context = {
            **context,
            "username": display_username(getattr(user, "username", "") or ""),
        }
        subject = "".join(loader.render_to_string(subject_template_name, context).splitlines())
        body = loader.render_to_string(email_template_name, context)
        email_message = EmailMultiAlternatives(
            subject,
            body,
            from_email or formatted_portal_from(),
            [to_email],
            bcc=parent_copy_bcc(to_emails=[to_email]) or None,
        )
        if html_email_template_name is not None:
            html_email = loader.render_to_string(html_email_template_name, context)
            email_message.attach_alternative(html_email, "text/html")
        email_message.send()
