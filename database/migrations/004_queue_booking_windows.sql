-- Preserve legacy entries without inventing a charging window for their drivers.
ALTER TABLE queue_entries ADD COLUMN IF NOT EXISTS requested_start_time TIMESTAMPTZ;
ALTER TABLE queue_entries ADD COLUMN IF NOT EXISTS requested_end_time TIMESTAMPTZ;
ALTER TABLE queue_entries ADD COLUMN IF NOT EXISTS assigned_at TIMESTAMPTZ;
ALTER TABLE queue_entries ADD COLUMN IF NOT EXISTS last_attempt_at TIMESTAMPTZ;
ALTER TABLE queue_entries ADD COLUMN IF NOT EXISTS last_assignment_error TEXT;
ALTER TABLE queue_entries DROP CONSTRAINT IF EXISTS queue_entries_status_check;
ALTER TABLE queue_entries ADD CONSTRAINT queue_entries_status_check
    CHECK (status IN ('waiting','assigning','assigned','cancelled','expired'));
CREATE INDEX IF NOT EXISTS queue_dispatch_pending
    ON queue_entries(station_id, joined_at, queue_id)
    WHERE status IN ('waiting','assigning');
