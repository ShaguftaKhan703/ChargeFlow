# Shared local baseline

Shagufta owns this setup and Station Service. Reservation and Queue application
code remains with Evan and Keerthy. This guide covers implementation and testing.

## Prerequisites

- Python 3.12+, Docker Desktop running Linux containers, and `kubectl` on PATH.
- Docker Desktop Kubernetes enabled with the **kind provisioner** and context
  `docker-desktop`. The image importer intentionally checks for Docker-backed
  node containers and fails on unsupported cluster layouts.
- Run commands from the repository root. No host Bash, activation script,
  Python package install, or Windows execution-policy change is required.

## One-command Kubernetes startup

```powershell
python scripts/dev.py up
```

Open **http://127.0.0.1:18081**. This is a Kubernetes LoadBalancer Service pointing
to Nginx. Nginx routes through the three backend Services, so new connections
can reach different backend replicas. A backend pod port-forward would pin
traffic to one instance and should not be used as scaling evidence.

Startup performs these steps:

1. Creates an ignored `.env` with a generated password if none exists. If an
   existing `.env` contains `change_me`, replace it before running setup.
2. Applies the namespace, PostgreSQL initialization ConfigMap and manifests.
   Existing Kubernetes Secrets and persistent data are preserved.
3. Runs `database/bootstrap.sql` through PostgreSQL. It creates a fresh schema
   when appropriate, applies missing migrations, and verifies synthetic data.
4. Reuses existing service Secrets or generates them at runtime. It provisions
   `station_svc`, `reservation_svc`, and `queue_svc`. Reservation/Queue grants
   come directly from their owners' existing role scripts; passwords travel on
   stdin and are never written to images, manifests, or logs.
5. Builds source-hashed `chargeflow-*:dev-...` image tags and explicitly imports
   them into **every** local Kubernetes node's `k8s.io` image store.
6. Applies the existing application manifests with those image tags, then waits
   for the deployments. Station/Reservation/Queue run two replicas each;
   frontend and PostgreSQL run one each.

Repeated startup preserves records, detects already-applied migrations, reuses
Secrets, and does not require deleting a volume. Migration records are stored
in `schema_migrations`. Known manually applied migrations are adopted only
when their expected schema is present. A partial signature stops setup rather
than guessing or overwriting data.

Fresh seed scripts check the expected synthetic identities: 3 sample stations,
6 chargers at those stations, and users 1–20 with their demo email addresses.
Additional non-demo users/stations and reservation/queue history are allowed.
If seed verification fails, inspect the data; setup will not overwrite user IDs.
The optional `database/backfill-demo-users.sql` remains available for an older
**demo** database with missing synthetic users.

## Endpoints and ports

| Purpose | Kubernetes demo | Separate Docker development stack |
| --- | --- | --- |
| Frontend | `http://127.0.0.1:18081` | `http://127.0.0.1:18080` |
| Station | `/api/station/stations` through the frontend | `http://127.0.0.1:8001` |
| Reservation | `/api/reservation/reservations` through the frontend | `http://127.0.0.1:8002` |
| Queue | `/api/queue/queues/1` through the frontend | `http://127.0.0.1:8003` |
| Database | Internal `postgres:5432` | Host `127.0.0.1:5433` by default |

The setup command uses the internal Reservation Service and deliberately skips
its optional `reservation-public` LoadBalancer on port 8002. The shared Nginx
entry point avoids competing with Docker's port 8002. An already-created
`reservation-public` Service is not automatically deleted; do not separately
enable that listener alongside Docker on the same host port.

Docker and Kubernetes use **different database volumes**. The Kubernetes test
Job uses the internal Kubernetes URLs and database explicitly; it cannot
accidentally validate an old Docker Reservation container on localhost:8002.
Evan's and Keerthy's external load clients should use the Kubernetes frontend
prefixes on port **18081**, or run inside the namespace against Service DNS.
Host ports 8001/8002/8003 belong to the separate Docker development stack and
must not be used as evidence that Kubernetes replicas received traffic.

## Verification

```powershell
python scripts/dev.py status
python scripts/dev.py test
python scripts/dev.py station-check
```

`test` builds a Linux test image and runs a short-lived Kubernetes Job against
the deployed APIs and database. This avoids the Windows `resource` import
limitation in the existing Reservation metrics module. It includes the merged
regression, reservation, queue recovery/concurrency, smoke, setup safety, and
Station metrics checks. The Job has no retries, a five-minute deadline, and an
automatic one-hour expiry; logs remain available until then.

Integration tests require an idle synthetic dataset and no waiting/assigning
drivers at station 1. Live tests check this before starting. Use
`python scripts/check_combined.py` for full verification with disposable data.
They create/cancel bookings and create assignment history. Queue
tests intentionally modify their own test entries to simulate interrupted
assignment. Do not run live browser mutations or load experiments concurrently.
No test command clears other users' queues or resets the database.

For offline unit checks without a cluster or application database:

```powershell
python scripts/dev.py test --target docker --unit-only
```

Additional isolated infrastructure checks:

```powershell
python scripts/check_bootstrap.py
python scripts/check_station_runtime.py
```

The first uses a disposable tmpfs PostgreSQL container to test fresh startup,
repeated startup, legacy migration adoption, and refusal of partial migrations.
The second uses its own network, PostgreSQL container, synthetic data, and
ephemeral localhost port. It verifies a real in-flight Station HTTP request
completes during SIGTERM, then verifies `/health` stays 200 and `/ready` becomes
503 when that isolated database stops. Both remove only their own temporary
containers; neither stops the shared application databases.

`station-check` runs as the deployed `station_svc` identity. It verifies reads
and status updates are accepted while deleting chargers, renaming stations,
reading user emails/queues, and changing reservations are refused. Every SQL
check is rolled back and write checks target nonexistent records.

## Separate Docker profile

```powershell
python scripts/dev.py up --target docker
python scripts/dev.py test --target docker
```

Compose runs the migration service successfully **before** starting APIs.
The frontend joins the stable `chargeflow_default` network. Override
`POSTGRES_PORT`, `STATION_PORT`, `RESERVATION_PORT`, or `QUEUE_PORT` when those
host ports are occupied. Container-to-container communication always uses
port 8000 for APIs and 5432 for PostgreSQL. The Docker test runner uses those
internal addresses and the Docker database, not host port guesses.

Compose remains a trusted local-development profile using the shared database
login. The separate service roles and Station permission evidence described
above apply to Kubernetes.

## Stop and restart

```powershell
python scripts/dev.py stop
python scripts/dev.py up
# Or stop only the separate Docker stack:
python scripts/dev.py stop --target docker
```

Kubernetes stop scales the application Deployments and PostgreSQL StatefulSet
to zero and preserves PVCs, Secrets and Services. Docker stop uses `compose
down` without volume deletion. A later `up` restores the configured replicas.

## Station behavior and teammate handoff

- Liveness is `/health`; database readiness is `/ready`.
- Station allows 20 seconds for Uvicorn graceful shutdown. Kubernetes adds a
  five-second preStop delay within its 30-second termination grace.
- `/metrics` uses the Reservation schema (`total`, `window`, `routes`,
  `process`, `service`, `instance`) and excludes probe/metrics requests. Errors
  are 5xx; p50/p99 cover a rolling 15-second server-side window. CPU/network
  counters are cumulative. Client timeouts/crash losses need the load generator.
- All three APIs now expose compatible per-instance metrics. Queue uses its
  owner's connection pool and persisted assignment/retry implementation.
- New teammates should branch from the same reviewed `shagufta` baseline, run
  `up` and `test`, and keep service changes in their own branches. Existing
  Bash experiment scripts can run in the team's agreed Bash/WSL environment.
  The shared startup and tests do not depend on those host-specific tools.

If setup fails, keep the error and inspect the affected pod's logs. Database
authentication, partial migrations, and seed-ID conflicts require inspection;
rerunning setup is safe, but it does not erase conflicting data to hide errors.

## Verified baseline: November 30, 2026

The table below is historical. Current authentication, timed queue dispatch,
restricted-role checks, backup scheduling and measured recovery are indexed in
[report-readiness.md](report-readiness.md); do not treat the older test counts
or migration count as the current application state.

Tested on Windows/Python 3.12.6 with Docker Desktop's local kind cluster. The
starting revision was `8c99854`; these results cover the Station/shared-setup
changes in this baseline. They are functional checks, not load measurements.

| Check | Observed result |
| --- | --- |
| Fresh/repeated schema startup | Passed in isolated tmpfs PostgreSQL; an additional user survived repeated setup, seed counts stayed unchanged, and two migrations remained recorded once. |
| Legacy and partial migrations | Existing complete manual migrations were adopted; a partially applied migration was refused without deleting its users. |
| Kubernetes setup | All three APIs ready at two replicas each; frontend/PostgreSQL ready at one each. Images explicitly imported and versioned by source hashes. |
| Combined Kubernetes test Job | **84 passed**: merged regression, Reservation and Queue integration/recovery/concurrency, smoke, setup safety, and Station metrics checks. |
| Docker startup and combined test container | **84 passed**; existing volume retained, migrations completed before APIs started, host PostgreSQL mapped to port 5433. |
| Station database access | All 8 checks passed using the actual deployed `station_svc` identity; permitted reads/status updates accepted and unrelated operations refused. |
| Station graceful shutdown | An observed in-flight `/stations` request returned 200 during SIGTERM; container exited with code 0 in approximately 1.14 seconds in the isolated check. |
| Station database-loss readiness | Isolated database stopped: `/health` returned 200 and `/ready` returned 503. |
| Frontend through Kubernetes | Existing live browser test passed: real API dashboard counts, confirmed reservation, queue join/status/leave; the test booking was cancelled. |

At that historical baseline, there were no changes inside `reservation-service/` or `queue-service/`.
The only edit to an existing owner helper was the shared Queue role script's
base64 decode flag for the supported GNU Bash/WSL environment. Later merges add
Queue metrics/pooling, Reservation experiments, and backup/restore scripts.
See the current architecture/runbook and `results/shared-checks/` for subsequent
verification. Historical functional checks are not load/restore measurements.
