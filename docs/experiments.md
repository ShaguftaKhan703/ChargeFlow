# Failure and scaling experiments (Reservation Service)

Owner: Evan Kandell. The Service-Level Objective (SLO) these runs are judged against is in
[SLO.md](../SLO.md). Results are in `results/`, one folder per run. Section 3
lists the files each run writes, and `results/reservation-checks/` holds the
permission checks and functional tests.

## 1. Which failure, and why it changed twice

**Proposal (Part C), quoted:**

> When one of two Reservation Service instances is killed during an
> approximately 100 requests-per-second workload, the remaining healthy
> instance will continue processing reservation requests; users will
> experience no duplicate charger assignments and only a brief increase in
> latency or transient errors; and we will know this because the HTTP error
> rate should remain near its pre-failure level while p99 latency temporarily
> increases and then recovers, with a post-test database consistency check
> showing no overlapping confirmed reservations for the same charger and time
> period.

**Design review (Oct 29) changed it** to a Station Service hang. Station would
accept connections but send no response for 60 s, and the review predicted the
effect on Queue's timeouts and retries (`docs/design-review-oct-29.md`, "Failure
hypothesis"). The reason was that the October system ran on Docker Compose with
one instance of each service. Killing the only Reservation instance would
have been a total outage, not a test of redundancy. The interesting
behaviour then was Queue's retry path to Station.

**December goes back to the proposal's Reservation crash**, for four reasons:

1. **The rubric asks for it.** It asks the demo to use the proposal's failure
   and to say so if it changed. Using the proposal's hypothesis lets Part B
   quote it in its original sentence shape.
2. **The precondition now holds.** On Kubernetes, Reservation runs two
   replicas behind the Nginx frontend, and Nginx opens a new upstream connection
   for each request. The proposal's question (does the surviving instance carry
   the load?) can now actually be tested. Under Compose it could not.
3. **Reservation holds the invariant most worth checking after a crash.** It
   holds the no-double-booking exclusion constraint and the idempotency keys
   (`assignment_id`). A crash in the middle of a write is the case where a
   duplicate or overlapping booking would appear if the design were wrong.
4. **The Station hang tests a different property.** It tests the timeouts
   and retries of a caller, a partition-like failure, not loss of a
   replica. It is kept as a candidate for the optional "second failure of a
   different kind" (Part K), and it has not been run.

**Load.** The proposal said about 100 requests per second. The demo
load generator (Keerthy's `load-test/locustfile.py`, 20 users, proposal mix)
reaches about 300 requests per second in total through the frontend, about 95 of
them to Reservation. Twenty is the number of seeded users, and the locustfile
gives each simulated user its own ID.

## 2. Predictions (written before the final runs)

These predictions were written on 2026-11-30, before the final runs at commit
`4508a4e`. They use two dry runs earlier that day on the previous baseline
(Queue was not yet pooled). Every row is checked against the report
in the run folder.

### Failure: `experiment.py failure --mode crash`

One of two Reservation replicas is killed with `crictl stop --timeout 0`, an
immediate SIGKILL with no preStop and no graceful drain. There are 120 s of load
before and 180 s after.

| Measurement | Before | Predicted during | Predicted after |
|---|---|---|---|
| Reservation failed requests | 0% | 0.3%–2% of Reservation requests in the "during" phase. They are 502/503 responses from Nginx, for requests in flight on the killed pod or sent to it before readiness removes it. | 0% |
| Reservation p50 / p99 | about 40 / 180 ms | p50 about the same; p99 higher, under 1 s | back to the "before" values |
| Replica recovery | — | The kubelet restarts the container; it is ready again within 15 s, with no manual action | 2/2 ready |
| Data check | — | — | 0 overlapping confirmed pairs, 0 duplicate assignment IDs |
| SLO budget used (whole run) | — | — | under 100% (objective met). Doubling the run length doubles the budget, while the number of failures stays fixed. |

Where this departs from the proposal: the proposal said the error rate
"should remain near its pre-failure level". The dry runs show a short burst of
5xx responses, which the proposal's "transient errors" allows for. The report
says whether the burst stayed within the error budget.

### Graceful removal: `experiment.py failure --mode delete`

Same load, but the pod is removed with `kubectl delete pod`. The pod is first
taken out of the Service endpoints, runs preStop `sleep 5`, receives SIGTERM, and
uvicorn finishes in-flight requests (`--timeout-graceful-shutdown 20`).

| Measurement | Prediction |
|---|---|
| Reservation failed requests | 0 (perhaps 1–2 if Nginx resolves the address of a pod that has just been removed) |
| p99 | a small rise while the replacement pod starts |
| Recovery | the Deployment starts a replacement; 2/2 ready within 20 s |

This run is the graceful-shutdown evidence. It is the same removal as the crash,
but with draining, so the two runs show what the drain buys.

### Scaling: `experiment.py scale --from 1 --to 3`

The same load, with Reservation scaled from 1 to 3 replicas after 120 s.

| Measurement | Prediction |
|---|---|
| Requests per instance after scaling | each new replica gets about a third (±15%) of Reservation requests |
| Reservation CPU per instance | the single pod is near its 500m limit and throttled in over 10% of CFS periods; after scaling, each pod is under 50% of its limit with no throttling |
| Reservation p50 | drops (in the dry run, 41 → 22 ms) |
| Total throughput | rises by less than 20%. The load is closed-loop (20 users), and the limit is PostgreSQL, not Reservation. |
| PostgreSQL CPU | stays at its 1-CPU limit both before and after |
| Errors | 0 |

**Predicted bottleneck: the PostgreSQL CPU.** On the earlier baseline it was at
100% of its 1-CPU limit, mostly in authentication. Station and Queue opened a new
database connection for each request, about 320 per second, and each new
connection costs a SCRAM-SHA-256 handshake of 4096 iterations. Queue now uses
a connection pool and Station does not yet, so the share of PostgreSQL CPU spent
on authentication should fall. The PostgreSQL CPU is still expected to be the
first limit.

## 3. How to reproduce

```
python scripts/dev.py up                       # bring up the system
python scripts/dashboard.py                    # optional, in a second terminal
python scripts/experiment.py failure --mode crash  --baseline 120 --after 180
python scripts/experiment.py failure --mode delete --baseline 120 --after 180
python scripts/experiment.py scale --from 1 --to 3 --baseline 120 --after 180
kubectl -n chargeflow scale deploy reservation-service --replicas=2
python scripts/experiment.py report results/<run-folder>   # recompute a report
```

Each run writes `results/<timestamp>-<kind>/`. The files are:

- `settings.json`: the arguments, the git commit and the image tags.
- `events.csv`: the injection, loss and recovery timestamps.
- `requests.csv`: every client request with its status and latency.
- `pods.csv`: per-pod `/metrics` and cgroup CPU throttling, sampled every 2 s.
- `locust_*.csv`: the raw Locust statistics.
- `data-check.json`: the results of the data check.
- `report.md` and `summary.json`: the before/during/after table, the SLO and
  error budget, the per-instance requests and CPU, and the data check.

Do not run experiments while another load test, scaling step or restore is
running on the same cluster.

## 4. Results (saved demo-preparation runs, 2026-11-30, commit `4508a4e`)

These saved results predate authentication, autonomous timed dispatch, queue
eligibility checks, and the later backup schedule. Retain their original
settings/image identities in the report. They demonstrate the measured earlier
build; they do not establish the later build's latency or availability SLO.
December follow-up functional/recovery evidence is indexed separately in
`docs/report-readiness.md`. No new in-class demonstration is claimed.

The runs used the same images, recorded in each run's `settings.json`. The working
tree was dirty only because of the `experiment.py` change that records this
information. The load was 20 Locust users, closed loop, using the proposal mix
through the frontend. The phases are:

- **before:** from 10 s after load starts until the change;
- **during:** from the change until 10 s after the replicas are ready again;
- **after:** the rest of the run.

### 4.1 Failure: one of two Reservation replicas crashes

Run folder: `results/20261130-203254-failure-crash`.

**Timeline** (seconds from the start of load):

- 120.0: SIGKILL sent to `reservation-service-…-2rfkl`.
- 121.1: Kubernetes sees 1/2 ready.
- 136.9: 2/2 ready again.

| phase | all req/s | Reservation requests | Reservation failed | Reservation p50 | Reservation p99 | expected 409s |
|---|---|---|---|---|---|---|
| before (110 s) | 442.9 | 14,683 | 0 | 11 ms | 136 ms | 4,970 |
| during (27 s) | 342.8 | 2,746 | **5 (all 503)** | 30 ms | 320 ms | 964 |
| after (152 s) | 431.5 | 19,289 | 0 | 11 ms | 153 ms | 6,670 |

- **Data check:** 0 overlapping confirmed reservations, 0 reused idempotency
  keys, 8,019 confirmed reservations. **PASS.**
- **SLO:** 16 bad requests out of 36,718 (5 failed, 11 slow). The budget is 367,
  so 4.4% of it was used. **Objective MET**, including during the failure.
- **Surviving pod:** during the failure, the surviving pod served 2,210
  requests at 38% of a core and was CPU-throttled in 47% of periods (its limit
  is 500m). It absorbed the load at the cost of the higher p99.
- **Manual action:** none. The kubelet restarted the container, and readiness put
  it back in the Service.

**Did the prediction hold?**

| Prediction | Measured | Held? |
|---|---|---|
| 0.3%–2% of Reservation requests fail during the failure | 0.18% (5 of 2,746) | Better than predicted. The dry runs on the older baseline had 32 and 86 failures. The likely reason is that Reservation p50 fell from about 40 ms to 11 ms after Queue moved to a connection pool, so fewer requests were in flight on the pod when it was killed. |
| p99 rises but stays under 1 s, then recovers | 136 → 320 → 153 ms | Yes |
| Ready again within 15 s, no manual action | 15.8 s from loss to ready, no manual action | Missed by about 1 s. Kubernetes events show `Back-off restarting failed container` on this pod: it had already restarted 5 minutes earlier, when Docker Desktop restarted, so the kubelet waited before the second restart. The first restart in the dry runs took about 6 s. |
| Data check passes | 0 overlaps, 0 duplicate keys | Yes |
| Budget under 100% | 4.4% | Yes |
| Proposal: "error rate should remain near its pre-failure level" | 0% → 0.18% → 0% (Reservation) | Mostly. There was a short burst of 5 × 503 from requests that were in flight on the killed pod. |

### 4.2 Graceful removal (graceful-shutdown evidence)

Run folder: `results/20261130-203757-failure-delete`. This is the same load
and the same pod name, removed with `kubectl delete pod`.

| phase | all req/s | Reservation requests | Reservation failed | Reservation p50 | Reservation p99 |
|---|---|---|---|---|---|
| before (110 s) | 429.3 | 14,063 | 0 | 11 ms | 162 ms |
| during (16 s) | 397.4 | 1,856 | **0** | 14 ms | 250 ms |
| after (162 s) | 426.8 | 20,444 | 0 | 12 ms | 134 ms |

- **Recovery:** the replacement pod was ready in 6.1 s.
- **SLO:** 0 bad requests; 0% of the budget used.
- **Data check:** PASS.

**What happens to in-flight requests when the pod is told to stop:**

1. The pod is marked terminating and removed from the Service endpoints.
2. preStop `sleep 5` lets Nginx and kube-proxy stop sending new requests to it.
3. The pod receives SIGTERM.
4. uvicorn stops accepting connections and finishes in-flight requests for up
   to 20 s (`--timeout-graceful-shutdown 20`).
5. The pool is closed. `terminationGracePeriodSeconds: 30` covers all of this.

The crash run, which has no drain, lost 5 requests. The graceful run lost 0.

### 4.3 Scaling: Reservation from 1 to 3 replicas under load

Run folder: `results/20261130-204301-scale-1-to-3`.

**Timeline:**

- 120.0: scaled from 1 to 3 replicas.
- 126.4: 3/3 ready.

| phase | all req/s | Reservation req/s | Reservation failed | Reservation p50 | Reservation p99 | overall p99 |
|---|---|---|---|---|---|---|
| before, 1 replica (110 s) | 354.4 | 106 | 0 | 50 ms | 265 ms | 214 ms |
| after, 3 replicas (162 s) | 372.8 | 110 | 0 | 14 ms | 172 ms | 154 ms |

**Requests served per instance and CPU, after scaling** (server-side `/metrics`
count, cgroup CPU; limit 500m):

| pod | requests | share | CPU (cores) | throttled periods |
|---|---|---|---|---|
| …-lwhfs (original) | 5,873 | 33.0% | 0.18 | 0.5% |
| …-9cncp (new) | 6,036 | 33.9% | 0.18 | 1.4% |
| …-nr4px (new) | 5,859 | 33.0% | 0.18 | 1.6% |

With 1 replica, the single pod served 11,462 requests in the before phase at
0.49 cores, which is its 500m limit, and was throttled in **84%** of CPU
periods.

**Shared components:**

| | before (1 replica) | after (3 replicas) |
|---|---|---|
| PostgreSQL CPU (limit 1 core) | 0.85 cores, throttled in 30% of periods | **0.995 cores, throttled in 94%** |
| Frontend (Nginx) CPU | 0.07 cores | 0.09 cores |

- **SLO:** 4 slow requests out of 31,220; 1.3% of the budget used. **MET.**
- **Errors:** 0.
- **Data check:** PASS.

**Did the predictions hold?**

| Prediction | Held? |
|---|---|
| Each replica gets about a third (±15%) | Yes: 33.0 / 33.9 / 33.0% |
| The single pod is near its limit and throttled in over 10% of periods; with 3 pods there is no throttling | Partly: 0.49 cores and 84% throttled before; 0.18 cores and near-zero, but nonzero, 0.5–1.6% throttling after. |
| Reservation p50 drops | Yes: 50 → 14 ms (p99 265 → 172 ms) |
| Total throughput rises by less than 20% | Yes: +5% (354 → 373 req/s) |
| PostgreSQL at its limit before and after | Partly. Before, it was at 0.85 cores, and the single Reservation pod was the first limit. After scaling, PostgreSQL was at its 1-core limit and throttled in 94% of periods. |

## 5. The measured bottleneck

Scaling Reservation moved the limit from Reservation's CPU to PostgreSQL's
CPU:

- With **1 replica**, Reservation was the bottleneck: one pod at its 500m limit,
  throttled in 84% of periods, with a p50 of 50 ms.
- With **3 replicas**, each pod used 0.18 cores with almost no throttling. However,
  total throughput rose only 5%, because PostgreSQL went from 0.85 cores to its
  1-core limit and was throttled in 94% of periods.
- **Every Reservation request needs the database**, so more replicas only add
  more waiting on the same single PostgreSQL instance.

The load is closed loop: 20 users, each waiting for a response before sending
the next request. So the limit shows up as higher latency, not as errors.

Why PostgreSQL costs so much CPU per request:

- **Station still opens a new database connection for every request**, about
  130 req/s per Station pod. Each new connection does a SCRAM-SHA-256
  handshake with 4,096 iterations and starts a new backend process.
- **Since Queue moved to a pool, throughput rose** from about 314 to about
  440 req/s at the same 20 users (dry run vs. final runs, 2 Reservation
  replicas). This is consistent with connection setup being a large share of
  PostgreSQL's CPU.
- **Pooling Station is the next fix.** It has not been measured yet.

## 6. Resources per instance and the 10× projection

Steady state is the before phase of the crash run: 2 replicas each of Station,
Reservation and Queue, 443 client req/s through the frontend. CPU comes from
the cgroups (Reservation, frontend, PostgreSQL) and from process CPU time
(Station, Queue). RSS is the mean of the 2-second samples.

| component | instances | CPU per instance (cores) | memory per instance | requests/s per instance | CPU per 1,000 of that service's requests |
|---|---|---|---|---|---|
| Station | 2 | 0.31 | 52 MiB | 133 | 2.3 core-s |
| Reservation | 2 | 0.26 | 78–86 MiB | 67 | 3.9 core-s |
| Queue | 2 | 0.085 | 54 MiB | 55 | 1.5 core-s |
| Frontend (Nginx) | 1 | 0.09 | (limit 64 Mi) | 443 | 0.2 core-s |
| PostgreSQL | 1 | **0.97 (at limit)** | 176 MiB (cgroup) | 443 (all) | **2.2 core-s** (a lower bound; throttled 76%) |
| **System** | | **2.38 cores** | about 0.55 GiB | 443 | **5.4 core-seconds per 1,000 client requests** |

- **Network bytes per instance** are on the dashboard (`scripts/dashboard.py
  --csv`, Keerthy's capture). This sampler did not record them.
- **Raw data** is in `pods.csv` in each run folder.
- **Prices for the cost per 1,000 requests** come from Shagufta's dated
  sources.

**10× (about 4,400 req/s): PostgreSQL CPU dominates.**

**How we extrapolated.** We multiplied each component's measured CPU per
request by ten times its request rate.

**The stateless services scale linearly by adding replicas.** The measured CPU
per request is:

| service | CPU per request | cores at 10× |
|---|---|---|
| Station | 2.3 ms | about 6.1 |
| Reservation | 3.9 ms | about 5.2 |
| Queue | 1.5 ms | about 1.7 |
| Nginx | — | about 0.9 |

Each was measured with almost no throttling. Together they need about 14
cores, but spread over about 30 small pods that can run on any nodes, at
commodity prices.

**PostgreSQL** needed 2.2–2.4 ms of CPU per client request, depending on the
run. That is a lower bound, because it was throttled in 30–94% of periods.
Ten times that is **at least 10 cores on one machine**:

- **It is the largest single component.** It used 41% of all CPU at 1×. The
  largest service, Station, needs about 6 cores at 10×, spread over pods.
- **It cannot be spread across replicas.** Every write goes to the one primary
  that holds the exclusion constraint.
- **Its true demand above 1 core is unmeasured,** because the 1-core limit hid
  it.
- **Scaling it up costs more per core than adding small pods.** A larger
  instance is more expensive per core, and high availability needs a second
  instance of the same size as a standby.

So the resource we name is PostgreSQL's CPU. The app tier's total CPU is
larger, but it is spread out and cheap to add.

The relationship stops being linear in three places:

1. **The connection limit.** `max_connections` is 100. Reservation keeps up to 10
   pooled connections per pod. At 10× (about 20 Reservation pods) the pools alone
   would ask for 200, so pool sizes must shrink or a pooler such as
   PgBouncer must be added.
2. **Contention on popular chargers.** Conflicting bookings wait on the same
   index entries of the exclusion constraint, so conflicts and lock waits grow
   faster than the load.
3. **The size of the largest single machine.** Beyond it, the database would
   need read replicas or sharding by station. That is a design change, not
   more of the same.

Pooling Station's connections would lower PostgreSQL's CPU per request, but it
would not change which resource dominates.
