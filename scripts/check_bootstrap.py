"""Exercise fresh/repeated/legacy/partial schema setup in a disposable DB.

Uses a uniquely named Docker container with tmpfs storage. Does not connect
to either application database. Python stdlib and Docker only.
"""

import os
import secrets
import subprocess
import time

from dev import DATABASE, expand_sql


def main():
    name = "chargeflow-schema-check-" + secrets.token_hex(5)
    env = dict(os.environ, POSTGRES_PASSWORD=secrets.token_hex(24))
    created = False

    def run(*args, data=None, expected=0):
        result = subprocess.run(args, input=data, text=True, capture_output=True, env=env)
        if expected == 0 and result.returncode != 0:
            raise RuntimeError(result.stderr.replace(env["POSTGRES_PASSWORD"], "[redacted]"))
        if expected != 0 and result.returncode == 0:
            raise RuntimeError("Expected partial-schema setup to fail")
        return result.stdout.strip()

    def sql(database, text, expected=0):
        return run("docker", "exec", "-i", name, "psql", "-U", "chargeflow", "-d", database, "-v", "ON_ERROR_STOP=1", "-tA", data=text, expected=expected)

    try:
        run("docker", "run", "-d", "--name", name, "--tmpfs", "/var/lib/postgresql/data", "-e", "POSTGRES_PASSWORD", "-e", "POSTGRES_USER=chargeflow", "-e", "POSTGRES_DB=chargeflow", "postgres:16@sha256:9e2cf6287f25c3151f4c9421ccce2b17f3e60061c111a29165e0d2cdd9ff0a97")
        created = True
        for _ in range(60):
            check = subprocess.run(["docker", "exec", name, "pg_isready", "-U", "chargeflow"], capture_output=True)
            if check.returncode == 0: break
            time.sleep(1)
        else: raise RuntimeError("Disposable PostgreSQL did not become ready")
        bootstrap = expand_sql(DATABASE / "bootstrap.sql")
        sql("chargeflow", bootstrap)
        assert sql("chargeflow", "SELECT count(*) FROM schema_migrations") == "5"
        sql("chargeflow", "INSERT INTO users(name,email) VALUES ('Preserve me','preserve@example.com')")
        sql("chargeflow", bootstrap)
        assert sql("chargeflow", "SELECT count(*) FROM users") == "21"
        assert sql("chargeflow", "SELECT count(*) FROM stations") == "3"
        assert sql("chargeflow", "SELECT count(*) FROM schema_migrations") == "5"
        print("PASS: fresh schema and seed; repeat startup preserves records and runs migrations once.", flush=True)

        sql("chargeflow", "CREATE DATABASE legacy")
        legacy = "\n".join(expand_sql(DATABASE / path) for path in ("init.sql", "seed.sql", "migrations/001_queue_reservation_reliability.sql", "migrations/002_queue_assignment_times.sql"))
        sql("legacy", legacy)
        sql("legacy", bootstrap)
        assert sql("legacy", "SELECT count(*) FROM schema_migrations WHERE adopted") == "2"
        print("PASS: legacy manually applied migrations are detected and adopted.", flush=True)

        sql("chargeflow", "CREATE DATABASE partial")
        sql("partial", expand_sql(DATABASE / "init.sql") + expand_sql(DATABASE / "seed.sql"))
        sql("partial", "ALTER TABLE queue_entries ADD COLUMN assignment_id UUID")
        sql("partial", bootstrap, expected=1)
        assert sql("partial", "SELECT count(*) FROM users") == "20"
        print("PASS: partially applied migration is refused without deleting data.", flush=True)
    finally:
        if created:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=True)


if __name__ == "__main__":
    main()
