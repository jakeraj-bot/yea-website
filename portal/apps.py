from django.apps import AppConfig


class PortalConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "portal"
    verbose_name = "YEA Portal"

    def ready(self):
        from django.contrib import admin
        from django.core.exceptions import ImproperlyConfigured

        from .forms import DjangoAdminAuthenticationForm

        admin.site.login_form = DjangoAdminAuthenticationForm
        from .deploy_safety import assert_preview_configuration_safe

        assert_preview_configuration_safe()
        try:
            from .billing_scheduler import start_in_process_scheduler

            start_in_process_scheduler()
        except ImproperlyConfigured:
            raise
        except Exception:
            # Never block startup (migrate, tests, collectstatic) on the scheduler.
            pass
