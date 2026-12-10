from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from portal.ai_assistant import (
    AI_LOGIN_USERNAME,
    ROLE_AI_ASSISTANT,
    default_home_unit,
    find_default_approver,
)
from portal.models import PortalOrgSetting, PortalStaffAccount, PortalStaffRole
from portal.usernames import display_username, portal_username


class Command(BaseCommand):
    help = "Create the dedicated YEA AI Administrative Assistant (view-only, Jakera-only approval)."

    def add_arguments(self, parser):
        parser.add_argument("--username", default=AI_LOGIN_USERNAME, help="Login name typed at portal admin login")
        parser.add_argument("--password", required=True, help="Password for the AI assistant")
        parser.add_argument("--approver", default="", help="Portal admin login for Jakera (default: yeaadmin if present)")
        parser.add_argument("--email", default="yea-ai@yeanj.org")

    def handle(self, *args, **options):
        password = options["password"]
        if len(password) < 12:
            raise CommandError("Use a password of at least 12 characters.")
        unit = default_home_unit()
        if not unit:
            raise CommandError("Create a real school unit before the AI assistant.")
        User = get_user_model()
        stored = portal_username("admin", options["username"])
        user = User.objects.filter(username__iexact=stored).first()
        created = False
        if not user:
            user = User.objects.create_user(
                username=stored,
                email=options["email"],
                password=password,
                first_name="YEA AI",
                last_name="Administrative Assistant",
            )
            created = True
        else:
            user.email = options["email"]
            user.set_password(password)
        user.is_staff = False
        user.is_superuser = False
        user.is_active = True
        user.save()

        PortalStaffRole.objects.update_or_create(name=ROLE_AI_ASSISTANT, defaults={"is_system": True})
        account, _ = PortalStaffAccount.objects.update_or_create(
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
        approver_name = (options["approver"] or "").strip()
        approver = None
        if approver_name:
            for candidate in (
                portal_username("admin", approver_name),
                portal_username("staff", approver_name),
                approver_name,
            ):
                approver = User.objects.filter(username__iexact=candidate).first()
                if approver:
                    break
            if not approver:
                raise CommandError(f"Approver login {approver_name} was not found.")
        else:
            approver = find_default_approver()
        setting = PortalOrgSetting.load()
        setting.ai_assistant_user = user
        if approver:
            setting.ai_approver = approver
        setting.save(update_fields=["ai_assistant_user", "ai_approver"])
        action = "Created" if created else "Updated"
        self.stdout.write(
            self.style.SUCCESS(
                f"{action} AI assistant login {display_username(user.username)}. "
                f"Approver: {display_username(approver.username) if approver else 'not set'}."
            )
        )
        self.stdout.write("This account is not a Django superuser and cannot approve its own requests.")
