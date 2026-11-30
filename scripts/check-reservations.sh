#!/usr/bin/env bash
# Data check after a failure or scaling run: no charger may hold two
# overlapping confirmed reservations, and no idempotency key may appear twice.
# Exits non-zero if either check fails.
#
#   scripts/check-reservations.sh
set -euo pipefail

NS=chargeflow

kubectl -n "$NS" exec -i postgres-0 -- psql -U chargeflow -d chargeflow -v ON_ERROR_STOP=1 -tA -F ' ' <<'SQL' | {
SELECT 'reservations_by_status',
       string_agg(status || '=' || n, ',' ORDER BY status)
FROM (SELECT status, count(*) AS n FROM reservations GROUP BY status) s;

SELECT 'overlapping_confirmed_pairs', count(*)
FROM reservations a
JOIN reservations b
  ON a.charger_id = b.charger_id
 AND a.reservation_id < b.reservation_id
 AND a.status = 'confirmed' AND b.status = 'confirmed'
 AND tstzrange(a.start_time, a.end_time, '[)') && tstzrange(b.start_time, b.end_time, '[)');

SELECT 'duplicate_assignment_ids', count(*)
FROM (SELECT assignment_id FROM reservations
      WHERE assignment_id IS NOT NULL
      GROUP BY assignment_id HAVING count(*) > 1) d;
SQL
    failed=0
    while read -r name value; do
        echo "$name: $value"
        case "$name" in
        overlapping_confirmed_pairs | duplicate_assignment_ids)
            [ "$value" = "0" ] || failed=1
            ;;
        esac
    done
    if [ "$failed" = 1 ]; then
        echo "FAIL: reservation data is inconsistent"
        exit 1
    fi
    echo "OK: no double bookings, no duplicate idempotency keys"
}
