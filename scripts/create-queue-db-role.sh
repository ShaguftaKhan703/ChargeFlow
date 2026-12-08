
#!/usr/bin/env bash
# Give the Queue Service its own least-privilege database login.
#
# Creates the Kubernetes Secret queue-db-secret with a random password
# (only if it does not exist; the password is never printed or stored
# in the repository), then creates or updates the queue_svc role.
# Safe to re-run.

set -euo pipefail

NS=chargeflow
SECRET=queue-db-secret

# Create the Kubernetes Secret if it does not exist.
if ! kubectl -n "$NS" get secret "$SECRET" >/dev/null 2>&1; then
    openssl rand -hex 24 | tr -d '\n' |
        kubectl -n "$NS" create secret generic "$SECRET" \
            --from-file=DB_PASSWORD=/dev/stdin >/dev/null
    echo "Created secret $SECRET"
fi

password=$(kubectl -n "$NS" get secret "$SECRET" \
    -o jsonpath='{.data.DB_PASSWORD}' | base64 --decode)

# Pass the password to psql through stdin, not a command-line argument.
{
    printf "\\\\set pw '%s'\n" "$password"

    cat <<'SQL'
SELECT NOT EXISTS (
    SELECT FROM pg_roles WHERE rolname = 'queue_svc'
) AS missing \gset

\if :missing
CREATE ROLE queue_svc LOGIN;
\endif

ALTER ROLE queue_svc
    WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'pw';

-- Remove previous permissions so this script is safe to rerun.
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM queue_svc;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM queue_svc;

GRANT CONNECT ON DATABASE chargeflow TO queue_svc;
GRANT USAGE ON SCHEMA public TO queue_svc;

-- Read only the user fields needed by Queue Service.
GRANT SELECT (user_id, name) ON users TO queue_svc;

-- Queue Service locks station rows using SELECT ... FOR UPDATE.
-- PostgreSQL requires UPDATE privilege for this locking operation.
GRANT SELECT (station_id), UPDATE (station_id)
    ON stations TO queue_svc;

-- Read queue entries and their assignment/recovery information.
GRANT SELECT (
    queue_id,
    user_id,
    station_id,
    joined_at,
    status,
    assignment_id,
    assignment_start_time,
    assignment_end_time,
    reservation_id,
    requested_start_time, requested_end_time, assigned_at,
    last_attempt_at, last_assignment_error
) ON queue_entries TO queue_svc;

-- Insert new queue entries.
GRANT INSERT (user_id, station_id, requested_start_time, requested_end_time)
    ON queue_entries TO queue_svc;

-- Update queue status and persisted assignment information.
GRANT UPDATE (
    status,
    assignment_id,
    assignment_start_time,
    assignment_end_time,
    reservation_id,
    requested_start_time, requested_end_time, assigned_at,
    last_attempt_at, last_assignment_error
) ON queue_entries TO queue_svc;

-- Required for the SERIAL queue_id column.
GRANT USAGE ON SEQUENCE queue_entries_queue_id_seq TO queue_svc;

SQL
} | kubectl -n "$NS" exec -i postgres-0 -- \
    psql -U chargeflow -d chargeflow -v ON_ERROR_STOP=1 -q

echo "Role queue_svc is ready; the Queue Deployment reads $SECRET."
