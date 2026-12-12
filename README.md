# ChargeFlow

Distributed EV charging reservation and queue system for CS 218 at San José State University.

Drivers can create an account, check charger availability for a selected time, reserve a charger, cancel a booking, and join or leave a station queue. Queue Service selects the next eligible driver; Reservation Service selects the charger and prevents overlapping confirmed bookings.

## Access the project

Repository: https://github.com/ShaguftaKhan703/ChargeFlow

Use the **`shagufta` branch** for the combined application described below. The application runs locally: `127.0.0.1` refers to the computer where you start it. A GitHub account with repository access is separate from an account inside ChargeFlow.

### 1. Prerequisites

- Git and Python **3.12 or newer**, available in your terminal.
- Docker Desktop running **Linux containers**.
- For the Kubernetes setup: enable Docker Desktop Kubernetes with the **kind provisioner**, and make sure `kubectl` is available. The setup script uses the `docker-desktop` context and imports images into Docker-backed kind nodes.
- Internet access for the first image build and dependency downloads inside containers.

The startup script uses Python's standard library; you do not need to activate a virtual environment or install backend packages on your computer to start the application.

### 2. Clone the application

```powershell
git clone --branch shagufta https://github.com/ShaguftaKhan703/ChargeFlow.git
cd ChargeFlow
```

Run the remaining commands from this repository directory. If the repository is private, authenticate with a GitHub account that has access.

### 3. Start frontend and backend together

With Docker Desktop and its Kubernetes cluster ready:

```powershell
python scripts/dev.py up
```

This builds the frontend and all three APIs, prepares PostgreSQL, applies migrations, verifies the sample data, creates runtime service credentials, and waits for the deployments. The first startup can take several minutes. Normal setup runs two replicas of each API, one frontend and one PostgreSQL primary.

On a fresh clone, setup generates an ignored `.env` automatically. If you already copied `.env.example`, replace its `DB_PASSWORD=change_me` value with a private password before starting. Existing records and Kubernetes Secrets are preserved; a changed `.env` password alone does not change an initialized database password.

### 4. Open ChargeFlow

**Frontend: http://127.0.0.1:18081**

Open this address after startup finishes. The frontend routes requests to the backend services. Opening `frontend/index.html` directly does not provide a working API connection.

## Sign up and log in

1. Open the frontend and choose **Create account**.
2. Enter your full name, a new email address, and a password of **12-128 characters**; confirm the password.
3. Successful signup signs you in. Use the same email and password for later logins.

There is no shared default login password. Seed drivers 1-20 are synthetic test identities without default login passwords; use a new email for your own account.

For an optional two-driver demonstration, create local demo accounts:

```powershell
python scripts/create_demo_accounts.py
```

The helper prompts privately for a password and prepares `shagufta.demo@example.com` and `driver.demo@example.com`. It prints the account emails, not the password. Existing account passwords are never overwritten. Sign in with the password you supplied when creating those accounts.

## Try the application

1. Select a station and a future start/end time, up to eight hours apart. Availability reflects that selected window.
2. Reserve a free charger. Find the booking and its assigned charger in **My reservations**.
3. Use **Cancel reservation** to release the window, or **Finish charging** during a current booking.
4. To observe a driver waiting, first reserve all chargers at one station for the same window, using additional driver accounts as needed. In another browser profile or private window, create a different driver account and join that station's queue for the occupied window.
5. Cancel one of those bookings to free a compatible slot. The background dispatcher checks waiting requests every five seconds between passes; follow the assignment status and the waiting driver's reservations. Actual handoff time depends on service availability and request compatibility.
6. A waiting driver can update the requested time or leave the queue. A confirmed booking prevents that driver from joining the same station's queue for an overlapping window.

Equipment status and time-window availability are separate. A future reservation does not mark the charger occupied all day. A waiting request requires a compatible free window; queue membership alone does not guarantee immediate assignment.

## Check that services are running

```powershell
python scripts/dev.py status
```

After startup, expect the three API deployments to show **2/2 ready**, frontend **1/1**, and PostgreSQL **1/1**.

These addresses can also be opened in a browser:

| Check | Kubernetes address |
| --- | --- |
| Frontend health | http://127.0.0.1:18081/healthz |
| Station readiness | http://127.0.0.1:18081/api/station/ready |
| Reservation readiness | http://127.0.0.1:18081/api/reservation/ready |
| Queue readiness | http://127.0.0.1:18081/api/queue/ready |
| Station list | http://127.0.0.1:18081/api/station/stations |

Each readiness endpoint should return HTTP 200 when its database connection is working. Frontend health alone does not establish backend readiness. Private booking and queue operations require a signed-in session or the internal service credential; an anonymous HTTP 401 on those operations is expected.

### Optional API exploration

For Reservation's interactive Swagger UI, run this in another terminal and leave it open:

```powershell
kubectl --context docker-desktop -n chargeflow port-forward service/reservation-service 18002:8000
```

Open **http://127.0.0.1:18002/docs**. Station and Queue can be inspected in separate terminals using `service/station-service 18001:8000` and `service/queue-service 18003:8000`, then opening `/docs` on the corresponding local port. Swagger lists the API contract; private operations still require authentication. Use the frontend for the driver workflow.

### Optional backend verification

To run the backend tests on a disposable Docker database:

```powershell
python scripts/check_combined.py
```

The helper builds its test environment and removes its own temporary resources afterward. It preserves the application databases. It requires Docker Desktop, but does not require installing Python test packages on the host.

## Stop and restart

Stop the Kubernetes application while retaining its data:

```powershell
python scripts/dev.py stop
```

Restart with:

```powershell
python scripts/dev.py up
```

## Alternative: Docker Compose without Kubernetes

With Git, Python 3.12+ and Docker Desktop running Linux containers:

```powershell
python scripts/dev.py up --target docker
```

**Compose frontend: http://127.0.0.1:18080**

The helper starts both the backend stack and the separate frontend Compose configuration. Running only `docker compose up` starts the backend stack, not the complete frontend setup.

| Service | Compose Swagger UI |
| --- | --- |
| Station | http://127.0.0.1:8001/docs |
| Reservation | http://127.0.0.1:8002/docs |
| Queue | http://127.0.0.1:8003/docs |

Use **Create account** on port 18080. For optional demo accounts on this environment, run `python scripts/create_demo_accounts.py --url http://127.0.0.1:18080`.

```powershell
python scripts/dev.py status --target docker
python scripts/dev.py stop --target docker
```

Kubernetes (18081) and Compose (18080) use **separate databases**. Accounts, reservations and queue entries created in one environment do not appear in the other. Choose one environment for your demonstration.

## Troubleshooting access

| Symptom | Check or action |
| --- | --- |
| `python`, `docker` or `kubectl` is not recognized | Install the prerequisite and reopen the terminal so it is on PATH. |
| Kubernetes startup cannot find Docker-backed nodes | Confirm Docker Desktop Kubernetes uses the kind provisioner and the `docker-desktop` context exists. |
| Frontend does not open | Wait for startup to finish, run `python scripts/dev.py status`, and use port 18081 for Kubernetes or 18080 for Compose. |
| Kubernetes pods are ready but port 18081 is unreachable | Run `kubectl --context docker-desktop -n chargeflow port-forward service/chargeflow-frontend 18081:80` in a separate terminal and keep it open. |
| UI loads but backend requests fail | Open each readiness URL above and inspect the corresponding service logs. |
| Existing `.env` contains `change_me` | Set a private DB password before first initialization, then rerun the setup helper. |
| Email is already registered | Log in with that account's password or sign up with a new email. Password reset is not implemented. |
| Account or booking seems missing | Check whether you are using the Kubernetes or Compose port, and confirm the signed-in email. |
| Frontend appears outdated | Refresh with **Ctrl+F5** after restarting the updated application. |

Example Kubernetes log command:

```powershell
kubectl --context docker-desktop -n chargeflow logs deployment/reservation-service --tail=50
```

## Team

| Member | Primary responsibility |
| --- | --- |
| Shagufta Khan | Station Service, frontend, shared setup and integration |
| Evan Kandell | Reservation Service and booking integrity |
| Keerthy Pillalamarri | Queue Service and load/reliability tooling |
