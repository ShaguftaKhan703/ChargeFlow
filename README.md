# ChargeFlow ⚡

### Distributed EV Charging Queue and Reservation System

ChargeFlow is a cloud computing project developed for **CS 218 at San José State University**.

The system allows EV drivers to find charging stations, check charger availability, reserve chargers, and join waiting queues.

The project focuses on **microservices, scalability, fault tolerance, and data consistency**.

## Technologies Used

- **Backend:** Python, FastAPI
- **Database:** PostgreSQL
- **Containerization:** Docker, Docker Compose
- **Communication:** REST APIs (HTTP)
- **Testing:** Pytest, browser checks, Swagger UI, Locust
- **Version Control:** GitHub

## Project Structure

```text
ChargeFlow/
├── station-service/
├── reservation-service/
├── queue-service/
├── frontend/                 # HTML/CSS/JS, Nginx, Docker, browser checks
├── kubernetes/frontend/      # Frontend Deployment and Service only
├── database/
│   ├── init.sql
│   └── seed.sql
├── tests/
├── docker-compose.yml
├── .env.example
└── README.md
```

Each service has its own `main.py`, `requirements.txt`, and `Dockerfile`.

## October 29 Design Review

For the current merged deployment, see the [current architecture](docs/architecture-current.md),
[demo runbook](docs/demo-runbook.md), [security evidence](docs/security-current.md),
[recorded experiments](docs/experiments.md), and [SLO](SLO.md).
The [cost and tenancy notes](docs/cost-and-tenancy.md) distinguish measured local
resources from an illustrative cloud pricing comparison.

See [the design review](docs/design-review-oct-29.md) for the architecture diagram, technology tradeoffs, instance counts, data ownership, complete API contracts, timeout/retry rules, consistency guarantees, failure recovery, scaling plan, proposed SLO, security boundaries, and numerical failure predictions.

The October review is historical. Current replica counts, keyed retries,
metrics and measured December experiments are described in the links above.
Use `python scripts/check_combined.py` for full backend verification with a
disposable database when existing demo records must be preserved.

## How to Run the Project

For the merged team's reproducible Kubernetes baseline, use:

```powershell
python scripts/dev.py up
python scripts/dev.py test
```

Open **http://127.0.0.1:18081**. See [shared local setup](docs/local-setup.md)
for prerequisites, migration/seed verification, service credentials, Linux
tests, image loading, Station checks, and separate Docker development commands.
The commands below describe the Docker profile; it uses a separate database.

**1. Install prerequisites**

Install Docker Desktop and Git. Make sure Docker Desktop is running.

**2. Clone the repository**

```bash
git clone https://github.com/ShaguftaKhan703/ChargeFlow.git
cd ChargeFlow
```

**3. Configure the database password**

Copy `.env.example` to `.env`:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Edit `.env` and set:

```dotenv
DB_PASSWORD=your_local_password
```

**4. Start the application**

```bash
docker compose up -d --build --wait
```

**5. Verify the containers**

```bash
docker compose ps
```

## API Endpoints

| Service             | URL                        |
| ------------------- | -------------------------- |
| Station Service     | http://localhost:8001/docs |
| Reservation Service | http://localhost:8002/docs |
| Queue Service       | http://localhost:8003/docs |

## Current Progress

- Docker Compose and PostgreSQL setup completed.
- Station Service connected to PostgreSQL.
- Station listing and charger status updates working.
- Queue Service communicates with Station Service.
- Reservation Service implemented: create, view, list, cancel, and complete reservations. Double booking is prevented by a PostgreSQL exclusion constraint.
- Queue join, view, leave, assignment IDs, and interrupted-assignment recovery are merged; run the combined Linux checks before experiments.
- Services expose `/health` for liveness and `/ready` for database connectivity; Compose uses readiness checks.
- Station status updates accept `available`, `charging`, and `offline`; time reservations belong to Reservation Service.
- Shared setup applies missing migrations once, checks seed identities, and preserves existing records.
- Station exposes per-instance `/metrics`; Kubernetes uses its own restricted database role and `/ready` readiness probe.

### Reservation Service API (http://localhost:8002/docs)

| Endpoint                          | Purpose                                                                                                                                                                                                              |
| --------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `POST /reservations`              | Create a reservation. Send `user_id`, `start_time`, `end_time` (with timezone), and either `charger_id` or `station_id` (the service picks a free charger). Returns 201, or 409 if no charger is free for that time. |
| `GET /reservations`               | List reservations; filter with `user_id`, `charger_id`, `status`.                                                                                                                                                    |
| `GET /reservations/{id}`          | View one reservation.                                                                                                                                                                                                |
| `DELETE /reservations/{id}`       | Cancel (safe to repeat).                                                                                                                                                                                             |
| `PATCH /reservations/{id}/status` | Mark a reservation `completed`.                                                                                                                                                                                      |

With the Docker profile running, run backend checks in Linux containers:

```powershell
python scripts/dev.py test --target docker --unit-only
python scripts/dev.py test --target docker
```

The first command uses simulated dependencies inside a Linux test container; it does not require an application database. The second checks the running Docker stack, including queue concurrency/recovery, and creates/cancels synthetic records. The smoke test expects station 1's queue to be empty. For Kubernetes, use `python scripts/dev.py test` without `--target docker`. These are functional checks, not performance measurements.

**Note:** seed data includes sample users. Existing volumes are not automatically updated. Inspect the database and back up needed data before applying schema or seed changes; ordinary startup does not require deleting the volume.

For an older **demo** database that has stations/chargers but is missing users, inspect IDs 1–20 and then add the missing synthetic users without resetting the volume:

```powershell
Get-Content -Raw database/backfill-demo-users.sql | docker compose exec -T postgres psql -U chargeflow -d chargeflow -v ON_ERROR_STOP=1 -f -
```

The script preserves existing user IDs. Tests assume IDs 1–20 are demo drivers; use separate demo data if those IDs belong to real users.

## Team Responsibilities

| Team Member  | Primary Responsibility | Additional Responsibilities                                                                  |
| ------------ | ---------------------- | -------------------------------------------------------------------------------------------- |
| **Evan**     | Reservation Service    | Reservation APIs, database transactions, double-booking prevention, and data consistency     |
| **Shagufta** | Station Service        | Station and charger APIs, Docker Compose, PostgreSQL configuration, and service integration  |
| **Keerthy**  | Queue Service          | Queue management APIs, service-to-service communication, HTTP retries, and queue consistency |

### Shared Responsibilities

All team members will collaborate on:

- Docker/PostgreSQL infrastructure and deployment
- Service integration and API testing
- Load testing, monitoring, and performance evaluation
- Redundancy, scalability, and failure recovery
- Security and design documentation
- GitHub contributions and final demonstration

**Note:** Each member is responsible for developing, testing, and maintaining their assigned microservice while collaborating on the overall distributed-system architecture.

## Useful Commands

```bash
docker compose up -d --build
docker compose ps
docker compose logs
docker compose down
```

`docker compose down` stops the application without deleting the database volume.

**Note:** On a fresh database, Compose automatically runs the mounted `init.sql` and `seed.sql`. These scripts do not rerun for an existing database volume.

## Project Goal

Build a distributed EV charging system that supports reliable reservations, prevents double booking, survives service failures, and scales under increased load.

## Minimal Frontend

The `frontend` branch adds a responsive, buildless HTML/CSS/vanilla JavaScript interface, served by Nginx. It shows real station/charger totals and statuses, creates reservations through Reservation Service, and supports queue join, position lookup, and leave. No browser code connects to PostgreSQL or contains database credentials. Existing backend code, backend tests, and Kubernetes configurations are unchanged by the frontend work.

```text
frontend/
├── index.html
├── style.css
├── app.js
├── nginx.conf
├── Dockerfile
├── entrypoint.sh                    # Detect Docker/Kubernetes DNS resolver
├── compose.yaml                     # Optional frontend-only Compose project
├── load-image-docker-desktop.py      # Explicit node image import (Python stdlib)
└── tests/
    ├── requirements.txt             # Development tools only
    └── test_browser.py
kubernetes/frontend/
├── frontend-deployment.yaml
└── frontend-service.yaml
```

### Run the frontend locally with Docker

From the repository root, with Docker Desktop running and `.env` already configured for the backend:

```powershell
git switch frontend
docker compose up -d --wait
docker compose -f frontend/compose.yaml up -d --build --wait
```

Open **http://localhost:18080**. Port 18080 avoids a Windows-reserved port range on the development machine. The optional UI project joins the existing `chargeflow_default` network and does not modify/recreate the backend services. If your backend uses a different Compose project name, set `$env:CHARGEFLOW_NETWORK='your-project_default'` before starting the UI.

Stop only the frontend with `docker compose -f frontend/compose.yaml down`. The backend and database volume are unaffected. A static file server or opening `index.html` directly cannot proxy the API; use Nginx.

### Browser-to-backend API routing

| Relative browser prefix | Nginx destination by default | Existing backend operations used |
| --- | --- | --- |
| `/api/station/` | `station-service:8000` | `GET /stations`, `GET /stations/{id}/chargers` |
| `/api/reservation/` | `reservation-service:8000` | `POST /reservations` |
| `/api/queue/` | `queue-service:8000` | `GET /queues/{id}`, `POST /queues/{id}/join`, `DELETE /queues/{id}/leave?user_id=…` |

Nginx removes only the service prefix and preserves the method, JSON body, and query string. Upstream host/port settings are server-side environment variables (`STATION_UPSTREAM`, `RESERVATION_UPSTREAM`, `QUEUE_UPSTREAM`); the browser always uses relative paths. The entrypoint reads `/etc/resolv.conf` so the same image works with Docker and Kubernetes DNS. Service names are resolved on requests, so a missing backend does not prevent frontend startup. `/healthz` checks Nginx itself, independently of backend health.

The browser uses a 20-second request timeout; Nginx uses a 2-second upstream connection timeout and a 15-second read timeout. Neither automatically retries mutations. Timeouts are not proof that a write failed: check the backend outcome before submitting again. Backend 4xx details are displayed; unavailable services show errors, never simulated success. Nginx adds a same-origin content policy, disables API caching, and includes no cross-origin CORS dependency.

### Deploy the frontend to local Kubernetes

The manifests target the existing `chargeflow` namespace and use `chargeflow-frontend:v1` with `imagePullPolicy: Never`. The frontend has one replica, HTTP readiness/liveness probes, requests of 25m CPU / 16Mi RAM, and limits of 250m CPU / 64Mi RAM. It serves on container port 8080 behind a ClusterIP Service on port 80. No cloud services or backend configuration changes are required.

Build the image first:

```powershell
docker build -t chargeflow-frontend:v1 ./frontend
kubectl --context docker-desktop get nodes
```

**Docker Desktop with the kind provisioner (the current development setup):** explicitly import the image into every node's `k8s.io` containerd store, then deploy. This does not assume Docker Engine images are automatically visible to Kubernetes.

```powershell
python frontend/load-image-docker-desktop.py
kubectl --context docker-desktop apply -f kubernetes/namespace.yaml
kubectl --context docker-desktop apply -f kubernetes/frontend/
kubectl --context docker-desktop -n chargeflow rollout status deployment/chargeflow-frontend --timeout=90s
kubectl --context docker-desktop -n chargeflow get pods -l app=chargeflow-frontend
kubectl --context docker-desktop -n chargeflow port-forward service/chargeflow-frontend 18081:80 --address 127.0.0.1
```

Keep port-forward running and open **http://localhost:18081**. The Python standard-library helper exports a temporary image archive, streams its bytes directly into each Docker-backed node's `ctr images import` command, verifies the image name, and removes its temporary file. It avoids Windows text-pipeline corruption and does not need PowerShell script execution enabled. It fails clearly if that node layout is unavailable; it does not reset the cluster or change its runtime settings.

**Other local clusters:** load the image with the cluster's own supported mechanism, then use that context for the same apply/rollout/port-forward commands. For a cluster created with the kind CLI, use `kind load docker-image chargeflow-frontend:v1 --name YOUR_CLUSTER_NAME`; for minikube use `minikube image load chargeflow-frontend:v1 -p YOUR_PROFILE`. Do not run the Docker Desktop helper against unrelated clusters. See the [kind image-loading documentation](https://kind.sigs.k8s.io/docs/user/quick-start/#loading-an-image-into-your-cluster).

For a multi-node cluster, load the image on **every** schedulable node. `ErrImageNeverPull` means the image/tag is missing from the selected node: import it there before retrying. For changes after v1, use a new version tag, update the frontend Deployment's image, load that version on the nodes (for example, `python frontend/load-image-docker-desktop.py --image chargeflow-frontend:v2`), and apply the frontend manifests. Avoid reusing a cached tag.

Full functionality requires Kubernetes Services named `station-service`, `reservation-service`, and `queue-service` listening on port 8000 in `chargeflow`, with their database/schema configured. The frontend manifest uses fully qualified names such as `station-service.chargeflow.svc.cluster.local:8000` for Nginx DNS resolution. If your teammates use different names/ports or your cluster uses a different DNS domain, change only the upstream environment values in the **frontend** Deployment. All three backend manifests are now merged; `python scripts/dev.py up` prepares and deploys the combined system. Docker and Kubernetes run separate database instances; their records may differ.

### Frontend verification

Runtime code has no npm or Python dependencies. Optional development-only browser checks use pytest and Playwright with an installed Chrome browser (`BROWSER_CHANNEL=msedge` can select Edge):

```powershell
.\.venv\Scripts\python.exe -m pip install -r frontend/tests/requirements.txt
# Fixture-based UI checks. Start the Nginx frontend first.
.\.venv\Scripts\python.exe -m pytest frontend/tests/test_browser.py -q -p no:cacheprovider
# Also exercise the real backend through the browser, using synthetic user 20.
# Requires seed data and an empty station 1 queue. Creates/cancels one booking
# and joins/leaves one queue; do not run concurrently with other seed-data demos.
$env:CHARGEFLOW_LIVE_UI='1'
.\.venv\Scripts\python.exe -m pytest frontend/tests/test_browser.py -q -p no:cacheprovider
Remove-Item Env:CHARGEFLOW_LIVE_UI
# Existing backend checks, run separately from live browser mutations:
python scripts/dev.py test --target docker
```

`FRONTEND_URL` overrides the browser test URL. The fixture-based tests explicitly intercept APIs to check loading/results/errors and do not represent live integration. The opt-in live test makes real requests through Nginx and compares dashboard values with actual API responses; it also leaves desktop/mobile screenshots in the system temp directory under `chargeflow-frontend-qa`. Cancelled booking and queue history remain in the demo database.

With the Kubernetes port-forward running in another terminal, run the separate, read-only deployment check:

```powershell
$env:KUBERNETES_FRONTEND_URL='http://127.0.0.1:18081'
.\.venv\Scripts\python.exe -m pytest frontend/tests/test_browser.py -k kubernetes -q -p no:cacheprovider
Remove-Item Env:KUBERNETES_FRONTEND_URL
```

Verification on November 29, 2026:

| Check | Observed result |
| --- | --- |
| JavaScript syntax, Compose config, Nginx config | Passed. |
| UI/browser checks with the real Docker integration enabled | 12 passed. Covers desktop, 390px and 320px layouts, API errors, partial/empty data, reservation confirmation/conflict, and queue operations. |
| Visual inspection | Desktop and mobile screenshots reviewed using real backend data. |
| Existing backend regression / live integration checks | 59 regression checks and 7 live integration tests passed. |
| Kubernetes image availability | Explicitly imported and verified `docker.io/library/chargeflow-frontend:v1` in the node's `k8s.io` image store. |
| Kubernetes Deployment and browser check | Frontend pod ready; real Station proxy and missing-service handling verified. Reservation and Queue were not deployed in that cluster; full successful write flows were tested against Docker instead. |

These are functional checks, not load or failure-injection measurements. Backend source, existing tests, and existing Kubernetes/Compose configuration files were unchanged.

### Frontend limitations

- User IDs must already exist. There is no authentication, registration, map, geolocation, or automatic station distance sorting. Keep this prototype local; entering an ID is not authentication.
- Dashboard figures show current equipment status, not time-window availability. Reservation Service remains authoritative for bookings. Future reservations do not change the displayed current status.
- Data refresh is manual. A partial charger fetch displays unknown totals rather than an incorrect zero or partial total.
- Queue status shows current waiting entries only. The backend exposes no user-specific assigned/cancelled history endpoint. Joining a queue does not create a booking, and this frontend does not call assignment or choose chargers for queued drivers.
- The existing queue concurrency/recovery limitations remain unchanged. No backend ownership, consistency, schema, load-test, or redundancy behavior is altered by this UI.
- Kubernetes probes check Nginx, so the page stays usable for diagnostics when a backend is down. Healthy frontend probes do not imply all backend features are available.
