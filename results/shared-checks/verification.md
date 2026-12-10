# Shared integration verification ? December 1, 2026

Historical snapshot: the statements below describe December 1, not the later
application. Current evidence and the status of previously pending work are
indexed in docs/report-readiness.md. Retain the measurements below with their
original version, machine and scope.

Working tree at that time was based on commit d90a89e9b3aa1cd1d360ef6bf7994ba8a01f87cd; fixes and configuration were not yet committed.

- Full backend suite on disposable Docker services and tmpfs PostgreSQL: **90 passed**. See `isolated-integration.txt`. This uses the development shared DB identity, not proof of Kubernetes role isolation.
- Pinned-image Kubernetes startup succeeded; all three migrations recorded, synthetic identities verified, two replicas per API and one frontend/PostgreSQL. See `startup-probes.txt` and baseline/images.json.
- Deployed Reservation API plus browser suite: **23 passed, 1 skipped**. The queue-mutating live browser scenario was deliberately disabled; read-only Kubernetes browser checks ran. See `live-ui-reservation.txt`.
- Station role checks: all eight passed; see `station-privileges.txt`.
- HTTP input check: integer station accepted (200), SQL-like station ID refused (422); see `security-http.json`.
- Existing queue users 2 and 3 were preserved during the accepted measurement. Own new bookings were cancelled and equipment statuses restored.

## Test safety finding and correction

The initial live integration run had 83 passing and four failing tests because station 1 already contained a waiting driver. The old suite assigned that driver before its smoke test checked the empty-queue precondition. The test-created reservation 77 was cancelled; queue entry 7 was restored to waiting with its claim cleared. The test's own queue entry 9 was cancelled. No queue entry or database volume was deleted. The failed output is retained in integration.txt.

Live tests now refuse waiting OR assigning entries at station 1 before starting. This refusal was observed on the existing queue. New safety tests cover refusal/acceptance. Use scripts/check_combined.py for full testing while demo records exist; the preflight is not a concurrency lock.

## Probe finding and accepted baseline

The first resource capture was rejected because PostgreSQL restarted under a one-second liveness timeout. Its partial dashboard/client logs and Kubernetes events remain in baseline-probe-restart/. No stable resource/cost summary is claimed for it.

PostgreSQL now has a 3s readiness timeout and 5s/six-failure liveness. APIs have 5s readiness and 3s liveness timeouts. The accepted 75s workload used 18 idle synthetic identities, excluding users 2 and 3; the existing task mix was unchanged. No pod identities or restart counts changed during the accepted resource capture.

Common measurement window: 46.39s; 2171 client requests, 46.80 requests/s, zero unexpected client failures. CPU: 1.9892 total cores. Memory: 0.3002 GiB, mean of two cgroup snapshots including cache. Per-instance CPU/memory/network and API metrics are saved in baseline/resources.json and dashboard.csv.

**This laptop missed the Reservation latency SLO:** 325 of 664 Reservation requests in the common window were bad (500ms or slower), versus a budget of six. There were no unexpected HTTP failures in that window. This is a different machine, user count and probe configuration from Evan's recorded passing runs; do not substitute their latency/SLO numbers for this run. Lowering offered work or improving performance needs its own measurement; no performance fix is claimed by longer probe timeouts.

Usage-based reference cost: USD 0.00048584/1,000 client requests. Illustrative requested-capacity compute: USD 0.00124537/1,000 at this rate. Neither is an actual cloud bill. See baseline/cost.md and docs/cost-and-tenancy.md for prices, formulas and exclusions.

## Remaining team work

- Keerthy: full store-outage restore, complete RTO and data-loss/RPO evidence, Queue in-flight shutdown verification, reconcile alternate Queue grant files.
- Team: capture a live dashboard screenshot and rehearse required failure/scaling demonstrations on the presentation laptop.
- Evan: align documented SLO window with the analyzer's two-second end exclusion; describe measured 0.5?1.6% throttling as near-zero rather than zero.
- Final submission: choose/tag the submitted commit and prepare the separately deferred report/disclosure. No report or submission tag was created here.
