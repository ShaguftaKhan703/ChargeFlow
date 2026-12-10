# Delivery, tenancy and measured cost

## Responsibility boundary

The consumer-facing model would be **SaaS**: an EV driver uses the UI/API and
manages charging requests, not machines, databases, backups or upgrades. The
team manages the application and its operation. Docker/Kubernetes are
implementation choices, not the delivery model received by the driver. This
local demo has no cloud invoice; electricity/depreciation were not measured.

The current tenant is one charging-network operator, containing stations and
drivers. A driver is a user within that tenant. Email/password sessions and
user-ownership checks now authenticate individual drivers, but do not provide
operator-level tenant isolation. No tenant columns or row-level operator
isolation exist. A second operator needs authenticated tenant identity,
tenant ownership across all domain tables, scoped queries/constraints and
cross-tenant refusal tests. Separate databases/deployments per operator are
another option, with higher overhead. Neither is implemented here.

## Measurement and reproduction

`python scripts/measure_local.py` runs the existing proposal task mix for 75s,
captures the dashboard and 45s of per-pod resources, restores charger statuses
and cancels its own new bookings. It excludes users with active queues, so
manual entries are preserved. Run only while other clients are idle. Archive
the previous capture before repeating; completed resources are not overwritten.

Evidence: `results/shared-checks/baseline/resources.json`, `dashboard.csv`,
`requests.csv`, and `summary.json`. Use this run's actual user count and rate,
not Evan's different 20-user experiment. CPU is cgroup usage delta / elapsed
time. Memory is the mean of two cgroup snapshots, including cache, not a peak
or an RSS average. Interface bytes exclude loopback but include internal calls
and monitoring. Summing pod bytes counts multiple service hops, not internet
egress. The generated per-instance table is in `results/shared-checks/baseline/cost.md`.

This is the saved December 1 resource capture of the older application. The
later login/session checks, timed dispatcher, eligibility calls and backup job
are additional work not priced by that capture. Do not label this number as a
fresh benchmark of the final authenticated application. The restore validation
is a separate synthetic experiment and supplies no replacement cost figure.

## Dated prices and models

Checked **December 1, 2026** using the public Linux/x86 **US East (N. Virginia)**
examples on [AWS Fargate pricing](https://aws.amazon.com/fargate/pricing/):

| Resource | Reference unit price |
|---|---:|
| CPU | USD 0.000011244 per vCPU-second |
| Memory | USD 0.000001235 per GiB-second; AWS defines its GB as 1024³ bytes |
| Network for this local run | USD 0 per GB billed cloud transfer; measured app traffic stays on the laptop |

For N requests over a common window T seconds, the usage reference is
`1000/N × T × (sum(mean cores) × CPU price + sum(mean GiB) × memory price)`.
The computed value is in `summary.json`. This prices observed utilization;
**it is not a Fargate invoice**. Fargate prices requested capacity, duration
and valid task sizes. [Pricing details](https://aws.amazon.com/fargate/pricing/)

An illustrative capacity comparison uses six API tasks at 0.5 vCPU / 1 GiB,
one frontend at 0.25 vCPU / 0.5 GiB, and PostgreSQL at 1 vCPU / 2 GiB. Total:
**4.25 vCPU and 8.5 GiB requested**, using published valid task sizes and
rounding memory above current limits. Compute-only hourly cost is
`3600 × (4.25 × 0.000011244 + 8.5 × 0.000001235)` USD. Divide by measured client
requests/hour and multiply by 1000. The generated cost table gives that result.

This is neither a recommended database hosting design nor a full cloud quote.
It excludes persistent storage, backups, logs, public IPs, host/control-plane
overhead and remote egress. Off-laptop clients require measurement of boundary
payload bytes and pricing of the actual route; pod TX totals cannot substitute.

## Ten times

[Measured scaling](experiments.md) identifies PostgreSQL CPU as the next limit
after Reservation scales out. It is the candidate dominant single resource at
10× under the same schema, mix, pools and per-request work. Nearly one core at
the current cap extrapolates to roughly ten cores of database CPU demand, not
demonstrated capacity or a priced production machine.

Linearity breaks at connection limits, hot-charger contention, growing history,
changed conflict rates and primary capacity. At equal unit rates, combined
application CPU can cost more than the one database component. Higher per-core
prices for a larger database must be supported by actual instance prices.
Station pooling remains an unmeasured possible optimization, not a demo prerequisite.
