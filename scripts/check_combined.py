"""Run every backend test on disposable data; preserve both application stores.

python scripts/check_combined.py
Builds the current three APIs and Linux test runner, creates a private Docker
network and tmpfs PostgreSQL, then removes only the resources it created.
The test environment uses the Docker development profile's shared DB identity.
"""

import os
import secrets
import subprocess
import time

from dev import DATABASE, ROOT, SECRET_VALUES, SERVICES, expand_sql, image_tag, run


def main():
    token = secrets.token_hex(5)
    network = f"chargeflow-isolated-{token}"
    database = network + "-postgres"
    password = secrets.token_hex(24)
    SECRET_VALUES.append(password)
    env = dict(os.environ, POSTGRES_PASSWORD=password, DB_PASSWORD=password)
    created = []
    network_created = False
    try:
        images = {}
        for service in SERVICES:
            images[service] = image_tag(service)
            run("docker", "build", "-t", images[service], f"{service}-service")
        test_image = f"chargeflow-isolated-tests:{token}"
        run("docker", "build", "-f", "Dockerfile.tests", "-t", test_image, ".")
        run("docker", "network", "create", network)
        network_created = True
        run("docker", "run", "-d", "--name", database, "--network", network,
            "--network-alias", "postgres", "--tmpfs", "/var/lib/postgresql/data",
            "-e", "POSTGRES_USER=chargeflow", "-e", "POSTGRES_DB=chargeflow", "-e", "POSTGRES_PASSWORD",
            "postgres:16@sha256:9e2cf6287f25c3151f4c9421ccce2b17f3e60061c111a29165e0d2cdd9ff0a97", env=env)
        created.append(database)
        for _ in range(60):
            result = subprocess.run(["docker", "exec", database, "pg_isready", "-U", "chargeflow"], capture_output=True)
            if result.returncode == 0:
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("Disposable database did not become ready")
        run("docker", "exec", "-i", database, "psql", "-U", "chargeflow", "-d", "chargeflow",
            "-v", "ON_ERROR_STOP=1", data=expand_sql(DATABASE / "bootstrap.sql"))
        for service in SERVICES:
            name = network + "-" + service
            run("docker", "run", "-d", "--name", name, "--network", network,
                "--network-alias", f"{service}-service", "-e", "DB_HOST=postgres", "-e", "DB_USER=chargeflow",
                "-e", "DB_NAME=chargeflow", "-e", "DB_PASSWORD", "-e", "STATION_SERVICE_URL=http://station-service:8000",
                "-e", "RESERVATION_SERVICE_URL=http://reservation-service:8000", images[service], env=env)
            created.append(name)
            probe = "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready',timeout=5)"
            for _ in range(30):
                result = subprocess.run(["docker", "exec", name, "python", "-c", probe], capture_output=True)
                if result.returncode == 0:
                    break
                time.sleep(0.5)
            else:
                raise RuntimeError(f"Disposable {service} API did not become ready")
        run("docker", "run", "--rm", "--network", network, "-e", "DB_PASSWORD",
            "-e", "DB_TEST_HOST=postgres", "-e", "DB_TEST_PORT=5432", "-e", "STATION_URL=http://station-service:8000",
            "-e", "RESERVATION_URL=http://reservation-service:8000", "-e", "QUEUE_URL=http://queue-service:8000",
            test_image, env=env)
    finally:
        for name in reversed(created):
            run("docker", "rm", "-f", name, check=False, capture=True)
        if network_created:
            run("docker", "network", "rm", network, check=False, capture=True)


if __name__ == "__main__":
    main()
