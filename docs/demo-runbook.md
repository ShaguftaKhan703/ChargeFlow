# ChargeFlow local demo runbook

Use Python 3.12+, Docker Desktop Linux containers with kind Kubernetes, and
`kubectl` context `docker-desktop`. Run at the repository root. Activate `.venv`
or replace `python` with `.venv\Scripts\python.exe`. Experiments also need
`python -m pip install -r load-test/requirements.txt`.

| Step | Command / result |
|---|---|
| Start / recover deployments | `python scripts/dev.py up` — preserves records/PVC/Secrets, applies migrations, imports source-hashed images, restores two replicas per API |
| Open | `http://127.0.0.1:18081`; Docker's 18080/8001–8003 use a separate database |
| Inspect | `python scripts/dev.py status` |
| Safe full verification | `python scripts/check_combined.py` — private Docker network and disposable tmpfs database; existing demo queues preserved |
| Live integration checks | `python scripts/dev.py test` — only on idle data; refuses waiting/assigning drivers at station 1 before starting |
| Monitor | `python scripts/dashboard.py --csv results/dashboard.csv` — separate terminal; Ctrl+C stops it; save a screenshot of all API instances |
| Resources under separate load | `python scripts/capture_resources.py --seconds 45 --out results/resources.json` |
| Preserved-data resource baseline | `python scripts/measure_local.py` — existing task mix, idle users only, own-record cleanup and status restoration |
| Crash | `python scripts/experiment.py failure --mode crash --baseline 120 --after 180` — requires two ready Reservation replicas |
| Graceful removal | `python scripts/experiment.py failure --mode delete --baseline 120 --after 180` |
| Scale under load | `python scripts/experiment.py scale --from 1 --to 3 --baseline 120 --after 180` |
| Baseline replicas | `kubectl -n chargeflow scale deploy reservation-service --replicas=2` |
| Backup (Bash/WSL) | `bash scripts/backup_chargeflow.sh` — saves and validates a dump; PostgreSQL must be running |
| Isolated restore (Bash/WSL) | `bash scripts/restore_chargeflow.sh backups/chargeflow_TIMESTAMP.dump recovery_demo` — refuses the main/existing database; requires a running PostgreSQL pod |
| Recover data | Follow [BACKUP_RESTORE.md](../BACKUP_RESTORE.md). A full store-outage/cutover procedure with complete timing/data-loss verification remains with Keerthy; do not delete/replace the live database as a shortcut. |
| Stop, retain data | `python scripts/dev.py stop`; later `up` restarts; PVC/Secrets remain |

Run one experiment at a time. The live-test preflight is not a lock: pause
manual submissions while testing. Never clear other drivers' entries to make
a check pass. Prefer disposable-data tests when the demo dataset is occupied.

Experiment cleanup can remove entries for configured load users. Use dedicated
synthetic identities and inspect current queues; do not run broad cleanup on
manual/shared entries. Save settings, image tags, raw requests, pod samples,
data checks and summaries. New experiment results are ignored by default;
add reviewed artifacts explicitly to Git.

Presentation sequence: startup/load, stable baseline, hypothesis and changed
assumptions, crash/recovery, one-to-many scaling, per-instance traffic and the
measured PostgreSQL limit, then consistency, a threat/control, cost and limits.
Each member answers a question about their service. Recorded runs support
rehearsal but do not replace the professor's live demonstration.

If startup fails, preserve the error and inspect pod logs/events. Do not delete
a PVC, reset tables or rotate an unknown password. Healthy HTTP probes alone
do not prove reservation/queue workflows succeed.
