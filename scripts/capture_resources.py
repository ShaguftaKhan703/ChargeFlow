"""Bounded, read-only per-pod resource capture during a separate load run.

python scripts/capture_resources.py --seconds 45 --out results/resources.json
Reads cgroup CPU/memory and interface counters from every application pod,
including PostgreSQL and Nginx. Does not stop pods or change application data.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import time

import dashboard

APPS = (*dashboard.SERVICES, "chargeflow-frontend", "postgres")
COMMAND = "printf 'CPU\\n'; cat /sys/fs/cgroup/cpu.stat; printf 'MEMORY\\n'; cat /sys/fs/cgroup/memory.current; printf 'NETWORK\\n'; cat /proc/net/dev"


def kubectl(*args):
    return subprocess.check_output(
        ["kubectl", "--context", "docker-desktop", "-n", "chargeflow", *args],
        text=True, timeout=15,
    )


def sample(pod):
    text = kubectl("exec", pod["name"], "--", "sh", "-c", COMMAND)
    cpu_text, rest = text.split("MEMORY\n", 1)
    memory_text, network_text = rest.split("NETWORK\n", 1)
    cpu = dict(line.split() for line in cpu_text.splitlines()[1:])
    rx = tx = 0
    for line in network_text.splitlines():
        if ":" not in line:
            continue
        interface, values = line.split(":", 1)
        if interface.strip() != "lo":
            fields = values.split()
            rx += int(fields[0]); tx += int(fields[8])
    row = {**pod, "time": time.time(), "cpu_usec": int(cpu["usage_usec"]),
           "memory_bytes": int(memory_text.strip()), "rx_bytes": rx, "tx_bytes": tx}
    if pod["app"] in dashboard.SERVICES:
        metrics = dashboard.fetch_metrics({**pod, "phase": "Running"})
        if metrics is None:
            raise RuntimeError(f"Metrics unavailable for {pod['name']}")
        row["metrics"] = metrics
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=45)
    parser.add_argument("--out", default="results/resources.json")
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("--seconds must be positive")
    # dashboard.fetch_metrics uses kubectl's current context; keep it identical.
    if subprocess.check_output(["kubectl", "config", "current-context"], text=True).strip() != "docker-desktop":
        raise SystemExit("Select the docker-desktop context before measuring.")
    selector = "app in (" + ",".join(APPS) + ")"
    items = json.loads(kubectl("get", "pods", "-l", selector, "-o", "json"))["items"]
    pods = []
    for item in items:
        if item["metadata"].get("deletionTimestamp") or not all(
            s.get("ready") for s in item["status"].get("containerStatuses", [{}])
        ):
            raise SystemExit("All application pods must be stable and ready.")
        pods.append({"name": item["metadata"]["name"], "app": item["metadata"]["labels"]["app"],
                     "uid": item["metadata"]["uid"],
                     "restart_count": sum(s.get("restartCount", 0) for s in item["status"].get("containerStatuses", []))})
    if set(p["app"] for p in pods) != set(APPS):
        raise SystemExit("Expected all three APIs, frontend, and PostgreSQL.")
    print(f"Sampling {len(pods)} pods for {args.seconds:g}s; run load separately.", flush=True)
    with ThreadPoolExecutor(max_workers=8) as pool:
        first = list(pool.map(sample, pods))
        time.sleep(args.seconds)
        last = list(pool.map(sample, pods))
    current = json.loads(kubectl("get", "pods", "-l", selector, "-o", "json"))["items"]
    identities = {(i["metadata"]["uid"], sum(s.get("restartCount", 0) for s in i["status"].get("containerStatuses", []))) for i in current}
    if identities != {(p["uid"], p["restart_count"]) for p in pods}:
        raise SystemExit("Pods changed or restarted; repeat a stable baseline capture.")
    rows = []
    for a, b in zip(first, last):
        dt = b["time"] - a["time"]
        if any(b[k] < a[k] for k in ("cpu_usec", "rx_bytes", "tx_bytes")):
            raise SystemExit("A resource counter reset; repeat the capture.")
        rows.append({"pod": a["name"], "app": a["app"], "seconds": dt,
                     "cpu_cores": (b["cpu_usec"] - a["cpu_usec"]) / dt / 1e6,
                     "memory_bytes_mean_of_two": (a["memory_bytes"] + b["memory_bytes"]) / 2,
                     "rx_bytes_per_second": (b["rx_bytes"] - a["rx_bytes"]) / dt,
                     "tx_bytes_per_second": (b["tx_bytes"] - a["tx_bytes"]) / dt})
    out = Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"captured_at_utc": datetime.now(timezone.utc).isoformat(),
                              "first": first, "last": last, "per_pod": rows}, indent=2), encoding="utf-8")
    print(f"Saved {out}; cgroup memory includes cache; network includes internal traffic and monitoring.")


if __name__ == "__main__":
    main()
