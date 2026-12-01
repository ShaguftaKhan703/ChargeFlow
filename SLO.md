# ChargeFlow service-level objective (proposed: team to confirm)

**Indicator.** Of all Reservation API requests the load generator sends through
the frontend (`/api/reservation/*` on `http://127.0.0.1:18081`), the share that
receive an *expected* answer in under **500 ms**, measured at the client.

- Expected answer: any 2xx, or HTTP 409. A 409 is a correct business outcome
  (the charger or station is already booked for that time, or a status change
  is no longer allowed), not a service failure.
- Bad request: no response (dropped connection, timeout), any 5xx, any
  unexpected 4xx, or an expected answer that took 500 ms or longer.

**Target.** 99% good.

**Window.** One experiment run, excluding the first 10 seconds of load
(warm-up). With the defaults that is about 140 seconds.

**Error budget.** 1% of the Reservation requests in the run. For example, a
run with 12,000 Reservation requests may have at most 120 bad ones. The
experiment report gives the exact count, how many fell during the injected
failure, and the share of the budget used.

**Why this indicator.** It is measured at the client, so it counts the
requests a crashed instance drops, which the servers' own `/metrics` cannot
see. It covers availability and latency in one number, and it separates
booking conflicts from failures. 500 ms is about five times the
Reservation p99 observed at normal load (about 100 ms with 20 users), so it
tolerates normal variation but catches real slowdowns.

**How to check a run.**

```
python scripts/experiment.py failure      # or: scale --from 1 --to 3
python scripts/experiment.py report results/<run-folder>   # recompute later
```

The report ends with `Objective MET` or `Objective MISSED`. The threshold and
target can be changed with `--slo-ms` and `--slo-target` if the team agrees
on different values.
