# ChargeFlow runbook — report appendix

Prerequisites: Python 3.12+, Docker Desktop Linux containers with Kubernetes,
kubectl context docker-desktop. Run from the repository root. Use your
virtual-environment Python. Never print Secret values or database dumps.
Load experiments require load-test/requirements.txt; optional recovery/browser
checks require reservation-service/requirements.txt and frontend/tests/requirements.txt.

| Action | Command |
|---|---|
| Start / recover app | python scripts/dev.py up |
| Open / inspect | http://127.0.0.1:18081; python scripts/dev.py status |
| Stop, retain data | python scripts/dev.py stop |
| Monitor each API instance | python scripts/dashboard.py --csv results/dashboard.csv |
| Scale Reservation under load | python scripts/experiment.py scale --from 1 --to 3 --baseline 120 --after 180 |
| Inject one-replica crash | python scripts/experiment.py failure --mode crash --baseline 120 --after 180 |
| Restore two Reservation replicas | kubectl -n chargeflow scale deploy reservation-service --replicas=2 |
| Inspect five-minute backups | kubectl -n chargeflow get cronjobs,jobs |
| Check one backup job | python scripts/check_backup_schedule.py --out results/backup-check.json |
| Safe complete restore exercise | python scripts/check_combined.py --browser --recovery --evidence-dir results/shared-checks/NEW_RUN |

Run load/failure/scaling only with dedicated synthetic users and an idle team
environment. The experiment script sends the proposal request mix. Do not run
its broad queue cleanup against another person's active records. Preserve raw
requests, events, per-instance metrics, settings/images and data checks.

The restore exercise destroys only its own disposable Docker store. Recovery
includes creating a blank replacement, restoring its private dump, recreating
runtime logins, restarting clients and checking records, sessions and table
digests. It never replaces the live Kubernetes database.

For a real store incident: preserve the old volume; validate a private backup;
restore a separate replacement; recreate roles/permissions; verify data and
API authorization; then coordinate the live cutover. See BACKUP_RESTORE.md.
Do not delete the only database/PVC to simulate this procedure.

Health: every API uses DB-independent /health and DB-aware /ready. Station and
Reservation use 5s preStop + 20s request drain in 30s grace. Queue uses 5s
preStop + 20s drain + dispatcher join up to 20s in 60s grace. PostgreSQL has
one primary and frontend one replica; losing either interrupts that component.

Evidence versions and limits: docs/report-readiness.md. Historical demo
preparation runs and later validation must remain separately identified.
