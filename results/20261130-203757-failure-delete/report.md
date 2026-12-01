# Experiment report: 20261130-203757-failure-delete

## Timeline

| t (s) | event | detail |
|---|---|---|
| 0.0 | load-start | users=20 booking_date=2033-10-01 replicas=2 |
| 120.0 | inject | mode=delete pod=reservation-service-6868776f9-2rfkl |
| 120.1 | replica-lost | ready=1/2 |
| 126.1 | recovered | ready=2/2 |
| 300.3 | load-end | locust exit=0 |
| 302.7 | queue-cleanup | left=0 |
| 302.9 | data-check | overlapping_confirmed_pairs=0 duplicate_assignment_ids=0 confirmed_reservations=8244 |

## Before / during / after (client side, through the frontend)

Phases skip the first 10s of load; "during" runs from the change until 10s after recovery/readiness.

| phase | seconds | requests | req/s | failed | fail % | p50 ms | p99 ms | Reservation req | Res. failed | Res. p50 | Res. p99 | 409s (expected) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| before | 110 | 47237 | 429.3 | 0 | 0.00 | 6.6 | 113 | 14063 | 0 | 11 | 162 | 4918 |
| during | 16 | 6393 | 397.4 | 0 | 0.00 | 6.8 | 176 | 1856 | 0 | 14 | 250 | 627 |
| after | 162 | 69199 | 426.8 | 0 | 0.00 | 7.0 | 89 | 20444 | 0 | 12 | 134 | 7226 |

Failed requests by HTTP status (0 = no response):

- before: none
- during: none
- after: none

## SLO and error budget (see SLO.md)

Indicator: share of Reservation API requests answered with 2xx or an expected 409 in under 500 ms. Target 99% over the run.

- Reservation requests in the run: 36363
- Good: 36363 (100.000%)
- Bad: 0 (failed: 0, slow but answered: 0)
- Error budget: 363 requests (1% of 36363)
- Budget used: 0.0%
- Bad requests in the "during" phase: 0
- **Objective MET**

## Reservation pods (server side)

| phase | pod | requests served | CPU % of a core | CPU-throttled periods % | restarts |
|---|---|---|---|---|---|
| before | reservation-service-6868776f9-2rfkl | 6979 | 27 | 5.1 | 2 |
| before | reservation-service-6868776f9-lwhfs | 7034 | 26 | 3.0 | 1 |
| during | reservation-service-6868776f9-2rfkl | 132 | 8.1 | 3.0 | 2 |
| during | reservation-service-6868776f9-jkh5x | 619 | 16 | 2.7 | 0 |
| during | reservation-service-6868776f9-lwhfs | 1381 | 34 | 30 | 1 |
| after | reservation-service-6868776f9-jkh5x | 10258 | 27 | 4.4 | 0 |
| after | reservation-service-6868776f9-lwhfs | 10182 | 26 | 2.7 | 1 |

CPU and throttling come from each pod's cgroup (limit 500m = 50% of a core). Requests a crashed process was serving are not counted server side; see the client-side table.

Shared components (possible limits):

- chargeflow-frontend: before: CPU 9%, throttled 0% of periods; during: CPU 8%, throttled 0% of periods; after: CPU 8%, throttled 0% of periods
- postgres: before: CPU 98%, throttled 80% of periods; during: CPU 95%, throttled 67% of periods; after: CPU 99%, throttled 86% of periods

## Data check after the run

- Overlapping confirmed reservations on a charger: 0
- Idempotency keys used by more than one reservation: 0
- Confirmed reservations in the database: 8244
- **PASS**

Recovery needed no manual action: the script only injected the failure and watched the ready-replica count.
