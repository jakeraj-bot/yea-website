from getpass import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from portal.ai_assistant import (
    AI_LOGIN_USERNAME,
    ROLE_AI_ASSISTANT,
    default_home_unit,
    is_ai_account,
    resolve_explicit_approver,
)
from portal.models import PortalOrgSetting, PortalParentAccount, PortalStaffAccount, PortalStaffRole
from portal.usernames import display_username, portal_username


class Command(BaseCommand):
    help = "Create the dedicated YEA AI Administrative Assistant (view-only, Jakera-only approval)."

    def add_arguments(self, parser):
        parser.add_argument("--username", default=AI_LOGIN_USERNAME, help="Login name typed at portal admin login")
        parser.add_argument("--approver", required=True, help="Explicit Portal admin login for Jakera Jacobs")
        parser.add_argument("--email", default="yea-ai@yeanj.org")

    def handle(self, *args, **options):
        try:
            approver = resolve_explicit_approver(options["approver"])
        except ValueError as exc:
            raise CommandError(str(exc)) from exc

        unit = default_home_unit()
        if not unit:
            raise CommandError("Create a real school unit before the AI assistant.")

        User = get_user_model()
        stored = portal_username("admin", options["username"])
        existing_ai = PortalStaffAccount.objects.filter(is_ai_account=True).select_related("user").first()
        if existing_ai and existing_ai.user.username.casefold() != stored.casefold():
            raise CommandError(
                f"An AI assistant account already exists ({display_username(existing_ai.user.username)}). "
                "Refusing to convert a different login."
            )
        user = User.objects.filter(username__iexact=stored).first()
        if user:
            account = PortalStaffAccount.objects.filter(user=user).first()
            if account and not account.is_ai_account:
                raise CommandError("That login already belongs to a staff or admin account.")
            if PortalParentAccount.objects.filter(user=user).exists():
                raise CommandError("That login already belongs to a parent account.")
            if not account:
                raise CommandError("That login already exists. Refusing to convert it into the AI assistant.")
        else:
            user = User(username=stored, email=options["email"], first_name="YEA AI", last_name="Administrative Assistant")

        password = getpass("AI assistant password: ")
        confirm = getpass("Confirm password: ")
        if password != confirm:
            raise CommandError("Passwords do not match.")
        try:
            validate_password(password, user=user)
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages)) from exc

        with transaction.atomic():
            created = user.pk is None
            if created:
                user.email = options["email"]
                user.set_password(password)
                user.is_staff = False
                user.is_superuser = False
                user.is_active = True
                user.save()
            else:
                user.email = options["email"]
                user.set_password(password)
                user.is_staff = False
                user.is_superuser = False
                user.is_active = True
                user.save()

            PortalStaffRole.objects.update_or_create(name=ROLE_AI_ASSISTANT, defaults={"is_system": True})
            PortalStaffAccount.objects.update_or_create(
                user=user,
                defaults={
                    "unit": unit,
                    "display_name": "YEA AI Administrative Assistant",
                    "role": ROLE_AI_ASSISTANT,
                    "all_units_access": False,
                    "can_add_charge": False,
                    "can_delete_charge": False,
                    "can_add_credit": False,
                    "can_edit_family_plans": False,
                    "can_approve_applications": False,
                    "can_approve_waitlist": False,
                    "can_edit_applications": False,
                    "can_delete_attendance": False,
                    "can_see_billing": True,
                    "charge_type_permissions": {},
                    "is_active": True,
                    "is_ai_account": True,
                    "ai_suspended": False,
                },
            )
            setting = PortalOrgSetting.load()
            setting.ai_assistant_user = user
            setting.ai_approver = approver
            setting.save(
                update_fields=["ai_assistant_user", "ai_approver"],
                allow_ai_identity_update=True,
            )

        account = user.portal_staff_account
        if not is_ai_account(account) or user.is_superuser:
            raise CommandError("AI assistant account was not created in a restricted state.")
        action = "Created" if created else "Updated"
        self.stdout.write(
            self.style.SUCCESS(
                f"{action} AI assistant login {display_username(user.username)}. "
                f"Approver: {display_username(approver.username)}."
            )
        )
        self.stdout.write(
            "This account is not a Django superuser and cannot approve its own requests. "
            "The approver can only be changed with this command, not in the portal. "
            "A person with Django shell or database superuser access could still change "
            "ai_approver; that is an infrastructure privilege, not an application role."
        )
