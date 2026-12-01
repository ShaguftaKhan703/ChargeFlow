# Measured local resource and cost reference

Users: 18. Window: 46.39s. Client requests: 2171. Rate: 46.80/s.
Unexpected client failures in window: 0.

| Pod | CPU cores | Memory MiB (two samples) | RX KiB/s | TX KiB/s |
|---|---:|---:|---:|---:|
| chargeflow-frontend-64d6b97db-59fzk | 0.0603 | 11.70 | 57.19 | 76.98 |
| postgres-0 | 0.9924 | 46.54 | 74.56 | 93.94 |
| queue-service-5d7484c787-2pdpj | 0.0641 | 36.87 | 11.51 | 11.55 |
| queue-service-5d7484c787-rfswd | 0.0616 | 36.57 | 11.17 | 11.23 |
| reservation-service-cbcb87b49-65s8p | 0.1939 | 51.66 | 23.52 | 23.32 |
| reservation-service-cbcb87b49-rrfhl | 0.2103 | 53.05 | 25.07 | 24.65 |
| station-service-7f4c57b4fb-z7cdv | 0.2054 | 35.55 | 42.13 | 33.69 |
| station-service-7f4c57b4fb-zwwzg | 0.2011 | 35.43 | 41.28 | 33.09 |

Observed CPU: 1.9892 cores; observed cgroup memory: 0.3002 GiB.
Usage-based reference: USD 0.00048584 per 1,000 client requests.
Illustrative requested-capacity compute: USD 0.209824/hour, or USD 0.00124537 per 1,000 client requests at this rate.

Rates, formulas, exclusions, tenant boundary and 10x limitations: docs/cost-and-tenancy.md.
Network is all non-loopback interface traffic, including internal hops/monitoring, not billable internet bytes.
No pods changed or restarted during the accepted capture. Original active queue entries and charger statuses were preserved.

Local Reservation SLO common window: {"requests": 664, "bad": 325, "budget": 6, "met": false}. Zero HTTP failures does not imply the latency objective was met.
