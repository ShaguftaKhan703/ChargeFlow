# ChargeFlow Backup and Restore

## Backup Policy

- Backup frequency: Daily.
- Backup format: PostgreSQL custom-format dump.
- Backup location: backups/
- Backup script: scripts/backup_chargeflow.sh
- Restore script: scripts/restore_chargeflow.sh

## Recovery Objectives

- Target RPO: 24 hours.
- Target RTO: 1 hour.
- These are proposed operational targets, not measured guarantees.

## Recorded Test Results

- Manual backup duration: 1 second.
- Automated backup duration: 1 second.
- Backup archive validation: Passed.
- Automated isolated database restore: Less than 1 second.
- Restored table counts: All six matched.
- Temporary restore databases: Successfully removed.
- Application deployments: Stopped and restarted successfully.
- Queue API: HTTP 200.
- Reservation API: HTTP 200.
- Station API: HTTP 200.

## Recovery Test Limitation

The application was stopped during the recovery exercise.
The backup was restored into an isolated database, and the
application was subsequently restarted against its original
production database.

The application was not pointed to the restored database.
Therefore, full database-to-application recovery time and
end-to-end RTO have not yet been measured.

## Operational Notes

- Keep PostgreSQL running during application-only shutdown.
- Validate backups before attempting restoration.
- Restore into an isolated database for routine testing.
- Coordinate production recovery with the project team.
