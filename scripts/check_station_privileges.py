"""Executed inside a Station pod by scripts/dev.py station-check.

All statements are rolled back. Refused writes target nonexistent records;
no table is dropped and no existing record is changed.
"""

import os
import psycopg2


def main():
    conn = psycopg2.connect(
        host=os.environ["DB_HOST"], dbname=os.environ["DB_NAME"],
        user=os.environ["DB_USER"], password=os.environ["DB_PASSWORD"],
        connect_timeout=2,
    )
    checks = [
        ("read stations", "SELECT count(*) FROM stations", True),
        ("read chargers", "SELECT count(*) FROM chargers", True),
        ("update operational status", "UPDATE chargers SET status=status WHERE charger_id=-1", True),
        ("delete chargers", "DELETE FROM chargers WHERE charger_id=-1", False),
        ("rename stations", "UPDATE stations SET name=name WHERE station_id=-1", False),
        ("read user emails", "SELECT email FROM users LIMIT 1", False),
        ("change reservations", "UPDATE reservations SET status='cancelled' WHERE reservation_id=-1", False),
        ("read queues", "SELECT count(*) FROM queue_entries", False),
    ]
    failed = False
    print(f"Station database identity: {os.environ['DB_USER']}")
    try:
        for label, sql, allowed in checks:
            try:
                with conn.cursor() as cursor: cursor.execute(sql)
                accepted = True
            except psycopg2.Error:
                accepted = False
            finally:
                conn.rollback()
            ok = accepted == allowed
            failed |= not ok
            print(f"{'PASS' if ok else 'FAIL'} {label}: {'accepted' if accepted else 'refused'}")
    finally:
        conn.close()
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
