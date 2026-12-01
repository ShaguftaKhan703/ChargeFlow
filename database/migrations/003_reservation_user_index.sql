-- GET /reservations?user_id=... lists a driver's reservations newest first.
-- Without this index every call scans the whole reservations table, so its
-- cost grows with every booking ever made (it saturated PostgreSQL's CPU
-- under the demo load). IF NOT EXISTS makes re-running safe.
CREATE INDEX IF NOT EXISTS reservations_user_start
ON reservations (user_id, start_time DESC);
