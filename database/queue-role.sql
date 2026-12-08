-- Least-privilege permissions for Queue Service.

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM queue_svc;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM queue_svc;

GRANT CONNECT ON DATABASE chargeflow TO queue_svc;
GRANT USAGE ON SCHEMA public TO queue_svc;

-- Queue validation and display queries.
GRANT SELECT (user_id, name) ON users TO queue_svc;
GRANT SELECT ON stations TO queue_svc;

-- Queue serializes assignment selection using SELECT FOR UPDATE.
GRANT UPDATE (station_id) ON stations TO queue_svc;

-- Queue lifecycle and assignment operations.
GRANT SELECT, INSERT ON queue_entries TO queue_svc;

GRANT UPDATE (
    status,
    assignment_id,
    assignment_start_time,
    assignment_end_time,
    reservation_id,
    requested_start_time, requested_end_time, assigned_at,
    last_attempt_at, last_assignment_error
) ON queue_entries TO queue_svc;

-- Required for automatically generated queue IDs.
GRANT USAGE ON SEQUENCE queue_entries_queue_id_seq TO queue_svc;
