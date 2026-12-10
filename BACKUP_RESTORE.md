# ChargeFlow backup and recovery

## Current policy

The Kubernetes postgres-backup CronJob runs every five minutes, with overlapping
scheduled jobs forbidden, a 60-second late-start window and a 240-second job
deadline. It uses the pinned PostgreSQL 16 image and the existing runtime DB
Secret. It writes a custom-format dump, validates its archive listing, flushes
the copy, then publishes the completed filename on the separate postgres-backups
PVC. Completed dumps older than 24 hours are removed from that dedicated volume.
The 5 GiB volume must be monitored for capacity.

Start/reapply the schedule with the normal one-command setup, or only apply
kubernetes/maintenance/postgres-backup.yaml. Test one job without stopping
the live database:

~~~powershell
python scripts/check_backup_schedule.py --out results/shared-checks/backup-schedule-20261209.json
~~~

The recorded job was manually instantiated from the installed CronJob template.
Its copy plus validation took **1.594844 seconds**. Evidence records its job
timestamps, size, SHA-256 and successful archive validation; the archive
contents and runtime password are not committed.

The follow-up scheduler observation also recorded successful automatic jobs
scheduled at 22:15 and 22:20 UTC, each completed five seconds after its recorded
start. Those job lifetimes include pod startup and differ from dump/copy time.

The nominal recovery-point target is the five-minute interval plus usable-copy
time: **301.59 seconds** with that observed duration, if jobs start on time and
succeed. The permitted late-start allowance can add 60 seconds. A failed/missed
backup, exhausted volume or unavailable scheduler can make the latest usable
copy older, so this is not an unconditional maximum-loss guarantee. Both
volumes are on the local laptop: this is not off-site or host-disaster protection.
WAL archiving and point-in-time recovery are not configured.

## Complete measured restore: December 9 follow-up

Evidence: results/shared-checks/report-ready-20261209/recovery.json, with
verification.json, backend-tests.txt, browser-tests.txt and validation.log.

This was a deliberately isolated Docker store-loss experiment using the current
API images and distinct restricted service database roles. It did not stop,
replace or copy either live demo store. It is follow-up validation, not the
in-class demo and not a measurement of Kubernetes disaster-recovery time.

| Measurement | Observed result |
|---|---:|
| Backup dump/copy/flush/archive-validation duration | 0.897 s |
| Restore command alone | 0.488 s |
| Complete recovery time | **16.763 s** |
| Acknowledged reservation writes after the snapshot | 2 |
| Those post-snapshot writes absent after restore | **2** |
| Pre-backup table count/content digests matching after restore | **8 of 8** |
| Confirmed charger overlaps after restore | 0 |
| During-outage read | HTTP 503 |
| Restored pre-backup reservation read | HTTP 200 |
| Restored user session and Station/Queue/frontend checks | Passed |
| Intended/refused service-role operations before and after restore | Passed |

Recovery time starts immediately before stopping the source PostgreSQL store.
It includes observing a failed application read, removing only the disposable
source store, starting a blank replacement, recreating login roles privately,
restoring the archive, restarting API clients, and verifying all table digests,
specific records, the original session, service responses and role permissions.
It ends after these checks, not when PostgreSQL merely starts.

The snapshot contained 24 users, 3 stations, 6 chargers, 42 reservations,
13 queue entries, 5 migrations, 17 session records and 3 throttle records.
Counts and canonical content digests matched for every table. Password hashes
and session records themselves are not published.

The loss markers were two successful, acknowledged writes deliberately made
after the backup. Their absence is expected snapshot recovery behavior, not
zero data loss. The snapshot's age at failure was bounded between 0.037 and
0.934 seconds by backup start/completion timestamps. This observed fresh-copy
age is not the five-minute deployed scheduling guarantee.

The operator sequence is scripted; it is not automatic failover. Images were
already available, the dataset was small, and the experiment used synthetic
data and a local Docker network. Do not substitute 16.763 seconds for a
production/Kubernetes recovery promise.

The test containers did not have the Kubernetes CPU/memory limits applied.
Queue's stronger, separately confirmed SIGTERM ordering proof is in
results/shared-checks/report-ready-20261209-shutdown-confirmed/queue-shutdown.json;
use that record, rather than the earlier stop-invocation timing, for shutdown.

## Reproduce safely

The recovery/UI checker needs the optional local development dependencies:

~~~powershell
python -m pip install -r reservation-service/requirements.txt -r frontend/tests/requirements.txt
~~~

~~~powershell
python scripts/check_combined.py --browser --recovery --evidence-dir results/shared-checks/NEW_UNIQUE_DIRECTORY
~~~

The checker refuses the real store names, creates its own private network and
tmpfs PostgreSQL, and saves private archives under ignored backups/. Existing
evidence directories are not overwritten. The published results contain
counts, digests, nonsecret operation IDs and timings. A duplicate keyed
reservation write is also checked to apply once.

A PostgreSQL database dump does not recreate cluster login roles/passwords.
The checker recreates service logins from its private runtime configuration
before restoration; restored object grants then refer to those roles.

## Existing operational tools and historical result

scripts/backup_chargeflow.sh still creates an on-demand private backup.
scripts/restore_chargeflow.sh restores a chosen local archive to a new isolated
database and refuses the live chargeflow database or an existing target.
It requires an already running PostgreSQL server and is not, by itself, a
complete loss-of-store recovery/cutover procedure.

The older November test recorded **190 seconds** for application shutdown,
switching to an already restored recovery database, restarting services and
checking APIs. It excluded database restoration and must remain labelled
application cutover time, not full RTO. The earlier manual backup intervals
(about 42 and 66 minutes) were not an automated schedule and established no
fixed maximum RPO. The December 9 results supplement, not rewrite, that history.

For a real-store incident, preserve the old volume, select and validate a
private backup, restore into a separate replacement store, recreate runtime
roles/permissions, verify data and ownership checks, then coordinate the app
cutover with the team. The disposable checker never performs that live cutover.
