"""Process durable timed requests without requiring an open browser."""
from datetime import datetime, timezone
import logging
import os
import threading

from fastapi import HTTPException
from psycopg2.extras import RealDictCursor

ENABLED = os.getenv("QUEUE_AUTO_ASSIGN", "false").lower() == "true"
INTERVAL = max(1, float(os.getenv("QUEUE_DISPATCH_SECONDS", "5")))
logger = logging.getLogger("chargeflow.queue")


def install(app, connect, assign, eligible=None):
    stop = threading.Event()
    worker = None

    def dispatch(row):
        # One automatic dispatcher per station across API replicas. Keep this
        # lock on a separate connection: the assignment commits its durable
        # claim before HTTP and must not wait on our own uncommitted row writes.
        # PostgreSQL releases the transaction lock if a worker dies.
        with connect() as lease, lease.cursor() as lock:
            lock.execute("SELECT pg_try_advisory_xact_lock(2182026, %s)",
                         (row["station_id"],))
            if not lock.fetchone()[0]:
                return
            if row["status"] == "assigning":
                start = row["assignment_start_time"]
                end = row["assignment_end_time"]
            else:
                start = max(row["requested_start_time"], datetime.now(timezone.utc))
                end = row["requested_end_time"]
            try:
                if row["status"] == "waiting" and eligible is not None:
                    try:
                        eligible(row["station_id"], row["user_id"], start, end)
                    except HTTPException as error:
                        if error.status_code != 409:
                            raise
                        with connect() as conn, conn.cursor() as cur:
                            cur.execute("""UPDATE queue_entries SET status='cancelled',
                                last_attempt_at=now(),last_assignment_error=%s
                                WHERE queue_id=%s AND status='waiting'""",
                                (str(error.detail),row["queue_id"]))
                        return
                with connect() as conn, conn.cursor() as cur:
                    cur.execute("UPDATE queue_entries SET last_attempt_at=now() WHERE queue_id=%s",
                                (row["queue_id"],))
                assign(row["station_id"], start, end, row["queue_id"])
            except HTTPException as error:
                with connect() as conn, conn.cursor() as cur:
                    cur.execute("""
                        UPDATE queue_entries SET last_assignment_error=%s,
                            status=CASE WHEN %s=422 AND requested_end_time<=now()
                                        THEN 'expired' ELSE status END
                        WHERE queue_id=%s AND status IN ('waiting','assigning')
                    """, (str(error.detail), error.status_code, row["queue_id"]))

    def run():
        while not stop.is_set():
            try:
                with connect() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
                    cur.execute("""
                        UPDATE queue_entries SET status='expired'
                        WHERE status='waiting' AND requested_end_time<=now()
                    """)
                    cur.execute("""
                        SELECT queue_id,user_id,station_id,status,requested_start_time,requested_end_time,
                            assignment_start_time,assignment_end_time
                        FROM queue_entries
                        WHERE requested_start_time IS NOT NULL
                          AND ((status='waiting' AND requested_end_time>now())
                            OR (status='assigning' AND assignment_start_time IS NOT NULL))
                        ORDER BY joined_at,queue_id LIMIT 100
                    """)
                    candidates = cur.fetchall()
                for row in candidates:
                    if stop.is_set():
                        break
                    dispatch(row)
            except Exception:
                logger.exception("Automatic assignment will retry; persisted claims are retained")
            stop.wait(INTERVAL)

    def startup():
        nonlocal worker
        if ENABLED:
            stop.clear()
            worker = threading.Thread(target=run, name="queue-dispatch", daemon=True)
            worker.start()

    def shutdown():
        stop.set()
        if worker is not None:
            worker.join(timeout=20)

    app.add_event_handler("startup", startup)
    app.add_event_handler("shutdown", shutdown)
