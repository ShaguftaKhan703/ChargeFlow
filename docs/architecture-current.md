# Current ChargeFlow architecture

ChargeFlow lets drivers inspect charger status, reserve charging time, and join
a station queue. Three FastAPI services share PostgreSQL; Reservation alone
chooses chargers and owns bookings. The October review describes an older
topology; current experiments are in [experiments.md](experiments.md).

```mermaid
flowchart LR
  Client[Browser / Locust]
  subgraph Host[Trusted demo laptop and Kubernetes administration]
    subgraph Public[Client-reachable boundary]
      UI[Nginx: 1 replica, localhost:18081]
    end
    subgraph Private[Cluster-internal services]
      S[Station: 2 replicas]
      R[Reservation: 2 replicas]
      Q[Queue: 2 replicas]
      DB[(PostgreSQL: 1 primary)]
      PVC[(Persistent volume)]
      Secrets[Runtime Secrets]
    end
    UI -->|HTTP JSON| S
    UI -->|HTTP JSON| R
    UI -->|HTTP JSON| Q
    R -->|HTTP GET chargers| S
    Q -->|HTTP GET stations / chargers| S
    Q -->|HTTP POST keyed reservation| R
    S -->|PostgreSQL protocol| DB
    R -->|PostgreSQL protocol| DB
    Q -->|PostgreSQL protocol| DB
    DB -->|Filesystem| PVC
    Secrets -.->|Environment at startup| S
    Secrets -.->|Environment at startup| R
    Secrets -.->|Environment at startup| Q
  end
  Client -->|HTTP HTML / CSS / JS / JSON| UI
  style Public stroke-dasharray: 6 4
```

The inner Public group marks what the client normally reaches. ClusterIP
Services and PostgreSQL are inside the trusted host but outside that group.
The optional `reservation-public` manifest exposes 8002 if manually applied;
shared startup skips it. Inspect existing Services before claiming only 18081
is exposed. Docker development exposes localhost 8001/8002/8003/5433 against a
separate store. A private network is not an authentication mechanism.

| Component / owner | Default instances | State and responsibility | Exposes / calls |
|---|---:|---|---|
| Station / Shagufta | 2 | Stations and equipment status in PostgreSQL | Station/charger reads, status updates, probes, metrics; calls PostgreSQL |
| Reservation / Evan | 2 | User-data contract, charger assignments and reservation lifecycle in PostgreSQL; bounded pool | Create/list/read/cancel/complete, probes, metrics; calls Station/PostgreSQL |
| Queue / Keerthy | 2 | Waiting order and persisted assignment claims in PostgreSQL; bounded pool | Read/join/leave/assign, Station proxy, probes, metrics; calls Station/Reservation/PostgreSQL |
| Frontend / Shagufta | 1 | Static UI and reverse proxy; no booking state | localhost 18081 → 8080; `/api/{service}/` |
| PostgreSQL / shared infrastructure | 1 | Five domain tables, migration ledger and persistent volume | Internal 5432 |

| Caller → destination | Timeout | Retry rule |
|---|---|---|
| Browser → Nginx | 20s client abort | No automatic mutation replay |
| Nginx → API | Connect 2s, send 5s, read 15s | `proxy_next_upstream off` |
| Queue / Reservation → Station GET | HTTPX 1s per network phase | 3 attempts maximum; transport failures and 502/503/504; waits 0.2/0.4s |
| Queue → Reservation POST | HTTPX 5s per network phase | 3 attempts maximum on transport failures and 502/503/504, identical persisted assignment key/payload; waits 0.2/0.4s |
| API → PostgreSQL | Connect 2s, statement 3s, lock 2s; pooled slot wait 5s for Reservation/Queue | No general SQL retry |

These are not end-to-end deadlines. A timeout does not prove a write failed.
Reservation accepts UUID `Idempotency-Key` or body `assignment_id`. Generic
browser bookings currently supply neither; inspect outcomes before resubmitting.

| Data | Owner | Consistency and limits |
|---|---|---|
| Users | Reservation contract; administrator provisions demo users | Primary transactions; no user CRUD/authentication API; setup grants Queue ID/name reads |
| Stations / equipment status | Station | Transactional primary reads/writes; equipment status is not time-window availability |
| Reservations / assignments | Reservation | Exclusion constraint prevents overlapping confirmed bookings; unique assignment key makes keyed replay apply once |
| Waiting order / claims | Queue | Station-row locking and unique active entries; multi-service completion is reconciled by retrying a persisted claim, not a distributed transaction or an autonomous recovery worker |
| Metrics | Each service | In-memory rolling windows lost on process restart; retain client logs |
| Backups | Team / Keerthy | Manual dumps; fixed maximum recovery-point gap not established |

READ COMMITTED transactions do not make the whole cross-service workflow
globally linearizable. Shared-table reference reads are documented coupling.

| Failure | Cost |
|---|---|
| One API replica | Survivor can serve; crash can lose in-flight requests. Readiness/restart restores capacity. Reservation crash evidence: five 503s; graceful removal: zero. |
| Only frontend replica | Public entry unavailable until replacement; state remains in PostgreSQL |
| Only PostgreSQL primary | DB-backed operations fail/unready; no replica/failover configured |
| Laptop / single node | Whole deployment unavailable; API replication supplies no host redundancy |
| Persistent volume lost | Restore from backup; writes since backup may be lost |

All APIs expose DB-independent `/health` and DB-aware `/ready`. Station and
Reservation use 20s Uvicorn graceful shutdown plus preStop 5s within a 30s
Kubernetes grace. Queue has probes/30s Kubernetes grace but no explicit
Uvicorn graceful limit or preStop; its in-flight shutdown evidence remains
with Keerthy. No API explicitly calls pool `closeall()` on shutdown; process
exit releases sockets.

The local load capture exposed PostgreSQL restarts caused by a 1s probe timeout.
Current PostgreSQL readiness allows 3s; liveness allows 5s with six consecutive
failures. API readiness allows 5s and liveness 3s. These tolerate a slow probe
without claiming additional capacity; request latency/errors remain measured.
The rejected capture is retained in `results/shared-checks/baseline-probe-restart/`.
Evan's historical runs used their recorded earlier deployment configuration.

FastAPI supplies validation/OpenAPI; Flask would require more manual contract
plumbing. PostgreSQL supplies transactions and range constraints; a document
store needs a different booking-integrity design. Compose simplifies local
development; Kubernetes adds readiness-aware routing and replica experiments
at the cost of extra setup/administration. Neither profile supplies multi-host HA.
