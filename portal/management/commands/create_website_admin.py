from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Create a Django website admin superuser for /admin/ (site pages, photos — not portal admin)."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True, help="Login username")
        parser.add_argument("--password", required=True, help="Login password")
        parser.add_argument("--email", default="", help="Email address")
        parser.add_argument(
            "--if-missing",
            action="store_true",
            help="Create only when this website admin does not exist. Never reset an existing password.",
        )

    def handle(self, *args, **options):
        username = options["username"].strip()
        password = options["password"]
        email = (options["email"] or f"{username}@yeanj.org").strip()

        if len(password) < 8:
            raise CommandError("Password must be at least 8 characters.")

        User = get_user_model()
        existing = User.objects.filter(username__iexact=username).first()
        if options["if_missing"] and existing:
            self.stdout.write(
                f"Website admin {existing.username} already exists; leaving password and access unchanged."
            )
            return
        if existing and not existing.is_active:
            raise CommandError(
                f"Refusing to reactivate disabled website admin {existing.username}."
            )
        user, created = User.objects.get_or_create(
            username=username,
            defaults={"email": email, "is_staff": True, "is_superuser": True},
        )
        user.email = email
        user.is_staff = True
        user.is_superuser = True
        user.set_password(password)
        user.save()

        verb = "Created" if created else "Updated"
        self.stdout.write(
            self.style.SUCCESS(
                f"{verb} website admin superuser: {username}\n"
                f"Sign in at /admin/ to edit public site pages and photos."
            )
        )
