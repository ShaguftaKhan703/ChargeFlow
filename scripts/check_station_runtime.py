"""Real Station shutdown/dependency checks in isolated Docker containers.

Uses synthetic data, a private network, a temporary PostgreSQL store, and an
ephemeral localhost port. Neither application deployment is stopped.
"""

from concurrent.futures import ThreadPoolExecutor
import json
import os
import secrets
import subprocess
import time
import urllib.error
import urllib.request

from dev import DATABASE, ROOT, expand_sql, image_tag


def main():
    token = secrets.token_hex(5)
    network = f"chargeflow-station-check-{token}"
    database = f"{network}-db"
    station = f"{network}-api"
    password = secrets.token_hex(24)
    env = dict(os.environ, POSTGRES_PASSWORD=password, DB_PASSWORD=password)
    created = []
    network_created = False
    lock = None

    def run(*args, data=None):
        result = subprocess.run(args, input=data, text=True, capture_output=True, env=env, cwd=ROOT)
        if result.returncode:
            raise RuntimeError((result.stderr or result.stdout).replace(password, "[redacted]"))
        return result.stdout.strip()

    def sql(text):
        return run("docker", "exec", "-i", database, "psql", "-U", "chargeflow", "-d", "chargeflow", "-v", "ON_ERROR_STOP=1", "-tA", data=text)

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(path):
        try:
            with opener.open(base + path, timeout=10) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode()

    def ready():
        for _ in range(40):
            try:
                if get("/ready")[0] == 200: return
            except (OSError, urllib.error.URLError): pass
            time.sleep(0.25)
        raise RuntimeError("Isolated Station did not become ready")

    try:
        run("docker", "network", "create", network)
        network_created = True
        run("docker", "run", "-d", "--name", database, "--network", network, "--tmpfs", "/var/lib/postgresql/data", "-e", "POSTGRES_PASSWORD", "-e", "POSTGRES_USER=chargeflow", "-e", "POSTGRES_DB=chargeflow", "postgres:16@sha256:9e2cf6287f25c3151f4c9421ccce2b17f3e60061c111a29165e0d2cdd9ff0a97")
        created.append(database)
        for _ in range(60):
            result = subprocess.run(["docker", "exec", database, "pg_isready", "-U", "chargeflow"], capture_output=True)
            if result.returncode == 0: break
            time.sleep(0.25)
        else: raise RuntimeError("Isolated PostgreSQL did not become ready")
        sql(expand_sql(DATABASE / "bootstrap.sql"))
        image = image_tag("station")
        run("docker", "build", "-t", image, "station-service")
        run("docker", "run", "-d", "--name", station, "--network", network, "-p", "127.0.0.1::8000", "-e", f"DB_HOST={database}", "-e", "DB_USER=chargeflow", "-e", "DB_NAME=chargeflow", "-e", "DB_PASSWORD", image)
        created.append(station)
        port = run("docker", "port", station, "8000/tcp").rsplit(":", 1)[1]
        base = f"http://127.0.0.1:{port}"
        ready()

        # Hold a table lock until the HTTP request is provably executing and
        # waiting in PostgreSQL. Release it after SIGTERM, within SQL timeout.
        lock = subprocess.Popen(
            ["docker", "exec", "-i", database, "psql", "-U", "chargeflow", "-d", "chargeflow", "-v", "ON_ERROR_STOP=1", "-tA"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        lock.stdin.write("BEGIN; LOCK TABLE stations IN ACCESS EXCLUSIVE MODE;\n\\echo locked\n")
        lock.stdin.flush()
        while True:
            line = lock.stdout.readline()
            if not line: raise RuntimeError("Could not establish the controlled database lock")
            if line.strip() == "locked": break
        with ThreadPoolExecutor(max_workers=2) as workers:
            request = workers.submit(get, "/stations")
            for _ in range(15):
                waiting = sql("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' AND query LIKE 'SELECT station_id, name, location FROM stations%'")
                if waiting == "1": break
                time.sleep(0.05)
            else: raise RuntimeError("Could not observe an in-flight Station request")
            assert not request.done(), "Request must be in flight before stopping the container"
            started = time.monotonic()
            stop = workers.submit(run, "docker", "stop", "--time", "25", station)
            time.sleep(0.3)
            lock.stdin.write("COMMIT;\n\\q\n")
            lock.stdin.flush()
            lock.stdin.close()
            lock.wait(timeout=5)
            status, body = request.result(timeout=10)
            stop.result(timeout=30)
        assert status == 200 and len(json.loads(body)["stations"]) == 3
        assert run("docker", "inspect", "--format", "{{.State.ExitCode}}", station) == "0"
        print(f"PASS: in-flight /stations returned 200 during SIGTERM; clean exit in {time.monotonic() - started:.2f}s.", flush=True)

        run("docker", "start", station)
        # Docker can allocate a different ephemeral host port on restart.
        port = run("docker", "port", station, "8000/tcp").rsplit(":", 1)[1]
        base = f"http://127.0.0.1:{port}"
        ready()
        run("docker", "stop", "--time", "5", database)
        assert get("/health")[0] == 200
        assert get("/ready")[0] == 503
        print("PASS: database unavailable -> /health 200 and /ready 503.", flush=True)
    finally:
        if lock is not None and lock.poll() is None:
            if not lock.stdin.closed: lock.stdin.close()
            lock.wait(timeout=5)
        for name in reversed(created):
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        if network_created:
            subprocess.run(["docker", "network", "rm", network], capture_output=True)


if __name__ == "__main__":
    main()
