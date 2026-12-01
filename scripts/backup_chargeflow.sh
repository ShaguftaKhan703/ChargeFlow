#!/bin/bash
set -euo pipefail

NAMESPACE="chargeflow"
POD="postgres-0"
BACKUP_DIR="backups"

mkdir -p "$BACKUP_DIR"

TIMESTAMP=$(date +%Y%m%d_%H%M%S)
BACKUP_FILE="$BACKUP_DIR/chargeflow_${TIMESTAMP}.dump"

echo "Starting ChargeFlow PostgreSQL backup..."

START_TIME=$(date +%s)

kubectl exec -n "$NAMESPACE" "$POD" -- sh -c \
  'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \
  > "$BACKUP_FILE"

END_TIME=$(date +%s)
DURATION=$((END_TIME - START_TIME))

echo "Validating backup archive..."

cat "$BACKUP_FILE" | kubectl exec -i -n "$NAMESPACE" "$POD" -- \
  sh -c 'pg_restore --list' > /dev/null

echo "Backup successful!"
echo "File: $BACKUP_FILE"
echo "Size: $(du -h "$BACKUP_FILE" | cut -f1)"
echo "Duration: ${DURATION} seconds"
echo "SHA-256:"
shasum -a 256 "$BACKUP_FILE"
