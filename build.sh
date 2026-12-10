#!/usr/bin/env bash
set -o errexit

pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate --no-input

# Org defaults only (fee rules, roles). Does not create demo families or reset passwords.
if [ "${PORTAL_BOOTSTRAP_ON_DEPLOY}" = "True" ]; then
  python manage.py bootstrap_portal
fi

# Never wipe production members. Staging also needs an explicit confirmation token.
if [ "${PORTAL_CLEAR_MEMBERS_ON_DEPLOY}" = "True" ]; then
  if [ "${STAGING_SITE}" = "True" ] && [ "${PORTAL_CLEAR_MEMBERS_CONFIRM}" = "CLEAR-STAGING-MEMBERS" ]; then
    python manage.py clear_portal_members --yes
  else
    echo "Skipping member wipe: PORTAL_CLEAR_MEMBERS_ON_DEPLOY requires STAGING_SITE=True and PORTAL_CLEAR_MEMBERS_CONFIRM=CLEAR-STAGING-MEMBERS." >&2
  fi
fi

if [ "${PORTAL_MIGRATE_USERNAMES_ON_DEPLOY}" = "True" ]; then
  python manage.py migrate_portal_usernames --yes
fi

# Create the first portal admin only. Existing passwords are never reset from env vars.
if [ -n "${PORTAL_ADMIN_USERNAME}" ] && [ -n "${PORTAL_ADMIN_PASSWORD}" ]; then
  python manage.py create_portal_admin \
    --username "${PORTAL_ADMIN_USERNAME}" \
    --password "${PORTAL_ADMIN_PASSWORD}" \
    --name "${PORTAL_ADMIN_NAME:-YEA Admin}" \
    --if-missing
fi

if [ -n "${WEBSITE_ADMIN_USERNAME}" ] && [ -n "${WEBSITE_ADMIN_PASSWORD}" ]; then
  python manage.py create_website_admin \
    --username "${WEBSITE_ADMIN_USERNAME}" \
    --password "${WEBSITE_ADMIN_PASSWORD}" \
    --email "${WEBSITE_ADMIN_EMAIL:-}" \
    --if-missing
fi

# Restore Django /admin/ flags for the existing portal admin. Password is unchanged.
python manage.py ensure_django_superuser \
  --username "${PORTAL_ADMIN_USERNAME:-yeaadmin}" \
  --require-portal-admin \
  --skip-if-missing
