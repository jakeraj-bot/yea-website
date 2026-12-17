#!/usr/bin/env bash
set -o errexit

# Routine production deploy: dependencies, static files, and reviewed migrations only.
# Do not create administrators, grant privileges, reset passwords, seed org/financial
# defaults, or recreate removed configuration from this script.
pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate --no-input

# Leftover initialization environment variables are ignored here on purpose.
# PORTAL_BOOTSTRAP_ON_DEPLOY, PORTAL_ADMIN_USERNAME / PORTAL_ADMIN_PASSWORD,
# and WEBSITE_ADMIN_USERNAME / WEBSITE_ADMIN_PASSWORD must not start setup
# during ordinary production builds even if they remain set in Render.
# Initial setup and explicit maintenance stay separately authorized
# management commands (empty-system org defaults, first portal admin,
# website admin, Django backend flags). Member wipes and username
# migrations are never part of deploy.
