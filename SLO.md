# ChargeFlow service-level objective (Reservation)

**Indicator.** The share of Reservation API requests that receive an
*expected* answer in under **500 ms**, measured at the client. The requests are
those the load generator sends through the frontend (`/api/reservation/*` on
`http://127.0.0.1:18081`).

- Expected answer: any 2xx, or HTTP 409.
- Bad request: no response (a dropped connection or a timeout), any 5xx, any
  other 4xx, or an expected answer that took 500 ms or longer.

**Target.** 99% good.

**Window.** From the recorded `load-start + 10s` through `load-end - 2s`.
The first ten seconds are warm-up; the final two seconds are excluded by the
analyzer to avoid a partial tail. An exactly 300-second event interval gives
a 288-second window. Use each run's actual event timestamps, not a rounded
duration, when reproducing its request count and error budget.

**Error budget.** 1% of the Reservation requests in the window. For
example, a run with 25,000 Reservation requests may have at most 250 bad ones.
Each report gives:

- the exact count of bad requests;
- how many fell in the injected-failure phase;
- the share of the budget used.

## How expected conflicts (409) are treated

A 409 counts as **good**, because it is the correct answer to the request.
Reservation returns 409 for documented business conflicts, including:

- The charger is already booked for that time.
- No charger at the station is free for that time.
- An `assignment_id` / `Idempotency-Key` was reused with different details.
- A status change is not allowed (for example, cancelling a completed
  reservation).
- A keyed automatic assignment would duplicate the driver's confirmed
  reservation at the same station and overlapping time (added after the
  November 30 experiments).

Each 409 means the request was handled and the database refused an invalid
change. That is the system doing its job, not failing. If 409s were counted as
bad, the indicator would measure how contended the load generator's booking
calendar is, not how healthy the service is. Under demo load, about 60% of
booking attempts conflict. In the Nov 30 dry run it was 3,035 of 4,886
`POST /reservations`.

Counting 409 as good could hide a bug that returns false conflicts. Three
checks guard against that:

1. **Conflicts are reported separately.** The client-side request log marks
   each 409 as `conflict`, not `ok`. The report shows the 409 count for each
   phase, and Locust writes a per-operation conflict CSV. A jump in conflicts
   at the same load would show up.
2. **Functional tests show that 409 happens only when it should**
   (`tests/test_reservations.py`). Back-to-back bookings are accepted.
   Cancelling or completing a booking frees its slot. A booking that overlaps
   another is refused. The same idempotency key with the same details returns
   the original reservation, not a 409.
3. **A data check after every run** proves the other direction: the conflicts
   that were *not* returned did not let a double booking through. It looks for
   zero overlapping confirmed reservations and zero reused idempotency keys.

A 409 is also a fast path: it is decided by one constraint check in
PostgreSQL. It still has to arrive under 500 ms to count as good.

## Why this indicator

- **It is measured at the client.** It counts the requests a crashed instance
  drops, which the servers' own `/metrics` cannot see.
- **It covers availability and latency in one number**, and it keeps
  conflicts separate from failures.
- **The 500 ms threshold** is about twice Reservation's normal p99 at demo
  load: 130–270 ms with 20 users, depending on the replica count, in the Nov 30
  runs. It tolerates normal variation and the slowdown while one replica
  carries the load (320 ms). It still catches a real failure, such as a pod
  that is stuck or has lost its connection pool.
- **A 99% target** leaves room for the short burst of failures a replica
  crash causes. A run that also spends that budget on slow requests misses
  the objective.

Station and Queue are measured by the same request log and appear in the same
report tables. The objective is set only for Reservation, the service owned by
the person running the experiments.

## How to check a run

```
python scripts/experiment.py failure      # or: scale --from 1 --to 3
python scripts/experiment.py report results/<run-folder>   # recompute later
```

The report ends with `Objective MET` or `Objective MISSED`. To change the
threshold or the target, use `--slo-ms` and `--slo-target`. A changed value
should be recorded in this file.
