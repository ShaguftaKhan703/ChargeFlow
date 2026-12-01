# ChargeFlow Backup and Restore

## Backup Policy and Configuration

- Backup format: PostgreSQL custom-format dump.
- Backup location: `backups/`.
- Backup script: `scripts/backup_chargeflow.sh`.
- Restore script: `scripts/restore_chargeflow.sh`.
- Backup execution during testing: Manual.
- Automated backup schedule: Not configured.
- WAL archiving: Disabled (`archive_mode = off`).

Three manual backups were generated during testing:

| Backup | Time |
|---|---|
| `chargeflow_20261130_152118.dump` | Nov 30, 2026, 15:21:18 |
| `chargeflow_20261130_160315.dump` | Nov 30, 2026, 16:03:15 |
| `chargeflow_20261130_170913.dump` | Nov 30, 2026, 17:09:13 |

The observed intervals were approximately 42 and 66 minutes. These were manual test runs, not an automated schedule.

## Recovery Objectives

- Target RPO: 24 hours (proposed target, not a measured guarantee).
- Target RTO: 1 hour (proposed target).
- Measured recovery time in the full cutover test: 190 seconds (3 minutes, 10 seconds).

The measured RTO covers application shutdown, switching the services to the already-restored recovery database, restarting the application deployments, and verifying the APIs. It does not include the time to create the backup or restore the database.

## Recorded Backup and Restore Results

- Manual backup duration: Approximately 1 second in the recorded runs.
- Backup archive validation: Passed.
- Isolated database restore: Successful; reported duration rounded to less than 1 second.
- Restored table counts: Matched the original database during validation.
- Reservation and queue status distributions: Matched during validation.
- Database constraints and service-role permissions: Verified on the restored database.
- Full application recovery cutover to the restored database: Successful.
- Queue API health check: HTTP 200.
- Reservation API health check: HTTP 200.
- Station API health check: HTTP 200.
- Frontend response: HTTP 200.
- Measured application recovery time: 190 seconds.

## RPO Assessment and Limitations

The restored database matched the original database's record counts and status distributions during comparison. However, exact zero data loss could not be established.

The database has no transaction-level created/updated timestamp columns suitable for this measurement. WAL archiving is disabled, and no automated backup schedule is configured.

Therefore, the exact RPO is not measured or guaranteed. The potential recovery-point gap depends on the age of the latest successful backup when a failure occurs.

## Operational Notes

- Keep PostgreSQL running during application-only shutdown.
- Validate backup archives before restoration.
- Restore into an isolated database when performing routine restore tests.
- Stop application services before a controlled recovery cutover.
- Verify database records, constraints, service permissions, and API health after recovery.
- Coordinate recovery operations with the project team.
