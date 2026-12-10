# Current security controls and evidence

Updated December 9. Driver sessions now authenticate private HTTP operations.
The laptop user, seed operator, Kubernetes/Docker administrators and trusted
maintenance tools remain privileged. Internal HTTP/PostgreSQL and local
browser HTTP are unencrypted. Multi-operator tenant isolation, NetworkPolicy,
custom cluster RBAC and encryption-at-rest are not claimed.

The client reaches Nginx; private requests cross into the API boundary. Queue
asks Reservation to validate a session and to check booking eligibility.
Queue/maintenance requests use a runtime service credential. Reservation owns
passwords, sessions and charger assignment. Equipment changes require the
service credential. Database roles are separate from browser identity.

| Asset | Actor / crossed boundary | Specific threat | Control / owner | Accepted/refused evidence | Uncovered |
|---|---|---|---|---|---|
| A driver's booking and queue entry | Another driver crossing browser → API | Cancel another driver's reservation or remove them from the queue by changing an ID | Server-side session and ownership checks in Reservation/Queue; service owners Evan/Keerthy, shared authentication integration Shagufta | Current authentication tests create an own booking/queue request successfully; foreign cancel/read/leave refused with 403/404; expired/revoked sessions receive 401 | Cluster administrators and holders of the trusted service key have broader access; email verification/password reset absent |
| Account session and password | Cross-site caller or credential attacker → account APIs | Forge a cookie-authenticated mutation or repeatedly guess a password | HttpOnly, SameSite=Strict eight-hour revocable sessions; custom mutation header with no cross-origin CORS; salted PBKDF2-SHA256 at 600,000 iterations; login throttles; Reservation owner/shared auth integration | Login/signup and authenticated mutations accepted; missing/cross-site headers refused with 403; repeated failed login reaches 429; logout/expiry blocks cookie replay | Local HTTP lacks TLS; no MFA; rate limits are not a complete anti-abuse system |
| User credentials and session records | Compromised Station/Queue crossing API → PostgreSQL | Read another service's password hashes or sessions, or change unrelated tables | Distinct least-privilege station_svc / reservation_svc / queue_svc credentials; service owners and shared setup | Follow-up recovery.json captures intended SELECTs accepted and forbidden password/session/equipment operations refused using each real service role, before and after restore | PostgreSQL superuser, host/node administrators and backup readers remain trusted |
| Charger assignments | Retrying/faulty caller → Reservation | Apply one assignment twice or overlap confirmed bookings on a charger | Unique operation ID and PostgreSQL range exclusion; Reservation/Evan | Current tests and recovery idempotency marker send the same operation ID twice, receive the same reservation ID, and count one stored row; overlaps refused | A new key is a new operation; global cross-service transactions are not provided |

Current test output and per-role accepted/refused results are indexed in
[report-readiness.md](report-readiness.md). The earlier Station privilege and
input-validation files remain historical evidence; they do not prove the newer
authentication controls. Functional security checks are not a penetration test.

Both Queue grant sources now limit users to ID/name. Queue cannot read
password hashes or sessions. Reservation's role legitimately reads account
credentials, creates users, and manages sessions/throttles; it cannot change
charger equipment or Queue's records. Do not use the old statement that
Reservation cannot read email, or that Queue has table-wide user access.

| Secret | Location / runtime delivery | Who can read it / rotation |
|---|---|---|
| Development DB password | Ignored .env; Compose environment | Local file readers, Docker admins and relevant processes. ALTER the initialized DB login and recreate clients; editing .env alone does not rotate it. |
| Bootstrap DB password | postgres-secret; SecretKeyRef environment | Authorized Secret readers, exec/node/cluster admins and backup job. Update the real DB role as well as the Secret. |
| Service DB passwords | Separate station-db-secret, reservation-db-secret and queue-db-secret | Corresponding service process and trusted administrators; rotate each actual DB login and its Secret together. |
| Internal service key | Ignored .env and service-auth-secret; injected at runtime into APIs | Service/maintenance processes and trusted admins. Coordinate replacement across Station, Reservation and Queue; a dual-key zero-error transition is not implemented. |
| User passwords | Salted adaptive hashes in Reservation-owned users table | Reservation role and privileged DB/backup operators; no plaintext password is stored by the application. The demo helper prompts privately and does not print a password. Test-fixture passwords are synthetic. |
| Session tokens | Browser HttpOnly cookie; only SHA-256 token digest stored in PostgreSQL | Browser sends cookie automatically; Reservation validates it; logout deletes its server record. Cookies are not stored in localStorage. |

Setup passes DB passwords to psql over stdin and redacts its output. Values
are not build arguments or copied into runtime images. Secret base64 encoding
is not encryption. Inspect Secret permissions without printing values.
Production HTTPS would require AUTH_COOKIE_SECURE=true; local HTTP keeps it
false so localhost cookies work.

Rotation remains a documented maintenance procedure, not measured zero-error
rotation: record healthy probes, privately generate a replacement, update the
actual login/key and runtime Secret, restart affected consumers, then check
readiness, an intended operation and an unrelated operation refused.
Optional Part K rotation credit is not claimed. Never put real credentials,
session cookies, database dumps or Secret values into the report appendix.

The current demo helper/README no longer contain the old public sample account
password. Existing local account passwords were not rotated, and historical
Git revisions still contain that sample. Do not describe removal from current
files as secret rotation or history scrubbing.
