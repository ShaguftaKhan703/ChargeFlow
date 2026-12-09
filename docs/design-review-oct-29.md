# ChargeFlow: October 29 design review

This document describes the current prototype and the design decisions for the October 29 milestone. It was prepared during follow-up work after the review; it is not evidence of what was implemented or presented on October 29. Targets and failure predictions below are proposals, not measured results.

## Milestone scope

October requires a basic demonstration of three communicating services, an architecture, API contracts, ownership and consistency rules, failure and scaling plans, an SLO, a security analysis, and a numerical failure hypothesis. December adds failure injection, scaling demonstrations, and measured performance. A local live run passed during this follow-up (see evidence below). The changes still need to be published and the professor's repository access verified before submission.

## Architecture and instance counts

```mermaid
flowchart LR
    Client["Local driver / Swagger client"]
    subgraph Host["Demo host: localhost access boundary"]
        subgraph Network["Private Docker Compose network"]
            Station["Station Service: 1 instance"]
            Reservation["Reservation Service: 1 instance"]
            Queue["Queue Service: 1 instance"]
            DB[("PostgreSQL: 1 instance")]
        end
        Volume[("postgres_data volume")]
    end
    Client -->|"HTTP JSON :8001"| Station
    Client -->|"HTTP JSON :8002"| Reservation
    Client -->|"HTTP JSON :8003"| Queue
    Queue -->|"GET stations / chargers"| Station
    Queue -->|"POST reservation with station_id"| Reservation
    Reservation -->|"GET station chargers"| Station
    Station -->|"SQL: station / charger data"| DB
    Reservation -->|"SQL: reservation data"| DB
    Queue -->|"SQL: queue data; reference reads"| DB
    DB --> Volume
```

The default deployment has four containers: one instance of each API and one PostgreSQL instance. Each API runs one Uvicorn process on container port 8000. The host exposes them on localhost ports 8001, 8002, and 8003; PostgreSQL is on localhost port 5432. Docker DNS resolves service names internally. There is currently no load balancer or database replica.

REST calls use HTTP/1.1 with JSON bodies; SQL connections use PostgreSQL's native protocol. API timestamps must contain a timezone and are stored as TIMESTAMPTZ. Time windows use `[start_time, end_time)`, allowing adjacent reservations.

## Technology decisions

| Choice | Reason for this prototype | Alternatives and tradeoff |
| --- | --- | --- |
| FastAPI | Python request validation, generated OpenAPI/Swagger, and a small amount of code for explicit API contracts. | Flask would need more manual validation and documentation; Django provides a broader application framework than these small services need. Synchronous database and HTTP calls use normal `def` routes; asynchronous performance is not claimed. |
| PostgreSQL | Transactions, foreign keys, unique indexes, and a range exclusion constraint provide reservation and queue invariants in the database. | A document database would require a different design for overlapping time windows and relational integrity. SQLite is convenient locally but does not match the intended shared server deployment. |
| Docker Compose | One reproducible local command builds the APIs, configures service DNS, initializes PostgreSQL, and orders startup using health checks. | Running processes manually risks configuration drift. Kubernetes provides more deployment and scaling controls but adds setup beyond this milestone. Compose on one host does not provide host-level high availability. |

## Data ownership

All tables currently share one database and one database credential. Ownership below is an application contract; per-service database permissions are future work.

| Data | Owning service / team member | Access contract |
| --- | --- | --- |
| Stations and operational charger status | Station / Shagufta | Station exposes reads and operational status updates. `available`, `charging`, and `offline` describe equipment state; they do not establish a time reservation. |
| Users: identifiers, names, and email | Reservation / Evan | Reservation owns the user data contract and future user CRUD. For this milestone, an administrator provisions 20 synthetic users through `seed.sql`; there is no user registration API. Queue may read user identifiers/names and validate references, but does not write user records. |
| Charger assignment and reservation lifecycle | Reservation / Evan | Only Reservation chooses a charger for station-based requests and inserts, cancels, or completes reservations. Explicit charger requests also go through Reservation. |
| Waiting order and queue lifecycle | Queue / Keerthy | Queue chooses the next waiting driver, passes `user_id`, `station_id`, and times to Reservation, then records the queue entry as assigned. It never chooses a charger or writes reservations. |

Queue has explicit read-only exceptions for station and user references in the shared database. Reservation relies on database foreign keys for user and charger existence. These exceptions avoid adding another microservice for the prototype; they couple services to the shared schema.

The Station status API rejects `reserved`. The schema retains that legacy status for compatibility with existing databases, but it must not be used as the source of booking availability. Confirmed reservations and their time ranges are the booking source of truth. Existing legacy `reserved` rows should be reviewed before the demo.

## API contracts

Swagger is available at `/docs` and the machine-readable schema at `/openapi.json` on each API. All APIs also expose `GET /` for identification, `GET /health` for process liveness, and `GET /ready` for database connectivity. Readiness runs `SELECT 1`; it does not verify every table or downstream service.

### Station: localhost:8001

| Method and path | Request | Success / important errors |
| --- | --- | --- |
| `GET /stations` | None | 200 `{stations: [...]}`; 503 database unavailable. |
| `GET /stations/{station_id}/chargers` | Integer station ID | 200 `{station_id, chargers: [...]}`; 404 unknown station; existing empty station returns an empty list. |
| `PATCH /chargers/{charger_id}/status` | `{"status":"offline"}`; also `available` or `charging` | 200 updated charger; 400 invalid status, including `reserved`; 404 unknown charger. |

### Reservation: localhost:8002

| Method and path | Request | Success / important errors |
| --- | --- | --- |
| `POST /reservations` | `user_id`, exactly one of `charger_id` / `station_id`, `start_time`, `end_time` | 201 reservation; 404 missing reference; 409 overlap or no suitable charger; 422 invalid fields/time window. |
| `GET /reservations` | Optional `user_id`, `charger_id`, `status`, `limit` (1–500, default 100) | 200 `{reservations: [...]}`. |
| `GET /reservations/{reservation_id}` | Reservation ID | 200 reservation; 404 unknown ID. |
| `DELETE /reservations/{reservation_id}` | None | 200 cancelled reservation; repeating a cancellation is safe; 409 if already completed. |
| `PATCH /reservations/{reservation_id}/status` | `{"status":"completed"}` or `cancelled` | 200 reservation; 400 unsupported state; 409 conflicting terminal state. |

Times must be timezone-aware, increasing, at most eight hours apart, and start no more than one minute in the past. Station mode skips offline chargers. An existing station with zero chargers is currently also reported as 404 by Reservation; this does not mean the Station API cannot distinguish it. Explicit charger mode currently validates existence and overlap but does not check equipment status; that eligibility rule is a documented follow-up.

### Queue: localhost:8003

| Method and path | Request | Success / important errors |
| --- | --- | --- |
| `GET /queues` | None | 200 all waiting entries. |
| `GET /queues/stations` | None | 200 Station response wrapped as `{source, data}`. |
| `GET /queues/stations/{station_id}/chargers` | Station ID | 200 wrapped Station response; propagates Station 4xx. |
| `GET /queues/{station_id}` | Station ID | 200 waiting entries with positions, ordered by `joined_at, queue_id`; 404 unknown station. |
| `POST /queues/{station_id}/join` | `{"user_id":1}` | 201 waiting entry; 404 unknown user/station; 409 duplicate waiting entry. |
| `DELETE /queues/{station_id}/leave` | Query parameter `user_id` | 200 cancelled queue entry; 404 if no waiting entry exists. |
| `POST /queues/{station_id}/assign` | `start_time`, `end_time` | 200 queue entry plus reservation; 404 no driver/station; 409 reservation conflict; 400/422 invalid time request. |

All database-backed routes may return 503 for database failures. Invalid request shapes produce 422. Clients must distinguish expected business errors from dependency failures.

## Timeout and retry contract

| Caller → destination | Timeout configuration | Attempts and retry rule |
| --- | --- | --- |
| Queue → Station GET | HTTPX timeout 1 second per network phase | At most 3 total attempts, with 0.2 and 0.4 second waits. Retry transport failures and HTTP 502/503/504 only. |
| Reservation → Station GET | Same as above | Same as above. |
| Queue → Reservation POST | HTTPX timeout 5 seconds per network phase | One attempt. No automatic retry because a timeout can occur after a reservation commits. |
| API → PostgreSQL | Connection timeout 2 seconds; statement timeout 3 seconds; lock timeout 2 seconds | No application retry. Reservation additionally waits at most 5 seconds for one of 10 pooled connection slots. |

HTTPX timeouts apply separately to connect, read, write, and pool operations; they are not a strict end-to-end deadline. PostgreSQL limits similarly do not bound the entire request across all statements. No exponential backoff, jitter, circuit breaker, or write idempotency key is implemented yet.

Station 4xx responses are passed through without retry. Other unexpected Station statuses or invalid successful JSON responses return 502 without retry. After retryable Station failures exhaust all attempts, callers return 503. Queue passes through Reservation 400/404/409/422; other HTTP errors become 503. A malformed successful Reservation JSON response becomes 502.

Clients must not blindly repeat reservation creation or queue assignment after a timeout, 502, or 503. Inspect reservations for the user/time window first; an operator must reconcile any committed reservation with a still-waiting queue entry. Reservation list results are limited, so absence from one response alone is not proof that nothing committed. Repeated cancellation/completion of the same terminal state is safe; queue leave currently returns 404 on a repeat.

## Consistency guarantees and limitations

Implemented database guarantees:

- A PostgreSQL exclusion constraint rejects overlapping confirmed reservations for a charger, including concurrent requests and future service replicas. Conflicting creation returns 409.
- A partial unique index permits at most one waiting queue entry per user/station. A duplicate join returns 409.
- Foreign keys prevent reservations and queue entries from referencing nonexistent users, stations, or chargers.
- Each database operation uses a transaction. Reservation terminal transitions use a conditional update so conflicting cancel/complete requests cannot both change a confirmed reservation.

The deployment uses the primary database with PostgreSQL's default READ COMMITTED isolation. There is no cache or asynchronous replica. Individual database transactions do not make the entire cross-service workflow atomic.

Known gap: queue assignment reads the head, calls Reservation, then updates the queue in a separate transaction. Concurrent assign calls can select the same driver, and a crash/timeout can leave a committed reservation with an entry still waiting. FIFO is therefore best effort under concurrent assignment; exactly-once assignment is not guaranteed. For the review demo, use one assignment request at a time. This restriction is operational, not enforced by the API.

December design: persist a queue claim and stable operation ID; let Reservation enforce idempotent creation for that ID; persist the resulting reservation ID and reconcile unfinished operations after failures. Queue remains responsible for driver order and Reservation remains responsible for charger selection. Add concurrency and crash-recovery tests before claiming this guarantee.

## Failure handling and recovery

Compose waits for PostgreSQL readiness before starting APIs, and for Station and Reservation readiness before starting Queue. API readiness checks run every 10 seconds, use a 12 second process timeout, and mark unhealthy after three failed checks following a 15 second startup grace. Readiness checks the local database dependency only; a Station outage does not make every other service unready.

`restart: unless-stopped` requests process restart after an exit; it does not restart an unhealthy but still-running container or override an intentional stop. Docker health status alone does not route traffic away or provide failover. Database error handlers return 503, while independent routes can continue serving where their dependencies permit.

Station and Queue close per-request database connections. Reservation returns connections to a bounded pool; pool initialization is protected across threads. PostgreSQL data persists across container recreation in `postgres_data`. One database and one host remain single points of failure; the volume is not a backup. After a database restart, pooled connections may produce initial errors until broken connections are replaced; recovery time is to be measured.

## Scaling plan for December

Start with 1 Station, 1 Reservation, 1 Queue, and 1 PostgreSQL instance. Measure the baseline before choosing replica counts. The first scaling experiment will compare one versus two API replicas for the bottleneck service using the same workload and database.

Planned changes: put an HTTP reverse proxy/load balancer in front of APIs; publish only its host port and remove fixed host port mappings from API replicas; add readiness-aware routing. Keep application state in PostgreSQL. Preserve the exclusion/unique constraints across replicas and finish the queue claim/idempotency design before concurrent assignment testing.

Budget database connections across replicas: Reservation uses up to 10 per process; Station/Queue currently open a connection per active database request. Configure a total connection budget, introduce bounded pools for Station/Queue, and measure database saturation before adding replicas. Add indexes only after examining query plans. Database replication/failover and host redundancy require a separate deployment design; API replication alone does not supply them. No autoscaling or scaling result is claimed for October.

## Proposed SLO and measurement method

Baseline target on a single Docker host allocated at least 4 CPU cores and 8 GiB RAM, using seed data and no injected faults:

- After 30 seconds of warmup, sustain 5 requests/second for 10 minutes (3,000 scheduled requests).
- At least 99% of valid, nonconflicting requests receive the expected successful response. Transport errors, unexpected 4xx, and 5xx count as failures. Intentionally invalid/conflicting test requests are measured separately.
- Client-observed p95 latency is at most 300 ms for reads and 800 ms for reservation creation. Report errors separately and include failed request durations in a separate all-request latency distribution.
- Workload: 40% station listing, 20% reservation listing, 20% queue viewing, 10% explicit-charger reservation creation, and 10% station-based creation. Use known users and unique future time windows; cancel created reservations after the measurement window. Queue assignment is covered by the functional demo and separate concurrency tests, outside this baseline latency target.

Use an open-loop Locust scenario or equivalent load generator so slow responses do not silently reduce offered load. Record commit, hardware allocation, offered/achieved rate, request count, response-code counts, p50/p95/p99, and CPU/memory/database connections. These targets are unmeasured and may be revised only with an explained design decision. The smoke test is functional evidence, not an SLO measurement.

## Security threats and trust boundaries

| Boundary / threat | Current prototype control | Remaining design work |
| --- | --- | --- |
| Client → host APIs: forged `user_id`, unauthorized reservations/cancellation/status changes | APIs are bound to localhost and use synthetic data. This limits remote exposure but does not authenticate local callers. | Authenticate users; authorize access to their records; restrict charger status and assignment operations to operator/service roles. |
| API input → SQL: injection and malformed requests | Parameterized SQL values, Pydantic validation, database constraints, and reservation duration checks. | Positive ID validation, request-size/rate limits, and wider validation coverage. |
| Service → service: impersonation, interception | Compose network and fixed service DNS names; internal HTTP is plaintext and unauthenticated. | TLS at the public boundary; service authentication and network policy. The Docker network is not an authentication mechanism. |
| Services → database: compromised API accesses other services' data | Password comes from the environment; `.env` is ignored by Git; host database port is localhost-only. | All services currently share the PostgreSQL bootstrap credential, which is privileged. Introduce separate least-privilege roles, read grants for documented exceptions, and managed secret rotation. |
| Host / volume: secret or user-data leakage and data loss | Synthetic users; password omitted from committed configuration; persistent database volume. | Backup/restore procedures, encrypted storage where deployed, log redaction, and user-data retention/deletion rules. |
| Availability: retry amplification, connection exhaustion, repeated writes | Bounded GET attempts, no automatic POST replay, bounded Reservation pool and database timeouts. | Rate limits, bounded Station/Queue pools, write idempotency, and load shedding. |

Trust assumptions: the demo host, Docker administrator, and seed-data operator are trusted. Any process with host access or a compromised container can cross current application ownership boundaries. This is a local course prototype; public exposure requires the remaining authentication and authorization controls.

## Failure hypothesis: predictions for December

Experiment: after a stable baseline, make Station accept internal HTTP connections but return no response bytes for 60 seconds. Keep PostgreSQL healthy and run 5 requests/second with enough clients to maintain offered load: 40% `GET /queues/stations`, 60% `GET /reservations`. Start measuring after the fault is active and exclude boundary requests when comparing the steady fault interval.

| Prediction | Expected result under these assumptions |
| --- | --- |
| Station-dependent error rate | 100% of Queue proxy requests return 503 after three read timeouts. |
| Mixed workload error rate | Approximately 40% 5xx during the fault interval; approximately 0% for independent Reservation reads if the shared database is not saturated. |
| Affected-request latency | Approximately 3.6 seconds from three 1 second read waits plus 0.2/0.4 second backoff; predicted p95 3.5–4.5 seconds including overhead. |
| Mixed workload latency | Predicted p95 3.5–4.5 seconds because affected requests exceed 5% of the mix. Independent reads retain a target p95 below 300 ms. |
| Recovery after fault removal | Newly issued proxy requests are predicted to succeed within 10 seconds; no cache or circuit-breaker reset is needed. In-flight retries may finish later. |

For a refused connection rather than a silent response, the same retries are expected to finish in roughly 0.6–1.5 seconds because transport errors are immediate. For a lost PostgreSQL connection, database-backed requests are predicted to return 503, while `/health` stays 200 and `/ready` fails. Pooling, OS network behavior, queueing, and multiple statements can lengthen these paths; configured timeouts are not hard request deadlines.

Acceptance for the failure experiment is to compare measured error rates and p95 latency against these hypotheses and explain differences. Injection scripts, actual measurements, and recovery/scaling demonstrations are December deliverables. None of these numbers is a recorded result.

## Review demonstration and repository evidence

From a fresh database, Compose mounts `init.sql` and `seed.sql` automatically. Existing database volumes are not reinitialized. Inspect existing schema/data before applying changes; back up needed data and do not delete a volume as a routine startup step. No schema change is required by this design-review update.

Older demo volumes may have stations/chargers but zero users. The optional `database/backfill-demo-users.sql` script adds missing synthetic users 1–20 without deleting data or overwriting existing IDs; see the README command. It is not a migration for real user data.

```powershell
docker compose up -d --build --wait
docker compose ps
.\.venv\Scripts\python.exe -m pytest tests/test_design_contracts.py -v
.\.venv\Scripts\python.exe -m pytest tests/test_smoke.py tests/test_reservations.py -v
```

The smoke test checks all readiness endpoints, Station reads through Queue, a queue join, Queue → Reservation → Station assignment, reservation lookup, and a rejected overlapping reservation. Run against disposable seed/demo data with an empty queue at station 1. Tests create records and cancel their reservations; they do not clear other users' records. Install test dependencies using the README instructions first.

Before submission, record the commit ID, `docker compose ps` output, test results, and the demo date in the review materials. All three service folders, Dockerfiles, requirements, database scripts, tests, and this document must be committed and pushed. Verify the professor can open the repository and the submitted commit (private repositories require collaborator access). Local files or a configured remote alone do not prove GitHub availability.

| Review evidence | Status when this document was prepared |
| --- | --- |
| Architecture, contracts, ownership, SLO, threats, failure predictions | Specified here; SLO and predictions are proposed. |
| Unit regression checks | 59 passed locally on November 3, 2026. |
| Live Compose demonstration and integration tests | 7 passed locally on November 3, 2026; PostgreSQL and all 3 APIs reported healthy. |
| GitHub submission and professor access | Remote HEAD was reachable; this working-tree update is not yet committed/pushed. Professor access remains unverified. |
| Fault injection, scaling, performance results | Deferred to December. |

### Follow-up verification record: November 3, 2026

Verified on Windows with Python 3.12.6 and Docker Desktop. Base commit and reachable GitHub HEAD: `236ebf245279f0fd2f405c2b44738624d1cb8469`; the fixes documented here were uncommitted working-tree changes when tested.

| Check | Observed result |
| --- | --- |
| `docker compose config --quiet` | Passed. |
| `docker compose up -d --build --wait` | Built all three APIs and started four healthy containers. |
| `python -m pytest tests/test_design_contracts.py -q` | 59 passed. Checks cover retry limits/classification, no automatic reservation replay, readiness/liveness, operational status rules, connection cleanup, delegation, and concurrent pool initialization. |
| `python -m pytest tests/test_smoke.py tests/test_reservations.py -v -p no:cacheprovider` | 7 passed after adding missing synthetic users to the existing demo volume. Includes 50 competing reservation requests: one creation and 49 conflicts. |
| `docker compose ps` | Station, Reservation, Queue, and PostgreSQL all healthy; host ports bound to 127.0.0.1. |
| `git ls-remote origin HEAD` | Remote reachable at the base commit above. This does not verify professor permissions or publish these fixes. |

The initial live run exposed an existing volume with 3 stations, 6 chargers, and zero users. The additive demo-user script inserted 20 synthetic users; no volume was deleted and existing station/charger records were preserved. Tests leave cancelled reservation and assigned/cancelled queue history. The containers were left running for the local demo. These functional checks are not an SLO, failure-injection, or scalability measurement.
