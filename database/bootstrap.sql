-- Run with psql -v ON_ERROR_STOP=1 -f /bootstrap/bootstrap.sql.
-- Preserve existing data, serialize setup, and adopt already-applied migrations.
\set ON_ERROR_STOP on
SELECT pg_advisory_lock(2182026);

SELECT count(*) = 0 AS fresh
FROM information_schema.tables
WHERE table_schema = 'public'
  AND table_name IN ('users', 'stations', 'chargers', 'reservations', 'queue_entries')
\gset
\if :fresh
    \ir init.sql
    \ir seed.sql
\endif

DO $$
BEGIN
    IF (SELECT count(*) FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name IN
        ('users','stations','chargers','reservations','queue_entries')) <> 5 THEN
        RAISE EXCEPTION 'Incomplete base schema. Inspect the existing database before setup; no tables were deleted.';
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    adopted BOOLEAN NOT NULL DEFAULT false
);

-- Migration 001 has three columns and three indexes. Never guess when a
-- database has only part of that signature: stop for an explicit repair.
SELECT count(*) AS migration_columns FROM information_schema.columns
WHERE table_schema = 'public' AND
 ((table_name = 'reservations' AND column_name = 'assignment_id' AND data_type = 'uuid') OR
  (table_name = 'queue_entries' AND column_name = 'assignment_id' AND data_type = 'uuid') OR
  (table_name = 'queue_entries' AND column_name = 'reservation_id' AND data_type = 'integer'))
\gset
SELECT count(*) AS migration_indexes FROM pg_indexes
WHERE schemaname = 'public' AND indexname IN
 ('unique_queue_assignment_id','unique_reservation_assignment_id','unique_active_user_station')
\gset
SELECT (:migration_columns::int = 3 AND :migration_indexes::int = 3
 AND EXISTS (SELECT FROM pg_constraint WHERE conrelid = 'queue_entries'::regclass
     AND conname = 'queue_entries_status_check'
     AND pg_get_constraintdef(oid) LIKE '%assigning%')) AS m1_present,
 (:migration_columns::int <> 0 OR :migration_indexes::int <> 0) AS m1_partial,
 EXISTS (SELECT FROM schema_migrations WHERE version = '001_queue_reservation_reliability') AS m1_recorded
\gset
\if :m1_present
    INSERT INTO schema_migrations (version, adopted)
    VALUES ('001_queue_reservation_reliability', true) ON CONFLICT DO NOTHING;
\else
    \if :m1_recorded
        DO $$ BEGIN RAISE EXCEPTION 'Migration 001 is recorded but its schema is incomplete'; END $$;
    \endif
    \if :m1_partial
        DO $$ BEGIN RAISE EXCEPTION 'Migration 001 is partially applied; inspect the schema before continuing'; END $$;
    \endif
    \ir migrations/001_queue_reservation_reliability.sql
    INSERT INTO schema_migrations (version) VALUES ('001_queue_reservation_reliability');
\endif

SELECT count(*) = 2 AS m2_present, count(*) = 1 AS m2_partial
FROM information_schema.columns WHERE table_schema = 'public'
 AND table_name = 'queue_entries'
 AND column_name IN ('assignment_start_time', 'assignment_end_time')
 AND data_type = 'timestamp with time zone'
\gset
SELECT EXISTS (SELECT FROM schema_migrations WHERE version = '002_queue_assignment_times') AS m2_recorded
\gset
\if :m2_present
    INSERT INTO schema_migrations (version, adopted)
    VALUES ('002_queue_assignment_times', true) ON CONFLICT DO NOTHING;
\else
    \if :m2_recorded
        DO $$ BEGIN RAISE EXCEPTION 'Migration 002 is recorded but its schema is incomplete'; END $$;
    \endif
    \if :m2_partial
        DO $$ BEGIN RAISE EXCEPTION 'Migration 002 is partially applied; inspect the schema before continuing'; END $$;
    \endif
    \ir migrations/002_queue_assignment_times.sql
    INSERT INTO schema_migrations (version) VALUES ('002_queue_assignment_times');
\endif

-- Migration 003 only adds an index with IF NOT EXISTS, so it is safe to run
-- whether or not it was applied before.
\ir migrations/003_reservation_user_index.sql
INSERT INTO schema_migrations (version) VALUES ('003_reservation_user_index')
ON CONFLICT DO NOTHING;

\ir migrations/004_queue_booking_windows.sql
INSERT INTO schema_migrations(version) VALUES ('004_queue_booking_windows') ON CONFLICT DO NOTHING;

\ir verify_seed.sql
\ir migrations/005_authentication.sql
INSERT INTO schema_migrations(version) VALUES ('005_authentication') ON CONFLICT DO NOTHING;
SELECT version, adopted FROM schema_migrations ORDER BY version;
SELECT pg_advisory_unlock(2182026);
