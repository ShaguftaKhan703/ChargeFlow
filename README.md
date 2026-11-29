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
- **Testing:** Swagger UI, Locust (planned)
- **Version Control:** GitHub

## Project Structure

```text
ChargeFlow/
├── station-service/
├── reservation-service/
├── queue-service/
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

See [the design review](docs/design-review-oct-29.md) for the architecture diagram, technology tradeoffs, instance counts, data ownership, complete API contracts, timeout/retry rules, consistency guarantees, failure recovery, scaling plan, proposed SLO, security boundaries, and numerical failure predictions.

This follow-up document distinguishes implemented behavior from plans and unmeasured targets. Local verification passed 59 regression checks and 7 live integration tests, with all four containers healthy. Failure injection, scaling demonstrations, and performance measurements are December deliverables. These changes still need to be committed/pushed, and the professor's GitHub access must be verified before submission.

## How to Run the Project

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
Copy-Item .env.example .env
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
- Queue join, view, leave, and assignment through Reservation are implemented; concurrent/crash-safe assignment remains a documented follow-up.
- Services expose `/health` for liveness and `/ready` for database connectivity; Compose uses readiness checks.
- Station status updates accept `available`, `charging`, and `offline`; time reservations belong to Reservation Service.

### Reservation Service API (http://localhost:8002/docs)

| Endpoint                          | Purpose                                                                                                                                                                                                              |
| --------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `POST /reservations`              | Create a reservation. Send `user_id`, `start_time`, `end_time` (with timezone), and either `charger_id` or `station_id` (the service picks a free charger). Returns 201, or 409 if no charger is free for that time. |
| `GET /reservations`               | List reservations; filter with `user_id`, `charger_id`, `status`.                                                                                                                                                    |
| `GET /reservations/{id}`          | View one reservation.                                                                                                                                                                                                |
| `DELETE /reservations/{id}`       | Cancel (safe to repeat).                                                                                                                                                                                             |
| `PATCH /reservations/{id}/status` | Mark a reservation `completed`.                                                                                                                                                                                      |

Set up the test environment in PowerShell, then run the regression and integration checks:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r reservation-service/requirements.txt pytest
.\.venv\Scripts\python.exe -m pytest tests/test_design_contracts.py -v
.\.venv\Scripts\python.exe -m pytest tests/test_smoke.py tests/test_reservations.py -v
```

The first test command runs without Docker using simulated dependency responses. The second requires the running stack and synthetic seed data, and creates/cancels records. The smoke test expects station 1's queue to be empty. These are functional checks, not performance measurements.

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
