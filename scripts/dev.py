"""Cross-platform local setup. Python stdlib, Docker Desktop, and kubectl only.

    python scripts/dev.py up                 # complete local Kubernetes setup
    python scripts/dev.py up --target docker # separate Compose development stack
    python scripts/dev.py test               # Linux test Job against Kubernetes
    python scripts/dev.py status
"""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "database"
NAMESPACE = "chargeflow"
CONTEXT = "docker-desktop"
SECRET_VALUES = []
SERVICES = ("station", "reservation", "queue")


def redact(value):
    text = str(value)
    for secret in SECRET_VALUES:
        if secret:
            text = text.replace(secret, "[redacted]")
            text = text.replace(base64.b64encode(secret.encode()).decode(), "[redacted]")
    return text


def run(*args, data=None, capture=False, check=True, env=None, stdin=None, stdout=None):
    result = subprocess.run(
        [str(arg) for arg in args], cwd=ROOT,
        input=data.encode() if isinstance(data, str) else data,
        stdin=stdin, stdout=stdout if stdout is not None else subprocess.PIPE,
        stderr=subprocess.PIPE, env=env,
    )
    output = result.stdout.decode(errors="replace") if result.stdout else ""
    error = result.stderr.decode(errors="replace") if result.stderr else ""
    if not capture:
        if output.strip(): print(redact(output), end="", flush=True)
        if error.strip(): print(redact(error), end="", file=sys.stderr, flush=True)
    if check and result.returncode:
        raise RuntimeError(redact(error or output or f"{args[0]} exited {result.returncode}"))
    return output if check else result


def k(*args, **kwargs):
    return run("kubectl", "--context", CONTEXT, "-n", NAMESPACE, *args, **kwargs)


def apply(resource):
    return k("apply", "-f", "-", data=json.dumps(resource))


def manifest(path):
    return manifest_documents(k("create", "--dry-run=client", "--validate=false", "-f", path, "-o", "json", capture=True))


def manifest_documents(text):
    # kubectl versions can emit a List or consecutive JSON objects for a
    # multi-document YAML file (Reservation has two Service resources).
    decoder = json.JSONDecoder()
    items = []
    remaining = text.lstrip()
    while remaining:
        resource, end = decoder.raw_decode(remaining)
        items.extend(resource.get("items", [resource]))
        remaining = remaining[end:].lstrip()
    if not items: raise ValueError("No Kubernetes resources were rendered")
    return items[0] if len(items) == 1 else {"apiVersion": "v1", "kind": "List", "items": items}


def expand_sql(path, seen=()):
    path = Path(path).resolve()
    if not path.is_relative_to(DATABASE.resolve()) or path in seen:
        raise ValueError("SQL include must stay inside database/ and cannot be recursive")
    source = path.read_text(encoding="utf-8")
    return re.sub(
        r"(?m)^[ \t]*\\ir[ \t]+([^\r\n]+)[ \t]*$",
        lambda match: expand_sql(path.parent / match[1].strip(), (*seen, path)), source,
    )


def role_sql(service, password):
    # Reuse the service owners' SQL grants without depending on Bash/base64
    # flags on the host, and without changing their application code.
    if service == "station":
        body = (DATABASE / "station-role.sql").read_text()
    else:
        script = (ROOT / "scripts" / f"create-{service}-db-role.sh").read_text()
        match = re.search(r"(?ms)^[ \t]*cat <<'SQL'\n(.*?)^SQL[ \t]*$", script)
        if not match: raise ValueError(f"Cannot locate {service} role SQL")
        body = match[1]
    literal = password.replace("\\", "\\\\").replace("'", "''")
    return f"\\set ON_ERROR_STOP on\n\\set pw '{literal}'\nBEGIN;\n{body}\nCOMMIT;\n"


def environment():
    path = ROOT / ".env"
    if not path.exists():
        path.write_text(f"DB_PASSWORD={secrets.token_hex(24)}\nPOSTGRES_PORT=5433\n")
        print("Created ignored .env with a generated local password.", flush=True)
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            name, value = line.split("=", 1)
            values[name.strip()] = value.strip().strip("\"'")
    password = os.getenv("DB_PASSWORD", values.get("DB_PASSWORD", ""))
    if not password or password == "change_me":
        raise RuntimeError("Set DB_PASSWORD in the ignored .env (or environment) before setup.")
    SECRET_VALUES.append(password)
    service_key = os.getenv("SERVICE_API_KEY", values.get("SERVICE_API_KEY", ""))
    if not service_key:
        service_key = secrets.token_hex(32)
        with path.open("a", encoding="utf-8") as env_file:
            env_file.write("\nSERVICE_API_KEY=" + service_key + "\n")
    os.environ["SERVICE_API_KEY"] = service_key
    SECRET_VALUES.append(service_key)
    return password


def ensure_secret(name, key, initial):
    result = k("get", "secret", name, "-o", "json", capture=True, check=False)
    if result.returncode == 0:
        value = base64.b64decode(json.loads(result.stdout)["data"][key]).decode()
    else:
        if b"NotFound" not in result.stderr:
            raise RuntimeError("Unable to inspect Kubernetes Secret; check context and permissions.")
        value = initial
        SECRET_VALUES.append(value)
        apply({"apiVersion": "v1", "kind": "Secret", "metadata": {"name": name, "namespace": NAMESPACE}, "type": "Opaque", "stringData": {key: value}})
    SECRET_VALUES.append(value)
    return value


def image_tag(service, files=None):
    directory = ROOT / (f"{service}-service" if service in SERVICES else service)
    files = files or [p for p in directory.iterdir() if p.name in ("Dockerfile", "requirements.txt", "index.html", "style.css", "app.js", "nginx.conf", "entrypoint.sh") or p.suffix == ".py"]
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(str(path.relative_to(ROOT)).encode())
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return f"chargeflow-{service}:dev-{digest.hexdigest()[:12]}"


def load_image(image):
    nodes = json.loads(k("get", "nodes", "-o", "json", capture=True))["items"]
    names = [node["metadata"]["name"] for node in nodes]
    if not names: raise RuntimeError("Docker Desktop Kubernetes has no nodes")
    for name in names:
        run("docker", "container", "inspect", name, capture=True)
    with tempfile.TemporaryFile(suffix=".tar") as archive:
        run("docker", "image", "save", image, stdout=archive)
        for name in names:
            archive.seek(0)
            run("docker", "exec", "-i", name, "ctr", "-n", "k8s.io", "images", "import", "-", stdin=archive)
            images = run("docker", "exec", name, "ctr", "-n", "k8s.io", "images", "ls", "-q", capture=True)
            if f"docker.io/library/{image}" not in images.splitlines():
                raise RuntimeError(f"Image import was not verified on {name}")


def psql(sql):
    return k("exec", "-i", "postgres-0", "--", "psql", "-U", "chargeflow", "-d", "chargeflow", "-v", "ON_ERROR_STOP=1", data=sql)


def deploy(service, image):
    directory = ROOT / "kubernetes" / ("frontend" if service == "frontend" else "apps")
    path = directory / ("frontend-deployment.yaml" if service == "frontend" else f"{service}-deployment.yaml")
    resource = manifest(path)
    resource["spec"]["template"]["spec"]["containers"][0]["image"] = image
    apply(resource)
    # The shared frontend entry point handles all APIs. Keep Reservation's
    # optional :8002 LoadBalancer out of setup so Compose can use its own ports.
    path = directory / ("frontend-service.yaml" if service == "frontend" else f"{service}-service.yaml")
    resource = manifest(path)
    for item in resource.get("items", [resource]):
        if item["metadata"]["name"] != "reservation-public": apply(item)


def up(target):
    password = environment()
    if target == "docker":
        run("docker", "compose", "up", "-d", "--build", "--wait", "--wait-timeout", "180")
        run("docker", "compose", "-f", "frontend/compose.yaml", "up", "-d", "--build", "--wait")
        print("Docker UI: http://127.0.0.1:18080 | PostgreSQL: 127.0.0.1:5433 (unless overridden)")
        return
    run("kubectl", "--context", CONTEXT, "apply", "-f", "kubernetes/namespace.yaml")
    ensure_secret("postgres-secret", "POSTGRES_PASSWORD", password)
    ensure_secret("service-auth-secret", "SERVICE_API_KEY", os.environ["SERVICE_API_KEY"])
    files = {"01-init.sql": "init.sql", "02-seed.sql": "seed.sql", "verify_seed.sql": "verify_seed.sql"}
    apply({"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "postgres-init", "namespace": NAMESPACE}, "data": {key: (DATABASE / file).read_text() for key, file in files.items()}})
    for file in ("postgres-service.yaml", "postgres-statefulset.yaml"):
        k("apply", "-f", ROOT / "kubernetes/database" / file)
    k("rollout", "status", "statefulset/postgres", "--timeout=120s")
    psql(expand_sql(DATABASE / "bootstrap.sql"))
    for service in SERVICES:
        password = ensure_secret(f"{service}-db-secret", "DB_PASSWORD", secrets.token_hex(24))
        psql(role_sql(service, password))
    k("apply", "-f", "kubernetes/maintenance/postgres-backup.yaml")
    for service in (*SERVICES, "frontend"):
        image = image_tag(service)
        context = f"{service}-service" if service in SERVICES else "frontend"
        print(f"Building {image}", flush=True)
        run("docker", "build", "-t", image, context)
        load_image(image)
        deploy(service, image)
    k("apply", "-f", "kubernetes/frontend/frontend-public.yaml")
    for service in (*SERVICES, "chargeflow-frontend"):
        name = service if service == "chargeflow-frontend" else f"{service}-service"
        k("rollout", "status", f"deployment/{name}", "--timeout=120s")
    print("Kubernetes UI/API entry: http://127.0.0.1:18081")
    print("Station: /api/station | Reservation: /api/reservation | Queue: /api/queue")
    print("Docker's separate data is not used by these Kubernetes endpoints.")


def check_test_queue(target):
    sql = "SELECT count(*) FROM queue_entries WHERE station_id=1 AND status IN ('waiting','assigning')"
    command = ["psql", "-U", "chargeflow", "-d", "chargeflow", "-tA", "-v", "ON_ERROR_STOP=1", "-c", sql]
    if target == "docker":
        count = run("docker", "compose", "exec", "-T", "postgres", *command, capture=True)
    else:
        count = k("exec", "postgres-0", "--", *command, capture=True)
    if int(count.strip()) != 0:
        raise RuntimeError("Station 1 has waiting/assigning drivers. No integration tests were started. "
                           "Preserve those entries and use: python scripts/check_combined.py")


def tests(target, unit_only):
    if not unit_only:
        check_test_queue(target)
    directories = [*(ROOT / f"{service}-service" for service in SERVICES), ROOT / "tests", ROOT / "scripts", DATABASE]
    paths = [ROOT / "Dockerfile.tests", *[path for directory in directories for path in directory.rglob("*") if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc" and path.name != ".env"]]
    image = image_tag("tests", paths)
    run("docker", "build", "-f", "Dockerfile.tests", "-t", image, ".")
    command = ["python", "-m", "pytest", "tests/test_design_contracts.py", "tests/test_station_metrics.py", "tests/test_setup.py"] if unit_only else ["python", "-m", "pytest", "tests"]
    command += ["-q", "-p", "no:cacheprovider"]
    if target == "docker":
        env = dict(os.environ, DB_PASSWORD="unit-test-only" if unit_only else environment())
        key = os.getenv("SERVICE_API_KEY") or secrets.token_hex(32)
        env.update(SERVICE_API_KEY=key, CHARGEFLOW_TEST_SERVICE_KEY=key)
        args = ["docker", "run", "--rm"]
        if not unit_only: args += ["--network", "chargeflow_default"]
        args += ["-e", "DB_PASSWORD", "-e", "SERVICE_API_KEY", "-e", "CHARGEFLOW_TEST_SERVICE_KEY"]
        for name, value in {"STATION_URL": "http://station-service:8000", "RESERVATION_URL": "http://reservation-service:8000", "QUEUE_URL": "http://queue-service:8000", "DB_TEST_HOST": "postgres", "DB_TEST_PORT": "5432"}.items():
            args += ["-e", f"{name}={value}"]
        run(*args, image, *command, env=env)
        return
    load_image(image)
    name = f"chargeflow-check-{secrets.token_hex(3)}"
    values = {"STATION_URL": "http://station-service:8000", "RESERVATION_URL": "http://reservation-service:8000", "QUEUE_URL": "http://queue-service:8000", "DB_TEST_HOST": "postgres", "DB_TEST_PORT": "5432"}
    container = {"name": "tests", "image": image, "imagePullPolicy": "Never", "command": command, "env": [{"name": name, "value": value} for name, value in values.items()] + [{"name": "DB_PASSWORD", "valueFrom": {"secretKeyRef": {"name": "postgres-secret", "key": "POSTGRES_PASSWORD"}}}]}
    for variable in ("SERVICE_API_KEY", "CHARGEFLOW_TEST_SERVICE_KEY"):
        container["env"].append({"name":variable,"valueFrom":{"secretKeyRef":{"name":"service-auth-secret","key":"SERVICE_API_KEY"}}})
    apply({"apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": name, "namespace": NAMESPACE}, "spec": {"backoffLimit": 0, "activeDeadlineSeconds": 300, "ttlSecondsAfterFinished": 3600, "template": {"spec": {"restartPolicy": "Never", "containers": [container]}}}})
    deadline = time.monotonic() + 320
    while time.monotonic() < deadline:
        status = json.loads(k("get", "job", name, "-o", "json", capture=True)).get("status", {})
        if status.get("succeeded") or status.get("failed"): break
        time.sleep(2)
    k("logs", f"job/{name}")
    if not status.get("succeeded"): raise RuntimeError(f"Tests failed; inspect job/{name}. No application data was cleared.")
    print(f"Linux test Job {name} passed. It expires automatically in one hour.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("up", "status", "test", "stop", "station-check"))
    parser.add_argument("--target", choices=("kubernetes", "docker"), default="kubernetes")
    parser.add_argument("--unit-only", action="store_true")
    args = parser.parse_args()
    if args.action == "up": up(args.target)
    elif args.action == "test": tests(args.target, args.unit_only)
    elif args.action == "station-check":
        if args.target != "kubernetes":
            raise RuntimeError("Use station-check against Kubernetes, where Station uses station_svc.")
        k("exec", "-i", "deployment/station-service", "--", "python", "-", data=(ROOT / "scripts/check_station_privileges.py").read_text())
    elif args.action == "status":
        if args.target == "docker":
            run("docker", "compose", "ps")
            run("docker", "compose", "-f", "frontend/compose.yaml", "ps")
        else: k("get", "deployments,statefulsets,services,pods")
    elif args.target == "docker":
        run("docker", "compose", "-f", "frontend/compose.yaml", "down")
        run("docker", "compose", "down")
    else:
        # Stop workloads while preserving Services, Secrets, and the database PVC.
        for name in ("station-service", "reservation-service", "queue-service", "chargeflow-frontend"):
            k("scale", f"deployment/{name}", "--replicas=0")
        k("scale", "statefulset/postgres", "--replicas=0")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, OSError, KeyError) as error:
        print(f"Setup failed: {redact(error)}", file=sys.stderr)
        raise SystemExit(1)
