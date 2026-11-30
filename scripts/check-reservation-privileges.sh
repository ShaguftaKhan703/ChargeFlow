#!/usr/bin/env bash
# Evidence for least privilege: from inside a running Reservation pod, using
# the credential the service actually runs with, try one allowed and several
# refused operations. Every write is rolled back, so nothing changes.
#
#   scripts/check-reservation-privileges.sh
set -euo pipefail

kubectl -n chargeflow exec -i deploy/reservation-service -- python - <<'PY'
import os
import psycopg2

conn = psycopg2.connect(
    host=os.environ["DB_HOST"], dbname=os.environ["DB_NAME"],
    user=os.environ["DB_USER"], password=os.environ["DB_PASSWORD"],
)
print(f"connected as {os.environ['DB_USER']}")

checks = [
    ("read reservations", "SELECT count(*) FROM reservations", True),
    ("cancel a reservation (status only)",
     "UPDATE reservations SET status = status WHERE reservation_id = -1", True),
    ("delete reservations", "DELETE FROM reservations WHERE reservation_id = -1", False),
    ("rewrite reservation times",
     "UPDATE reservations SET start_time = start_time WHERE reservation_id = -1", False),
    ("change a charger's status (Station owns chargers)",
     "UPDATE chargers SET status = 'offline' WHERE charger_id = -1", False),
    ("read the queue (Queue owns it)", "SELECT count(*) FROM queue_entries", False),
    ("read user emails", "SELECT email FROM users LIMIT 1", False),
    ("drop the reservations table", "DROP TABLE reservations", False),
]

failed = False
for name, sql, should_pass in checks:
    with conn.cursor() as cursor:
        try:
            cursor.execute(sql)
            outcome = "accepted"
        except psycopg2.Error as e:
            outcome = "refused (" + e.pgerror.splitlines()[0].replace("ERROR:  ", "") + ")"
    conn.rollback()
    ok = outcome.startswith("accepted") == should_pass
    failed |= not ok
    print(f"{'OK ' if ok else 'BAD'} {name}: {outcome}")

raise SystemExit(1 if failed else 0)
PY
