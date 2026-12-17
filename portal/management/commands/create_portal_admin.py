from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from portal.models import PortalParentAccount, PortalStaffAccount, PortalUnit
from portal.usernames import display_username, portal_username


class Command(BaseCommand):
    help = "Create a portal admin login (role: Portal admin, all units)."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True, help="Login username")
        parser.add_argument("--password", required=True, help="Login password")
        parser.add_argument("--name", default="", help="Display name (defaults to username)")
        parser.add_argument("--email", default="", help="Email address")
        parser.add_argument(
            "--unit-name",
            default="Main location",
            help="Unit name if no unit exists yet (admin accounts require a home unit)",
        )
        parser.add_argument(
            "--if-missing",
            action="store_true",
            help=(
                "Create only when no matching administrator exists. Never reset a password, "
                "convert another account, or reactivate a disabled administrator."
            ),
        )
        parser.add_argument(
            "--confirm-initial-setup",
            action="store_true",
            help=(
                "Required on the production site before creating a placeholder school "
                "location. Routine deploys must not create units."
            ),
        )

    def handle(self, *args, **options):
        login_name = options["username"].strip()
        password = options["password"]
        display_name = (options["name"] or login_name).strip()
        email = (options["email"] or f"{login_name}@yeanj.org").strip()
        stored_username = portal_username("admin", login_name)

        if len(password) < 8:
            raise CommandError("Password must be at least 8 characters.")

        User = get_user_model()
        matching_users = self._matching_users(User, login_name, stored_username)
        existing_admin = self._existing_portal_admin(matching_users)
        if existing_admin:
            self._leave_existing_admin(existing_admin, if_missing=options["if_missing"])
            return

        if options["if_missing"] and PortalStaffAccount.objects.filter(role="Portal admin").exists():
            self.stdout.write(
                "A portal administrator already exists; not creating another account from deploy."
            )
            return

        self._refuse_username_conflicts(matching_users, stored_username)

        from portal.member_admin import is_placeholder_unit

        unit = next(
            (
                candidate
                for candidate in PortalUnit.objects.filter(is_active=True).order_by("id")
                if not is_placeholder_unit(candidate)
            ),
            None,
        )
        if not unit:
            unit = PortalUnit.objects.filter(is_active=True).order_by("id").first()
        if not unit:
            from portal.deploy_safety import live_production_site

            if live_production_site() and not options["confirm_initial_setup"]:
                raise CommandError(
                    "Refusing to create a placeholder school location on the production site. "
                    "Initial setup must pass --confirm-initial-setup; routine deploys must not "
                    "create units."
                )
            unit = PortalUnit.objects.create(
                slug="main-location",
                name=options["unit_name"],
                is_active=True,
            )
            self.stdout.write(f"Created placeholder unit: {unit.name}")

        user = User.objects.create_user(
            username=stored_username,
            email=email,
            password=password,
            first_name=display_name,
        )
        user.is_staff = True
        user.is_superuser = True
        user.save()

        PortalStaffAccount.objects.create(
            user=user,
            unit=unit,
            display_name=display_name,
            role="Portal admin",
            all_units_access=True,
            can_add_charge=True,
            can_delete_charge=True,
            can_add_credit=True,
            can_edit_family_plans=True,
            can_approve_applications=True,
            can_approve_waitlist=True,
            can_edit_applications=True,
            is_active=True,
        )

        from portal.staff_auth import sync_django_backend_access

        sync_django_backend_access(user)
        self.stdout.write(
            self.style.SUCCESS(
                f"Created portal admin: {display_username(user.username)}\n"
                f"Member portal: /portal/admin/login/\n"
                f"Django backend: /admin/ (type {display_username(user.username)}, same password)"
            )
        )

    def _matching_users(self, User, login_name, stored_username):
        found = []
        seen = set()
        for username in (stored_username, login_name, portal_username("staff", login_name)):
            user = User.objects.filter(username__iexact=username).first()
            if user and user.pk not in seen:
                seen.add(user.pk)
                found.append(user)
        return found

    def _existing_portal_admin(self, users):
        from portal.ai_assistant import is_ai_assistant_user

        for user in users:
            account = PortalStaffAccount.objects.filter(user=user).first()
            if not account or account.is_ai_account or is_ai_assistant_user(user):
                continue
            if account.role == "Portal admin" or account.all_units_access:
                return user
        return None

    def _leave_existing_admin(self, user, *, if_missing):
        account = PortalStaffAccount.objects.filter(user=user).first()
        disabled = (not user.is_active) or (account and not account.is_active)
        if if_missing:
            self.stdout.write(
                f"Portal admin {display_username(user.username)} already exists; "
                "leaving password and access unchanged."
            )
            return
        if disabled:
            raise CommandError(
                f"Refusing to reactivate disabled administrator {display_username(user.username)}."
            )
        from portal.staff_auth import sync_django_backend_access

        user.is_staff = True
        user.is_superuser = True
        user.save(update_fields=["is_staff", "is_superuser"])
        sync_django_backend_access(user)
        self.stdout.write(
            self.style.SUCCESS(
                f"Portal admin {display_username(user.username)} already exists; "
                "password and active flags were left unchanged."
            )
        )

    def _refuse_username_conflicts(self, users, stored_username):
        for user in users:
            if PortalParentAccount.objects.filter(user=user).exists():
                raise CommandError(
                    f"Username {display_username(user.username)} conflicts with a parent account; "
                    "leaving it unchanged."
                )
            account = PortalStaffAccount.objects.filter(user=user).first()
            if account:
                raise CommandError(
                    f"Username {display_username(user.username)} conflicts with an existing staff account; "
                    "leaving it unchanged."
                )
            if user.username.lower() == stored_username.lower():
                raise CommandError(
                    f"Username {display_username(user.username)} already exists; "
                    "refusing to convert it into a portal admin."
                )
            # A legacy unprefixed website superuser can keep its own login.
            # A new namespaced portal admin may still be created beside it.
