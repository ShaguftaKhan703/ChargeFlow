# Current security controls and evidence

The prototype trusts the laptop user, Docker/Kubernetes administrators, seed
operator and local processes. See [the boundary](architecture-current.md).
Internal HTTP and PostgreSQL are unencrypted. No user authentication, tenant
isolation, service identity, TLS or NetworkPolicy is claimed.

| Asset | Actor / crossed boundary | Specific threat | Control / owner | Accepted/refused evidence | Uncovered |
|---|---|---|---|---|---|
| User email / bookings | Compromised Station → PostgreSQL | Station reads email or changes reservations | Restricted `station_svc` grants / Shagufta | `results/shared-checks/station-privileges.txt`: station reads/status update accepted; email read/reservation update refused | Admin bypass; unauthenticated local HTTP callers |
| Station lookup / database | Client → Nginx → Station | SQL-like text supplied as a station ID | Typed integer path and parameterized SQL / Shagufta | `results/shared-checks/security-http.json`: integer ID accepted; SQL-like path refused with 422 | One input-path check is not a full injection audit; valid IDs remain readable |
| Charger time reservation | Faulty/retrying caller → Reservation | Overlap or keyed replay produces duplicate bookings | Exclusion/unique constraints and idempotency / Evan | `results/reservation-checks/functional-tests.txt`: adjacent booking accepted, overlap refused, same-key replay returns original; `privileges.txt`: reads/status changes accepted, charger changes/deletes refused | Unkeyed/new-key requests are new operations; no authenticated ownership check |

Queue setup consumes the grants in `scripts/create-queue-db-role.sh`. The
separate `database/queue-role.sql` is not automatically applied. The former
limits user reads to ID/name; the latter grants table-wide reads. Keerthy owns
reconciling those grant sets and capturing Queue accepted/refused operations.

| Secret | Location / delivery | Readers and rotation |
|---|---|---|
| Development DB password | Ignored `.env`; Compose environment | Laptop file readers and Docker administrators. Change the actual initialized DB login and recreate containers; `.env` changes alone do not rotate the database. |
| Bootstrap DB password | `postgres-secret`; env at pod startup | Principals with Secret get/list/watch, relevant exec access, node/cluster admins. ALTER the actual role as well as changing the Secret. |
| Service DB passwords | `station-db-secret`, `reservation-db-secret`, `queue-db-secret`; SecretKeyRef env | Trusted admins, relevant Secret/exec principals, each service process. Distinct credentials and scoped grants. |

Setup generates/reuses Secrets, sends passwords to psql on stdin, and redacts
helper output. Values are not image build arguments or copied into images.
Secret base64 encoding is not encryption; no custom RBAC or encryption-at-rest
claim is made. Check `kubectl auth can-i get secrets -n chargeflow` and review
RoleBindings. Never capture values as evidence.

Rotation procedure: plan a maintenance window, pause load, record healthy
probes, privately generate a replacement, ALTER the matching DB role and update
the Secret without exposing it in shell history, rolling-restart the affected
Deployment, then check readiness, a fresh DB connection, an intended operation,
and an unrelated operation refused. Existing pooled connections can stay
authenticated. Keep the old credential privately until the transition is
verified. This is a procedure, not measured zero-downtime rotation; optional
Part K requires separate evidence.
