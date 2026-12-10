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

For the final report, start with the [evidence index and limitations](docs/report-readiness.md).
It separates the saved demo-preparation measurements from later functional,
security and complete store-loss recovery validation.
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

## Frontend and booking management

The responsive HTML/CSS/JavaScript frontend is served by Nginx. Log in or create an account, then choose a station and charging window to see availability, reserve a charger, manage bookings, or follow a waiting request. Equipment status and booking availability are shown separately: a future booking blocks its overlapping time window without marking a charger occupied all day.

### Start the complete local system

With Docker Desktop and its Kubernetes cluster running, from the repository root:

~~~powershell
python scripts/dev.py up
~~~

Open **http://127.0.0.1:18081**. This applies additive database migrations and service grants, builds current images, and deploys the combined backend and frontend. It preserves existing application records. Use **Ctrl+F5** after a frontend update.

Kubernetes setup also installs five-minute PostgreSQL backups on a separate
backup PVC. See [backup policy and measured recovery](BACKUP_RESTORE.md) for
the loss window, copy timing, retention and same-host limitations.

For the separate Docker Compose environment:

~~~powershell
python scripts/dev.py up --target docker
~~~

Open **http://127.0.0.1:18080**. Docker and Kubernetes use separate databases; bookings made in one will not appear in the other. Opening index.html directly cannot proxy the APIs.

### Login and signup

The account screen supports full name/email/password signup, password confirmation, email/password login, session restoration after reload, and logout. Signup requires a password of 12–128 characters. A successful signup signs you in immediately. Users can only create, view, cancel or complete their own bookings and manage their own queue entries; both APIs enforce this independently of the interface. The per-driver leave button is enabled for the signed-in driver's waiting entry.

To create the two explicit **local demo accounts**, after starting the system:

~~~powershell
python scripts/create_demo_accounts.py
# For the separate Compose environment:
python scripts/create_demo_accounts.py --url http://127.0.0.1:18080
~~~

| Name | Email |
| --- | --- |
| Shagufta Demo | shagufta.demo@example.com |
| Demo Driver | driver.demo@example.com |

The helper asks for a password privately (or reads CHARGEFLOW_DEMO_PASSWORD
from the process environment) and never prints it. It has no hardcoded account
password. Existing demo passwords are unchanged; this is not a password reset.
Do not include credentials in the report or its screenshots.

These accounts are created only when you run that local helper. It never overwrites an existing password. Alternatively, choose **Create account** and use your own name, a new email and a password. Legacy seed drivers 1–20 keep their existing IDs and data but have no default login password; signup cannot claim one of their registered emails.

Reservation Service owns users, salted PBKDF2-HMAC-SHA256 password hashes (600,000 iterations), login throttles and revocable eight-hour PostgreSQL sessions. Cookies are HttpOnly and SameSite=Strict; session tokens are stored as SHA-256 hashes in PostgreSQL. Passwords and session tokens are not stored in browser localStorage. Mutations require the same-origin custom request header; cross-origin CORS is not enabled. See the [OWASP password storage guidance](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html) and [custom-header CSRF guidance](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html).

Queue validates browser sessions through Reservation's /auth/me and never reads password hashes. Its background assignment calls use a separate random SERVICE_API_KEY. Equipment status changes also require this service credential; ordinary driver accounts cannot perform maintenance changes. The setup helper generates that key in the ignored .env and creates service-auth-secret for Kubernetes. Workload scripts read the key from the environment or .env; it is never embedded in the frontend. Without a valid session or service key, private booking/queue APIs return 401. Health/readiness and station/booking availability remain readable for diagnostics.

Local HTTP uses cookies without Secure so localhost works. For HTTPS hosting, set AUTH_COOKIE_SECURE=true on Reservation Service. Password reset, email verification and administrator account management are not implemented.

### Booking and waiting-list behavior

- Log in with your email and password, or choose **Create account**. Bookings and queue actions use your signed-in identity.
- Choose start/end times in your device timezone, up to eight hours apart. Station cards and charger selectors show availability for that exact window. Each charger expands into free/booked intervals for the next 48 hours and offers the next matching free window when one exists.
- Confirm a booking, then use **My reservations** to see its ID, station, charger, dates and status. Filter upcoming, all, cancelled or completed records; load more records when needed. Upcoming totals come from Reservation Service.
- **Cancel reservation** asks for confirmation and releases the time window. **Finish charging** is available during a current booking.
- Join a station waiting list with the selected time. Follow your position, requested window, assignment progress and recent history; update your requested time or leave while waiting.
- A confirmed reservation blocks joining or updating the same station's queue for any overlapping time. For example, a 2–3 PM booking blocks a 2:30–3:30 PM request; a request starting exactly at 3 PM is allowed. Cancelled/completed bookings do not block joining. The rule is enforced by the APIs as well as the button state, regardless of the reservation-list filter.
- Queue asks Reservation Service to verify eligibility and refuses the write if it cannot verify it. Booking inserts and queue writes share a user/station transaction lock to avoid missing a concurrently committed booking. Automatic assignments also reject an existing overlapping booking for that driver. If a waiting driver subsequently makes a matching booking, the dispatcher retires the redundant waiting request and preserves its cancellation reason in history.
- Queue Service runs a background dispatcher on each API replica. It checks durable requests every five seconds between passes, including after browsers close. Queue selects the earliest eligible request; Reservation selects the charger and creates the booking with the persisted assignment ID. PostgreSQL still prevents overlapping confirmed reservations.
- Requests for different windows can advance when an earlier request has no compatible charger. For an already-started window, assignment starts when processed and retains the requested end time; requests expire when that end passes.
- Cancelling or finishing a booking makes the released time available to compatible requests. The next queue pass attempts assignment; the page refreshes every five seconds while visible and not editing. This is polling, not a fixed assignment latency guarantee.
- Waiting entries without times are preserved and never given an invented window. Their authenticated owner can choose a time and click **Update requested time**. Legacy seed identities remain available to trusted service test tools.

### API routing and ownership

| Browser prefix | Operations used |
| --- | --- |
| /api/station/ | GET /stations |
| /api/reservation/auth/ | POST /signup; POST /login; GET /me; POST /logout |
| /api/reservation/queue-eligibility | GET with user_id, station_id, start_time, end_time; available only for the signed-in user or trusted service clients |
| /api/reservation/ | GET /users/{id}; GET /availability?start_time=…&end_time=…; GET/POST /reservations; GET/DELETE /reservations/{id}; PATCH /reservations/{id}/status |
| /api/queue/ | GET /queue-summary; GET /queues/{station}; GET /queues/{station}/history?user_id=…; POST /queues/{station}/join; PATCH /queues/{station}/request; DELETE /queues/{station}/leave?user_id=… |

Nginx proxies relative same-origin paths to the three internal services; the browser has no database access or credentials. Reservation owns user/profile reads and all charger assignments. Queue stores requested windows and assignment progress, and creates bookings only through Reservation's idempotent HTTP API. The browser never calls the assignment endpoint.

The browser uses a 20-second timeout; Nginx uses a two-second connection timeout and 15-second read timeout. Neither automatically replays mutations. Booking retries reuse an Idempotency-Key for an unchanged pending request. An uncertain response tells the driver to check the outcome. Unavailable APIs show unknown state rather than invented availability or success.

Migration 004 adds queue request/attempt fields and the expired state. Migration 005 adds nullable password hashes, case-insensitive email uniqueness, sessions and login throttles. Existing records remain intact. Reservation's database role owns account creation and authentication tables; Queue can read user IDs/names but cannot read password hashes or sessions. Automatic dispatch is enabled in the supplied Docker and Kubernetes configurations via QUEUE_AUTO_ASSIGN=true; QUEUE_DISPATCH_SECONDS defaults to 5. Standalone launches must configure a shared SERVICE_API_KEY and enable dispatch explicitly.

### Verification

Install optional development browser tools in your virtual environment:

~~~powershell
.\.venv\Scripts\python.exe -m pip install -r frontend/tests/requirements.txt
~~~

Fixture browser checks start their own static server and intercept APIs:

~~~powershell
.\.venv\Scripts\python.exe -m pytest frontend/tests/test_browser.py -q -p no:cacheprovider
~~~

For the complete backend and real-browser flow on disposable data:

~~~powershell
.\.venv\Scripts\python.exe scripts/check_combined.py --browser
~~~

The combined helper builds a private Docker network, fresh temporary PostgreSQL and current APIs/frontend. It exercises booking availability, cancellation, ordered handoff, and a waiting driver whose browser closes before assignment. It then removes only its own containers/network. Existing Docker/Kubernetes demo stores are not used. Desktop/mobile screenshots are written to results/shared-checks/frontend-v2. Browser checks use installed Chrome; BROWSER_CHANNEL=msedge selects Edge.

Add `--recovery --evidence-dir results/shared-checks/NEW_UNIQUE_DIRECTORY` to
measure complete disposable-store loss/restore, acknowledged data loss,
service-role isolation and an in-flight Queue write during SIGTERM. Dumps
remain under ignored backups/; counts/digests/timings and test output are saved
as report evidence. APIs in this checker now use distinct restricted DB roles.

### Prototype limits

Map/distance search, payments and station opening-hour calendars are not implemented. Displayed time availability reflects equipment and confirmed bookings; no opening hours are invented. Equipment marked offline/reserved is not bookable; charging equipment is unavailable for an immediate start. A future booking does not guarantee physical equipment recovery.

Updates use polling. A failed service or pending assignment can delay handoff; durable assignment IDs are retained on uncertain failures. Nginx health checks show that the UI server is alive and do not guarantee backend availability. These functional checks do not establish the project's performance SLO.
