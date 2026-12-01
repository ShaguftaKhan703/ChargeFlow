# Experiment report: 20261130-204301-scale-1-to-3

## Timeline

| t (s) | event | detail |
|---|---|---|
| -5.1 | prepare | scaling reservation-service to 1 |
| 0.0 | load-start | users=20 booking_date=2030-06-01 replicas=1 |
| 120.0 | scale | 1 -> 3 |
| 126.4 | scaled | ready=3/3 |
| 300.4 | load-end | locust exit=0 |
| 302.7 | queue-cleanup | left=0 |
| 302.9 | data-check | overlapping_confirmed_pairs=0 duplicate_assignment_ids=0 confirmed_reservations=8471 |

## Before / during / after (client side, through the frontend)

Phases skip the first 10s of load; "during" runs from the change until 10s after recovery/readiness.

| phase | seconds | requests | req/s | failed | fail % | p50 ms | p99 ms | Reservation req | Res. failed | Res. p50 | Res. p99 | 409s (expected) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| before | 110 | 38990 | 354.4 | 0 | 0.00 | 6.2 | 214 | 11677 | 0 | 50 | 265 | 4077 |
| during | 16 | 5883 | 357.8 | 0 | 0.00 | 7.7 | 226 | 1779 | 0 | 23 | 280 | 595 |
| after | 162 | 60351 | 372.8 | 0 | 0.00 | 9.6 | 154 | 17764 | 0 | 14 | 172 | 6181 |

Failed requests by HTTP status (0 = no response):

- before: none
- during: none
- after: none

## SLO and error budget (see SLO.md)

Indicator: share of Reservation API requests answered with 2xx or an expected 409 in under 500 ms. Target 99% over the run.

- Reservation requests in the run: 31220
- Good: 31216 (99.987%)
- Bad: 4 (failed: 0, slow but answered: 4)
- Error budget: 312 requests (1% of 31220)
- Budget used: 1.3%
- Bad requests in the "during" phase: 0
- **Objective MET**

## Reservation pods (server side)

| phase | pod | requests served | CPU % of a core | CPU-throttled periods % | restarts |
|---|---|---|---|---|---|
| before | reservation-service-6868776f9-lwhfs | 11462 | 49 | 84 | 1 |
| during | reservation-service-6868776f9-9cncp | 361 | 10 | 0.0 | 0 |
| during | reservation-service-6868776f9-lwhfs | 1273 | 34 | 49 | 1 |
| during | reservation-service-6868776f9-nr4px | 341 | 9.4 | 0.0 | 0 |
| after | reservation-service-6868776f9-9cncp | 6036 | 18 | 1.4 | 0 |
| after | reservation-service-6868776f9-lwhfs | 5873 | 18 | 0.5 | 1 |
| after | reservation-service-6868776f9-nr4px | 5859 | 18 | 1.6 | 0 |

CPU and throttling come from each pod's cgroup (limit 500m = 50% of a core). Requests a crashed process was serving are not counted server side; see the client-side table.

Shared components (possible limits):

- chargeflow-frontend: before: CPU 7%, throttled 0% of periods; during: CPU 8%, throttled 1% of periods; after: CPU 9%, throttled 1% of periods
- postgres: before: CPU 85%, throttled 30% of periods; during: CPU 94%, throttled 71% of periods; after: CPU 99%, throttled 94% of periods

## Data check after the run

- Overlapping confirmed reservations on a charger: 0
- Idempotency keys used by more than one reservation: 0
- Confirmed reservations in the database: 8471
- **PASS**
