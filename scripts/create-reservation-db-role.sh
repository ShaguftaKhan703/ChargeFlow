#!/usr/bin/env bash
# Give the Reservation Service its own least-privilege database login.
#
#   scripts/create-reservation-db-role.sh
#
# Creates the Kubernetes Secret reservation-db-secret with a random password
# (only if it does not exist; the password is never printed or stored in the
# repository), then creates or updates the reservation_svc role in PostgreSQL
# with that password. Safe to re-run.
#
# reservation_svc can only:
#   - read reservations and chargers (chargers: to find an assignment's station)
#   - insert reservations
#   - change a reservation's status (cancel / complete)
#   - own user credentials, account creation, sessions and login throttles
# It cannot delete reservations, change chargers, or touch queues.
set -euo pipefail

NS=chargeflow
SECRET=reservation-db-secret

if ! kubectl -n "$NS" get secret "$SECRET" >/dev/null 2>&1; then
    openssl rand -hex 24 | tr -d '\n' |
        kubectl -n "$NS" create secret generic "$SECRET" --from-file=DB_PASSWORD=/dev/stdin >/dev/null
    echo "Created secret $SECRET"
fi

password=$(kubectl -n "$NS" get secret "$SECRET" -o jsonpath='{.data.DB_PASSWORD}' | base64 --decode)

# The password goes to psql on stdin, not on a command line.
{
    printf "\\\\set pw '%s'\n" "$password"
    cat <<'SQL'
SELECT NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'reservation_svc') AS missing \gset
\if :missing
CREATE ROLE reservation_svc LOGIN;
\endif
ALTER ROLE reservation_svc WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'pw';

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM reservation_svc;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM reservation_svc;
GRANT CONNECT ON DATABASE chargeflow TO reservation_svc;
GRANT USAGE ON SCHEMA public TO reservation_svc;

GRANT SELECT ON reservations, chargers TO reservation_svc;
GRANT SELECT (user_id, name, email, password_hash) ON users TO reservation_svc;
GRANT INSERT (name, email, password_hash) ON users TO reservation_svc;
GRANT USAGE ON SEQUENCE users_user_id_seq TO reservation_svc;
GRANT SELECT, INSERT, DELETE ON user_sessions TO reservation_svc;
GRANT SELECT, INSERT, UPDATE, DELETE ON auth_attempts TO reservation_svc;
GRANT INSERT (user_id, charger_id, start_time, end_time, status, assignment_id)
    ON reservations TO reservation_svc;
GRANT UPDATE (status) ON reservations TO reservation_svc;
GRANT USAGE ON SEQUENCE reservations_reservation_id_seq TO reservation_svc;
SQL
} | kubectl -n "$NS" exec -i postgres-0 -- psql -U chargeflow -d chargeflow -v ON_ERROR_STOP=1 -q

echo "Role reservation_svc is ready; the reservation Deployment reads $SECRET."
