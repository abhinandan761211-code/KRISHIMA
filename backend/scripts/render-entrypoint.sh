#!/usr/bin/env bash
# KRISHIMA pilot container entrypoint (Render Web Service).
#
# Order matters:
#   1. decide whether the EFFECTIVE database is the pilot project, before Alembic can
#      touch anything (see backend/app/db/pilot_guard.py)
#   2. apply forward migrations only (never downgrade)
#   3. hand over to uvicorn on Render's PORT
#
# A brand-new service often boots before SUPPORT_OPERATOR_IDS exists. The pilot user
# whose id belongs there must register on the deployed service, so requiring it now
# would be circular. The service therefore starts when SUPPORT_OPERATOR_IDS is empty
# (the app already logs that the desk is closed), but still refuses a database that is
# not the pilot project.
set -euo pipefail

cd /app/backend

# Every failure below is a configuration problem the operator must fix; print the
# reason instead of a traceback so the Render log says what to do.

if [ -z "${SUPPORT_OPERATOR_IDS:-}" ]; then
  echo "[entrypoint] SUPPORT_OPERATOR_IDS is empty: starting so the pilot operator can" \
       "register, then set it and redeploy. The support desk is closed until then."
fi

echo "[entrypoint] validating data directory"
if ! python -m app.db.pilot_guard; then
  echo "[entrypoint] refusing to migrate: the database check failed (see above)." >&2
  exit 1
fi

echo "[entrypoint] applying forward migrations"
alembic upgrade head
alembic current

exec uvicorn app.main:app \
  --host 0.0.0.0 \
  --port "${PORT:-8000}" \
  --workers "${WEB_CONCURRENCY:-1}" \
  --proxy-headers \
  --forwarded-allow-ips '*'
