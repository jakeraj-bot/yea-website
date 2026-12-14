from django.apps import AppConfig


class PortalConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "portal"
    verbose_name = "YEA Portal"

    def ready(self):
        from django.contrib import admin

        from .forms import DjangoAdminAuthenticationForm

        admin.site.login_form = DjangoAdminAuthenticationForm
        try:
            from .billing_scheduler import start_in_process_scheduler

            start_in_process_scheduler()
        except Exception:
            # Never block startup (migrate, tests, collectstatic) on the scheduler.
            pass
