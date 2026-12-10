from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from portal.models import PortalStaffAccount
from portal.parent_auth import get_parent_account
from portal.staff_auth import is_portal_admin, sync_django_backend_access
from portal.usernames import display_username, portal_username, resolve_auth_username


class Command(BaseCommand):
    help = (
        "Mark a portal org admin as Django /admin/ staff+superuser. "
        "Looks up yeaadmin even when the stored username is admin:yeaadmin. "
        "Does not print password hashes. Omit --password to leave the password alone. "
        "Never reactivates a disabled administrator."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--username",
            default="yeaadmin",
            help="Name typed at /admin/ (default: yeaadmin)",
        )
        parser.add_argument(
            "--password",
            default="",
            help="Optional new password (8+ characters). Leave off to keep the current one.",
        )
        parser.add_argument("--name", default="", help="Optional display first name")
        parser.add_argument(
            "--require-portal-admin",
            action="store_true",
            help="Refuse to elevate anyone who is not already a portal organization admin.",
        )
        parser.add_argument(
            "--skip-if-missing",
            action="store_true",
            help="Warn and exit successfully when the login does not exist (deploy scripts).",
        )

    def handle(self, *args, **options):
        login_name = (options["username"] or "").strip()
        if not login_name:
            raise CommandError("Username is required.")

        User = get_user_model()
        user = self._lookup_user(User, login_name)
        if not user:
            message = (
                f"No user found for {login_name}. Create one with:\n"
                f"  python manage.py create_portal_admin --username {login_name} "
                f"--password 'YourNewPass123!'"
            )
            if options["skip_if_missing"]:
                self.stdout.write(self.style.WARNING(message))
                return
            raise CommandError(message)

        account = PortalStaffAccount.objects.filter(user=user).first()
        disabled = (not user.is_active) or (account and not account.is_active)
        if disabled:
            message = (
                f"Administrator {display_username(user.username)} is disabled; "
                "leaving it inactive."
            )
            if options["skip_if_missing"]:
                self.stdout.write(self.style.WARNING(message))
                return
            raise CommandError("Refusing to reactivate a disabled administrator.")

        if get_parent_account(user) and not is_portal_admin(user):
            raise CommandError("Refusing to grant Django /admin/ access to a parent-only account.")
        if options["require_portal_admin"] and not is_portal_admin(user):
            raise CommandError("Refusing to elevate a login that is not a portal organization admin.")

        password = (options["password"] or "").strip()
        if password:
            if len(password) < 8:
                raise CommandError("Password must be at least 8 characters.")
            user.set_password(password)

        name = (options["name"] or "").strip()
        if name:
            user.first_name = name

        user.is_staff = True
        user.is_superuser = True
        update_fields = ["is_staff", "is_superuser"]
        if password:
            update_fields.append("password")
        if name:
            update_fields.append("first_name")
        user.save(update_fields=update_fields)
        sync_django_backend_access(user)
        user.refresh_from_db()

        typed = display_username(user.username)
        self.stdout.write(
            self.style.SUCCESS(
                f"Django backend ready.\n"
                f"  Type at /admin/: {typed}\n"
                f"  is_staff: {user.is_staff}\n"
                f"  is_superuser: {user.is_superuser}\n"
                f"  password: {'updated' if password else 'unchanged'}\n"
                f"Sign in at /admin/ — this is not /portal/admin/login/."
            )
        )

    def _lookup_user(self, User, login_name):
        stored = resolve_auth_username("admin", login_name)
        user = User.objects.filter(username__iexact=stored).first()
        if user:
            return user
        user = User.objects.filter(username__iexact=login_name).first()
        if user:
            return user
        user = User.objects.filter(username__iexact=portal_username("admin", login_name)).first()
        if user:
            return user
        return User.objects.filter(username__iexact=portal_username("staff", login_name)).first()
