#!/bin/bash
set -euo pipefail

NAMESPACE="chargeflow"
POD="postgres-0"

if [[ $# -ne 2 ]]; then
    echo "Usage: bash scripts/restore_chargeflow.sh <backup.dump> <target_database>"
    exit 1
fi

BACKUP_FILE="$1"
TARGET_DB="$2"

if [[ ! -f "$BACKUP_FILE" ]]; then
    echo "ERROR: Backup file not found: $BACKUP_FILE"
    exit 1
fi

if [[ ! "$TARGET_DB" =~ ^[a-zA-Z][a-zA-Z0-9_]*$ ]] || [[ "$TARGET_DB" == "chargeflow" ]]; then
    echo "ERROR: Use a valid isolated database name, not chargeflow."
    exit 1
fi

echo "Validating backup archive..."
kubectl exec -i -n "$NAMESPACE" "$POD" -- \
    sh -c 'pg_restore --list' < "$BACKUP_FILE" > /dev/null

echo "Checking target database..."
EXISTS=$(kubectl exec -n "$NAMESPACE" "$POD" -- sh -c \
    "psql -U \"\$POSTGRES_USER\" -d postgres -tAc \"SELECT 1 FROM pg_database WHERE datname = '$TARGET_DB'\"")

if [[ "$EXISTS" == *1* ]]; then
    echo "ERROR: Database $TARGET_DB already exists. Refusing to overwrite."
    exit 1
fi

echo "Creating isolated database: $TARGET_DB"
kubectl exec -n "$NAMESPACE" "$POD" -- sh -c \
    "createdb -U \"\$POSTGRES_USER\" \"$TARGET_DB\""

echo "Restoring backup..."
START_TIME=$(date +%s)

kubectl exec -i -n "$NAMESPACE" "$POD" -- sh -c \
    "pg_restore -U \"\$POSTGRES_USER\" -d \"$TARGET_DB\" --exit-on-error" \
    < "$BACKUP_FILE"

END_TIME=$(date +%s)
DURATION=$((END_TIME - START_TIME))

echo "Restore successful!"
echo "Target database: $TARGET_DB"
echo "Restore duration: ${DURATION} seconds"
