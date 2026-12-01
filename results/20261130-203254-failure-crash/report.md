# Experiment report: 20261130-203254-failure-crash

## Timeline

| t (s) | event | detail |
|---|---|---|
| 0.0 | load-start | users=20 booking_date=2033-01-20 replicas=2 |
| 120.0 | inject | mode=crash pod=reservation-service-6868776f9-2rfkl |
| 121.1 | replica-lost | ready=1/2 |
| 136.9 | recovered | ready=2/2 |
| 300.4 | load-end | locust exit=1 |
| 302.7 | queue-cleanup | left=0 |
| 302.8 | data-check | overlapping_confirmed_pairs=0 duplicate_assignment_ids=0 confirmed_reservations=8019 |

## Before / during / after (client side, through the frontend)

Phases skip the first 10s of load; "during" runs from the change until 10s after recovery/readiness.

| phase | seconds | requests | req/s | failed | fail % | p50 ms | p99 ms | Reservation req | Res. failed | Res. p50 | Res. p99 | 409s (expected) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| before | 110 | 48736 | 442.9 | 0 | 0.00 | 6.4 | 88 | 14683 | 0 | 11 | 136 | 4970 |
| during | 27 | 9193 | 342.8 | 5 | 0.05 | 8.3 | 239 | 2746 | 5 | 30 | 320 | 964 |
| after | 152 | 65401 | 431.5 | 0 | 0.00 | 6.5 | 98 | 19289 | 0 | 11 | 153 | 6670 |

Failed requests by HTTP status (0 = no response):

- before: none
- during: 503: 5
- after: none

## SLO and error budget (see SLO.md)

Indicator: share of Reservation API requests answered with 2xx or an expected 409 in under 500 ms. Target 99% over the run.

- Reservation requests in the run: 36718
- Good: 36702 (99.956%)
- Bad: 16 (failed: 5, slow but answered: 11)
- Error budget: 367 requests (1% of 36718)
- Budget used: 4.4%
- Bad requests in the "during" phase: 5
- **Objective MET**

## Reservation pods (server side)

| phase | pod | requests served | CPU % of a core | CPU-throttled periods % | restarts |
|---|---|---|---|---|---|
| before | reservation-service-6868776f9-2rfkl | 7398 | 26 | 3.1 | 1 |
| before | reservation-service-6868776f9-lwhfs | 7285 | 26 | 2.5 | 1 |
| during | reservation-service-6868776f9-2rfkl | 711 | 10 | 9.0 | 2 |
| during | reservation-service-6868776f9-lwhfs | 2210 | 38 | 47 | 1 |
| after | reservation-service-6868776f9-2rfkl | 9626 | 26 | 3.0 | 2 |
| after | reservation-service-6868776f9-lwhfs | 9734 | 26 | 2.1 | 1 |

CPU and throttling come from each pod's cgroup (limit 500m = 50% of a core). Requests a crashed process was serving are not counted server side; see the client-side table.

Shared components (possible limits):

- chargeflow-frontend: before: CPU 9%, throttled 0% of periods; during: CPU 8%, throttled 1% of periods; after: CPU 9%, throttled 0% of periods
- postgres: before: CPU 97%, throttled 76% of periods; during: CPU 93%, throttled 68% of periods; after: CPU 97%, throttled 76% of periods

## Data check after the run

- Overlapping confirmed reservations on a charger: 0
- Idempotency keys used by more than one reservation: 0
- Confirmed reservations in the database: 8019
- **PASS**

Recovery needed no manual action: the script only injected the failure and watched the ready-replica count.
