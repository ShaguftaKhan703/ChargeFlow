"""Run every backend test on disposable data; preserve both application stores.

python scripts/check_combined.py
Builds the current three APIs and Linux test runner, creates a private Docker
network and tmpfs PostgreSQL, then removes only the resources it created.
The test environment uses the Docker development profile's shared DB identity.
"""

import os
import argparse
import sys
import secrets
import subprocess
import time
from datetime import datetime, timezone
import json
import platform
from pathlib import Path
import urllib.error
import urllib.request

from dev import DATABASE, ROOT, SECRET_VALUES, SERVICES, expand_sql, image_tag, role_sql, run


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser",action="store_true",help="also exercise the isolated frontend with Playwright")
    parser.add_argument("--recovery",action="store_true",help="measure complete store loss/restore and Queue SIGTERM on disposable data")
    parser.add_argument("--shutdown-check",action="store_true",help="check an in-flight Queue write across confirmed SIGTERM")
    parser.add_argument("--evidence-dir",help="new directory under results/ for structured evidence")
    args=parser.parse_args()
    output=None
    if args.evidence_dir or args.recovery or args.shutdown_check:
        output=Path(args.evidence_dir or (ROOT/"results/shared-checks"/datetime.now(timezone.utc).strftime("report-ready-%Y%m%dT%H%M%SZ"))).resolve()
        if not output.is_relative_to((ROOT/"results").resolve()):
            raise ValueError("Evidence must be saved under this repository's results directory")
        output.mkdir(parents=True,exist_ok=False)
    token = secrets.token_hex(5)
    network = f"chargeflow-isolated-{token}"
    database = network + "-postgres"
    password = secrets.token_hex(24)
    SECRET_VALUES.append(password)
    service_key = secrets.token_hex(32)
    SECRET_VALUES.append(service_key)
    env = dict(os.environ, POSTGRES_PASSWORD=password, DB_PASSWORD=password,
               SERVICE_API_KEY=service_key, CHARGEFLOW_TEST_SERVICE_KEY=service_key)
    passwords={s:secrets.token_hex(24) for s in SERVICES}
    SECRET_VALUES.extend(passwords.values())
    verification={"captured_at_utc":datetime.now(timezone.utc).isoformat(),
        "scope":"Disposable follow-up validation, not the original in-class demo",
        "source_commit":run("git","rev-parse","HEAD",capture=True).strip(),
        "source_status":run("git","status","--porcelain",capture=True).splitlines(),
        "host":{"system":platform.system(),"machine":platform.machine(),"logical_cpus":os.cpu_count()},
        "api_database_identities":{s:s+"_svc" for s in SERVICES}}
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
            "-p", "127.0.0.1::5432",
            "--network-alias", "postgres", "--tmpfs", "/var/lib/postgresql/data",
            "-e", "POSTGRES_USER=chargeflow", "-e", "POSTGRES_DB=chargeflow", "-e", "POSTGRES_PASSWORD",
            "postgres:16@sha256:9e2cf6287f25c3151f4c9421ccce2b17f3e60061c111a29165e0d2cdd9ff0a97", env=env)
        created.append(database)
        for _ in range(60):
            # The image's temporary init server accepts Unix sockets before
            # restarting; wait for the final TCP listener instead.
            result = subprocess.run(["docker", "exec", database, "pg_isready", "-h", "127.0.0.1", "-U", "chargeflow"], capture_output=True)
            if result.returncode == 0:
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("Disposable database did not become ready")
        run("docker", "exec", "-i", database, "psql", "-U", "chargeflow", "-d", "chargeflow",
            "-v", "ON_ERROR_STOP=1", data=expand_sql(DATABASE / "bootstrap.sql"))
        for service in SERVICES:
            run("docker","exec","-i",database,"psql","-U","chargeflow","-d","chargeflow",
                "-v","ON_ERROR_STOP=1",data=role_sql(service,passwords[service]))
        for service in SERVICES:
            name = network + "-" + service
            run("docker", "run", "-d", "--name", name, "--network", network,
                "--network-alias", f"{service}-service", "-e", "DB_HOST=postgres", "-e", f"DB_USER={service}_svc",
                "-e", "SERVICE_API_KEY", "-e", "QUEUE_AUTO_ASSIGN=true", "-e", "QUEUE_DISPATCH_SECONDS=1",
                "-e", "DB_NAME=chargeflow", "-e", "DB_PASSWORD", "-e", "STATION_SERVICE_URL=http://station-service:8000",
                "-e", "RESERVATION_SERVICE_URL=http://reservation-service:8000", images[service], env=dict(env,DB_PASSWORD=passwords[service]))
            created.append(name)
            probe = "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready',timeout=5)"
            for _ in range(30):
                result = subprocess.run(["docker", "exec", name, "python", "-c", probe], capture_output=True)
                if result.returncode == 0:
                    break
                time.sleep(0.5)
            else:
                raise RuntimeError(f"Disposable {service} API did not become ready")
        # Match the deployment's two Queue replicas during handoff checks.
        second_queue = network + "-queue-second"
        run("docker", "run", "-d", "--name", second_queue, "--network", network,
            "-e", "DB_HOST=postgres", "-e", "DB_USER=queue_svc", "-e", "DB_NAME=chargeflow", "-e", "DB_PASSWORD",
            "-e", "SERVICE_API_KEY", "-e", "QUEUE_AUTO_ASSIGN=true", "-e", "QUEUE_DISPATCH_SECONDS=1",
            "-e", "STATION_SERVICE_URL=http://station-service:8000",
            "-e", "RESERVATION_SERVICE_URL=http://reservation-service:8000", images["queue"], env=dict(env,DB_PASSWORD=passwords["queue"]))
        created.append(second_queue)
        backend_output=run("docker", "run", "--rm", "--network", network, "-e", "DB_PASSWORD",
            "-e", "SERVICE_API_KEY", "-e", "CHARGEFLOW_TEST_SERVICE_KEY",
            "-e", "DB_TEST_HOST=postgres", "-e", "DB_TEST_PORT=5432", "-e", "STATION_URL=http://station-service:8000",
            "-e", "RESERVATION_URL=http://reservation-service:8000", "-e", "QUEUE_URL=http://queue-service:8000",
            test_image, env=env)
        if output:(output/"backend-tests.txt").write_bytes(backend_output.replace("\r","").encode("utf-8"))
        if args.browser or args.recovery or args.shutdown_check:
            front_image=image_tag("frontend")
            run("docker","build","-t",front_image,"frontend")
            front=network+"-frontend"
            run("docker","run","-d","--name",front,"--network",network,"-p","127.0.0.1::8080",front_image)
            created.append(front)
            port=run("docker","port",front,"8080/tcp",capture=True).strip().rsplit(":",1)[1]
            for _ in range(100):
                try:
                    with urllib.request.urlopen("http://127.0.0.1:"+port+"/healthz",timeout=1) as response:
                        if response.status==200:break
                except (urllib.error.URLError,TimeoutError):
                    pass
                time.sleep(.1)
            else:raise RuntimeError("Disposable frontend did not become ready")
            browser_env=dict(os.environ,FRONTEND_URL="http://127.0.0.1:"+port,
                             CHARGEFLOW_TEST_SERVICE_KEY=service_key,
                             CHARGEFLOW_DISPOSABLE_UI="true")
            if output:browser_env["CHARGEFLOW_SCREENSHOT_DIR"]=str(output/"screenshots")
            if args.browser:
                browser_output=run(sys.executable,"-m","pytest","frontend/tests/test_browser.py","-q","-p","no:cacheprovider",env=browser_env)
                if output:(output/"browser-tests.txt").write_bytes(browser_output.replace("\r","").encode("utf-8"))
            if args.recovery:
                from recovery_check import recover
                recover(database,network,images,env,passwords,created,"http://127.0.0.1:"+port,output)
            elif args.shutdown_check:
                from recovery_check import queue_shutdown, write_json
                proof=queue_shutdown(database,network+"-queue","http://127.0.0.1:"+port,env)
                write_json(output/"queue-shutdown.json",proof)
        verification["images"]={s:{"tag":tag,"sha256":run("docker","image","inspect",tag,"--format","{{.Id}}",capture=True).strip()} for s,tag in images.items()}
        verification["passed"]=True
        if output:(output/"verification.json").write_bytes((json.dumps(verification,indent=2)+"\n").encode("utf-8"))
    finally:
        for name in reversed(created):
            run("docker", "rm", "-f", name, check=False, capture=True)
        if network_created:
            run("docker", "network", "rm", network, check=False, capture=True)


if __name__ == "__main__":
    main()
