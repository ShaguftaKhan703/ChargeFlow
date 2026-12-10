# Report preparation: evidence index and boundaries

Prepared December 9, 2026. This is a writing aid and evidence inventory, not the
six-page team report. The team chose to use the saved repository performance
results. New checks below are explicitly follow-up validation; none is claimed
to have occurred during the in-class demo.

Submission candidate tag: **report-ready-2026-12-09**. Obtain its full SHA with
git rev-parse "report-ready-2026-12-09^{commit}" and use that commit value plus the tag on the
PDF's first page. The report-preparation commit contains the measured runtime
sources, configuration, evidence and documentation. The new runner records its
base commit f0e62a3 and dirty source status honestly; API image content hashes
identify the build, including the Queue shutdown change. Do not call it a clean
measurement of f0e62a3 alone.

## Evidence groups: keep the versions separate

| Group | Version / workload | What it supports |
|---|---|---|
| November 30 Reservation experiments | Saved settings identify base 4508a4e, dirty=true, individual image tags, 20 closed-loop Locust users and proposal mix | Earlier crash/graceful-removal/scaling behavior; before/during/after metrics and data checks |
| December 1 local baseline | Saved d90a89e-based dirty tree, 18 idle users, 46.39s common measurement window | That laptop's per-instance CPU/memory/network and reference cost; its Reservation SLO was missed |
| December 9 validation | Current runtime image tags/digests and restricted service DB identities in verification.json | 114 backend tests, 22 browser tests, current ownership/security controls, Queue SIGTERM and full disposable-store recovery |
| December 9 backup scheduling | Actual local Kubernetes CronJob and dedicated backup PVC | A manually triggered valid dump plus automatically completed scheduled jobs; nominal recovery-point policy |

The newer authentication, timed dispatcher, eligibility calls and backups add
work absent from the older benchmarks. Current-build performance/SLO is not
established by the functional checks. A wrong prediction or missed SLO must be
reported with its evidence, not silently replaced by a different machine's run.

## Parts A–J writing map

| Part | Evidence / material to use | Writing requirement / limitation |
|---|---|---|
| A: system, ownership, decisions | architecture-current.md, README team table, security-current.md | Two-sentence system description, diagram with protocols/client boundary, per-service owner/instances/state/calls/retries; explain technology costs and post-proposal changes |
| B: failure | ../results/20261130-203254-failure-crash/; experiments.md section 4.1 | Original hypothesis, measurements before/during/after, data check, prediction comparison, and five-heading postmortem; this is the saved earlier build |
| C: scaling/redundancy | ../results/20261130-204301-scale-1-to-3/; experiments.md 4.3; architecture failure-cost table | 1→3 replicas, throughput/p99/errors/CPU and actual per-instance traffic. PostgreSQL and frontend remain single replicas, so state their loss costs and partial redundancy honestly |
| D: observability/SLO | SLO.md; saved experiment summaries; archived dashboard snapshot and CSV | Correct window is load-start+10 through load-end−2. Distinguish expected 409s from errors. Do not mix the passing old Reservation run with the later laptop's missed objective |
| E: state/retries/idempotency | current API tests; recovery.json idempotency section; architecture consistency table | Same operation ID was sent twice, same reservation returned, one stored row; zero overlapping confirmed charger bookings. Operation ID is not an authentication credential |
| F: recovery | BACKUP_RESTORE.md; new recovery.json; backup-schedule-20261209.json | Full isolated RTO 16.763s; two acknowledged post-backup writes lost; eight table digests matched. Nominal 300s+observed-copy policy is conditional, not universal zero loss |
| G: trust/security | security-current.md; new auth tests and per-role accepted/refused operations | One page: at least three resource-specific threats, boundary/actor/control/owner, an accepted and a refused operation, uncovered limits; never show credential values |
| H: delivery/tenancy/cost | cost-and-tenancy.md; baseline/resources.json and cost.md; saved scaling bottleneck | One page: SaaS responsibility boundary, one operator tenant, measured older utilization and dated price assumptions, cost/1,000 requests, PostgreSQL 10× argument and nonlinearity limits |
| I: reproducibility | README startup, versioned manifests, seed verification, workload/experiment scripts, runbook-one-page.md | One command; pinned images; locations of seed/load/failure/scale/backup/restore; health and shutdown behavior. Full recovery uses a private test store |
| J: delivery/team | README responsibilities; contributions.txt; candidate SHA/tag | Complete first page, actual ownership and contribution history, page limits, and truthful AI disclosure |

Useful saved numbers, with scopes:

- Earlier crash run: Reservation p99 136→320→153 ms; five 503 responses during
  the injected phase; zero confirmed overlaps/duplicate assignment IDs. The
  whole SLO window had 16 bad / 36,718 requests, budget 367: 4.4% used.
- Earlier 1→3 scaling: all-service throughput 354→373 req/s; Reservation p99
  265→172 ms; each replica handled about one third of traffic. Throttling fell
  sharply but was not zero (0.5–1.6%). PostgreSQL became the measured CPU limit.
- Later laptop baseline: 325 / 664 Reservation requests missed the indicator,
  budget six. Zero unexpected HTTP errors does not mean the latency SLO passed.
- New restore: 16.763s includes store replacement, 0.488s restore command,
  client restart, table/record/session checks and role checks. It used a small
  disposable Docker store without Kubernetes resource limits. It is not a
  new Kubernetes recovery promise or a replacement for the original demo.
- Confirmed Queue SIGTERM: the separate shutdown-confirmed/queue-shutdown.json
  records signal delivery before the blocked write was released. The write
  returned 201, was stored once, and the process exited 0. Response followed
  signal confirmation by 0.021s (0.113s from starting the signal command).
  This is Docker evidence, not Kubernetes preStop routing or all conditions.
- Live backup template: copy/validation 1.594844s; nominal interval+copy 301.59s
  under timely successful jobs. Scheduling/pod-start delays, failed jobs,
  capacity and loss of the same laptop can increase the gap. Automatic jobs
  at 22:15 and 22:20 UTC completed successfully in the saved observation.

## Suggested numbered appendix items

1. Current architecture diagram and service/owner/retry table.
2. Original hypothesis and saved crash timeline/measurements/data check.
3. Saved scaling table, per-instance request counts and CPU observations.
4. Dashboard view: ../results/shared-checks/report-ready-20261209/dashboard-snapshot.txt
   and original baseline/dashboard.csv. Display the archived view in a terminal
   when taking the appendix screenshot; label it as the December 1 capture.
5. Baseline resources.json, summary.json and cost.md with formulas/exclusions.
6. New backend-tests.txt (114 passed), browser-tests.txt (22 passed), screenshots
   and verification.json in ../results/shared-checks/report-ready-20261209/.
7. recovery.json: operation ID/replay, stored-copy count and consistency checks.
8. recovery.json: outage, restore, all table digests and lost-write markers.
9. ../results/shared-checks/backup-schedule-20261209.json and backup manifest.
10. Security accepted/refused test output and before/after service-role checks.
11. runbook-one-page.md, with the final PDF layout checked to stay one page.
12. New contributions.txt plus the actual team ownership table.

Queue shutdown's stronger signal-ordering proof is in
../results/shared-checks/report-ready-20261209-shutdown-confirmed/queue-shutdown.json.
Use it instead of the older stop-command timing embedded in recovery.json.
The intervening shutdown-only attempt that did not observe its waiting request
is retained with passed=false; it is not successful shutdown evidence. The
subsequent test refreshes PostgreSQL activity snapshots and confirms delivery
before releasing the write. These are test-protocol corrections, not a new
application latency benchmark.

Every graded body claim/number needs an explicit numbered appendix pointer.
Do not expect the professor to search the appendix for supporting evidence.
Do not include the private database archive, password values, session cookies,
Service keys, or Secret data as proof.

## Final report assembly checklist — team actions, not code claims

- One team PDF, named with the team name; first page lists all members,
  repository URL, full submitted commit SHA and tag.
- Verify the professor can access the repository and submitted tag; a successful
  push does not prove another account's permissions on a private repository.
- At most six body pages: four for A–F/I/J together, one for G, one for H;
  font at least 11pt. Evidence-only numbered appendix has no page limit.
- Add actual in-class demo observations only if the team retained them;
  rehearsal/follow-up logs do not prove an in-class live demonstration occurred.
- Include the five postmortem headings: timeline, detection, impact, recovery,
  and what to change. Explain differing/missed predictions and SLO results.
- Suggested truthful AI line: “OpenAI Codex assisted with implementation,
  debugging, testing and repository documentation.” Add report-writing use if
  the team later uses AI for that as well.
- Optional Part K is not required; no extra-credit secret rotation,
  autoscaling, zero-error rollout or replicated-store claim is made here.
- Professor's stated deadline: December 10, 2026, 11:59 PM Pacific.

The report itself and the team's actual demo/individual answers are not created
or certified by this preparation. The repository evidence is ready to cite
within the boundaries above.
