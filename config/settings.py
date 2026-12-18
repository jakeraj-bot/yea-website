"""
Django settings for Youth Education Academy website.
"""

import os
from pathlib import Path

import dj_database_url
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")

SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY",
    "django-insecure-dev-only-change-in-production",
)

DEBUG = os.environ.get("DJANGO_DEBUG", "True") == "True"

PORTAL_PREVIEW_MODE = os.environ.get("PORTAL_PREVIEW_MODE", "False") == "True"
STAGING_SITE = os.environ.get("STAGING_SITE", "False") == "True"
# Kept for older deploys. The public header always shows Portal; /portal/ is the hub.
PORTALS_PUBLIC = os.environ.get("PORTALS_PUBLIC", "True") == "True"
# Demo families/logins from seed_portal — never enable on the live site.
ALLOW_PORTAL_DEMO_SEED = os.environ.get("ALLOW_PORTAL_DEMO_SEED", "False") == "True"
# Practice parent portal (sandbox family). Local seed turns this on automatically.
ALLOW_PORTAL_PRACTICE = os.environ.get("ALLOW_PORTAL_PRACTICE", "False") == "True"

PORTAL_LOGIN_RATE_LIMIT = int(os.environ.get("PORTAL_LOGIN_RATE_LIMIT", "8"))
PORTAL_LOGIN_RATE_WINDOW_SECONDS = int(os.environ.get("PORTAL_LOGIN_RATE_WINDOW_SECONDS", "900"))
# Account-level lock (same window). Defaults to PORTAL_LOGIN_RATE_LIMIT.
PORTAL_LOGIN_ACCOUNT_RATE_LIMIT = int(
    os.environ.get("PORTAL_LOGIN_ACCOUNT_RATE_LIMIT", str(PORTAL_LOGIN_RATE_LIMIT))
)
# Shared school-network IP budget. Higher than per-account so one NAT is not locked out.
PORTAL_LOGIN_IP_RATE_LIMIT = int(os.environ.get("PORTAL_LOGIN_IP_RATE_LIMIT", "40"))
PORTAL_PASSWORD_RESET_RATE_LIMIT = int(os.environ.get("PORTAL_PASSWORD_RESET_RATE_LIMIT", "5"))
PORTAL_PASSWORD_RESET_RATE_WINDOW_SECONDS = int(
    os.environ.get("PORTAL_PASSWORD_RESET_RATE_WINDOW_SECONDS", "3600")
)
PORTAL_PASSWORD_RESET_CONFIRM_RATE_LIMIT = int(
    os.environ.get("PORTAL_PASSWORD_RESET_CONFIRM_RATE_LIMIT", "10")
)
PORTAL_SIGNUP_RATE_LIMIT = int(os.environ.get("PORTAL_SIGNUP_RATE_LIMIT", "3"))
PORTAL_SIGNUP_RATE_WINDOW_SECONDS = int(os.environ.get("PORTAL_SIGNUP_RATE_WINDOW_SECONDS", "3600"))
ENROLLMENT_SUBMIT_RATE_LIMIT = int(os.environ.get("ENROLLMENT_SUBMIT_RATE_LIMIT", "5"))
ENROLLMENT_SUBMIT_RATE_WINDOW_SECONDS = int(
    os.environ.get("ENROLLMENT_SUBMIT_RATE_WINDOW_SECONDS", "3600")
)
ENROLLMENT_FORM_SESSION_KEY = "enrollment_form_started_at"

ALLOWED_HOSTS = [
    h.strip()
    for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")
    if h.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sitemaps",
    "core.apps.CoreConfig",
    "programs",
    "partnerships",
    "donations",
    "enrollment",
    "dropin",
    "portal",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "portal.middleware.ParentLanguageMiddleware",
    "portal.middleware.AIAssistantGuardMiddleware",
    "portal.middleware.PortalActivityMiddleware",
]

AUTHENTICATION_BACKENDS = [
    "portal.auth_backends.PortalUsernameBackend",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.site_settings",
                "core.context_processors.portal_deploy",
                "portal.parent_i18n.parent_language_context",
                "portal.ai_assistant.ai_template_flags",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
        conn_max_age=600,
        conn_health_checks=True,
    )
}
if DATABASES["default"].get("ENGINE") == "django.db.backends.sqlite3":
    DATABASES["default"].setdefault("OPTIONS", {})
    DATABASES["default"]["OPTIONS"].setdefault("timeout", 20)

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "America/New_York"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage",
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

CONTACT_EMAIL = os.environ.get("CONTACT_EMAIL", "jakeraj@yeanj.org")
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "jakeraj@yeanj.org")
PORTAL_ALERT_EMAIL = os.environ.get("PORTAL_ALERT_EMAIL", CONTACT_EMAIL)

# Contact form anti-spam (honeypot + timing always on; Turnstile optional)
CONTACT_FORM_MIN_SECONDS = int(os.environ.get("CONTACT_FORM_MIN_SECONDS", "3"))
CONTACT_FORM_MAX_SECONDS = int(os.environ.get("CONTACT_FORM_MAX_SECONDS", "7200"))
CONTACT_FORM_RATE_LIMIT = int(os.environ.get("CONTACT_FORM_RATE_LIMIT", "5"))
CONTACT_FORM_RATE_WINDOW_SECONDS = int(os.environ.get("CONTACT_FORM_RATE_WINDOW_SECONDS", "3600"))
TURNSTILE_SITE_KEY = os.environ.get("TURNSTILE_SITE_KEY", "")
TURNSTILE_SECRET_KEY = os.environ.get("TURNSTILE_SECRET_KEY", "")

CACHES = {
    "default": {
        "BACKEND": os.environ.get(
            "DJANGO_CACHE_BACKEND",
            "django.core.cache.backends.locmem.LocMemCache",
        ),
        "LOCATION": os.environ.get("DJANGO_CACHE_LOCATION", "yea-default"),
    }
}

if os.environ.get("EMAIL_HOST"):
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
else:
    EMAIL_BACKEND = os.environ.get(
        "EMAIL_BACKEND",
        "django.core.mail.backends.console.EmailBackend",
    )
EMAIL_HOST = os.environ.get("EMAIL_HOST", "")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "True") == "True"
EMAIL_USE_SSL = os.environ.get("EMAIL_USE_SSL", "False") == "True"
EMAIL_TIMEOUT = int(os.environ.get("EMAIL_TIMEOUT", "15"))
EMAIL_FILE_PATH = os.environ.get("EMAIL_FILE_PATH", str(BASE_DIR / "var" / "mail"))

# Staff alerts for new applications, contact form, etc.
ENROLLMENT_NOTIFICATION_EMAIL = os.environ.get("ENROLLMENT_NOTIFICATION_EMAIL", CONTACT_EMAIL)

# Optional YouTube video IDs (or full watch URLs) for the apply how-to.
# Leave blank to use the in-app English/Spanish slideshow only.
ENROLLMENT_HELP_VIDEO_EN = os.environ.get("ENROLLMENT_HELP_VIDEO_EN", "")
ENROLLMENT_HELP_VIDEO_ES = os.environ.get("ENROLLMENT_HELP_VIDEO_ES", "")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": "INFO",
    },
    "loggers": {
        "core.email_service": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "django.request": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
    },
}

SITE_URL = os.environ.get("SITE_URL", "http://127.0.0.1:8000")

# Donations (existing Stripe account)
STRIPE_PUBLIC_KEY = os.environ.get("STRIPE_PUBLIC_KEY", "")
STRIPE_SECRET_KEY = os.environ.get("STRIPE_SECRET_KEY", "")
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")

# Parent portal + drop-in (separate member-payments Stripe account)
MEMBER_STRIPE_PUBLIC_KEY = os.environ.get("MEMBER_STRIPE_PUBLIC_KEY", "")
MEMBER_STRIPE_SECRET_KEY = os.environ.get("MEMBER_STRIPE_SECRET_KEY", "")
MEMBER_STRIPE_WEBHOOK_SECRET = os.environ.get("MEMBER_STRIPE_WEBHOOK_SECRET", "")

LOGIN_URL = "/drop-in/login/"
LOGIN_REDIRECT_URL = "/drop-in/dashboard/"
PORTAL_PARENT_LOGIN_URL = "/portal/login/"
PORTAL_STAFF_LOGIN_URL = "/portal/staff/login/"

CSRF_TRUSTED_ORIGINS = [
    o.strip()
    for o in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",")
    if o.strip()
]
if STAGING_SITE and SITE_URL.startswith("http"):
    _staging_origin = SITE_URL.rstrip("/")
    if _staging_origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(_staging_origin)

if not DEBUG and not CSRF_TRUSTED_ORIGINS:
    CSRF_TRUSTED_ORIGINS = [
        "https://yeanj.org",
        "https://www.yeanj.org",
    ]

if not DEBUG:
    SECURE_SSL_REDIRECT = os.environ.get("SECURE_SSL_REDIRECT", "True") == "True"
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
DROPIN_SIGNUP_RATE_LIMIT = int(os.environ.get("DROPIN_SIGNUP_RATE_LIMIT", "3"))
DROPIN_SIGNUP_RATE_WINDOW_SECONDS = int(os.environ.get("DROPIN_SIGNUP_RATE_WINDOW_SECONDS", "3600"))
# In-process recurring billing on the existing web dyno. Default off until
# PORTAL_BILLING_SCHEDULER=1 after a read-only billing preview. Do not add a Cron Job.
PORTAL_BILLING_SCHEDULER = os.environ.get("PORTAL_BILLING_SCHEDULER", "")
PORTAL_BILLING_SCHEDULER_INTERVAL = os.environ.get("PORTAL_BILLING_SCHEDULER_INTERVAL", "")
PASSWORD_RESET_TIMEOUT = int(os.environ.get("PASSWORD_RESET_TIMEOUT", str(72 * 3600)))
