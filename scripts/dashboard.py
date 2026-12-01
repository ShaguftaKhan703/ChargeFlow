#!/usr/bin/env python3
"""Terminal dashboard: per-instance metrics for every ChargeFlow pod.

    python3 scripts/dashboard.py                      # refresh every 2s
    python3 scripts/dashboard.py --csv results/run.csv  # also log each refresh

Reads GET /metrics on each pod through the Kubernetes API proxy, so no
port-forwards are needed. Count and errors are since the pod started;
rps, error %, p50 and p99 cover each pod's rolling window (15s default). CPU % is of one core.
Errors are 5xx responses only. Uses only the standard library and kubectl.
"""
import argparse
import csv
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

NAMESPACE = "chargeflow"
SERVICES = ("station-service", "reservation-service", "queue-service")

CSV_FIELDS = [
    "time", "service", "pod", "ready", "restarts", "count", "errors",
    "rps", "error_rate", "p50_ms", "p99_ms", "cpu_pct", "rss_mb",
    "net_rx_kbps", "net_tx_kbps",
]


def kubectl(*args, timeout=5):
    result = subprocess.run(
        ["kubectl", "-n", NAMESPACE, *args],
        capture_output=True, text=True, timeout=timeout,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip())
    return result.stdout


def list_pods():
    selector = "app in ({})".format(",".join(SERVICES))
    data = json.loads(kubectl("get", "pods", "-l", selector, "-o", "json"))
    pods = []
    for item in data["items"]:
        statuses = item["status"].get("containerStatuses") or [{}]
        pods.append({
            "name": item["metadata"]["name"],
            "service": item["metadata"]["labels"]["app"],
            "phase": item["status"].get("phase"),
            "ready": all(s.get("ready") for s in statuses),
            "restarts": sum(s.get("restartCount", 0) for s in statuses),
            "terminating": "deletionTimestamp" in item["metadata"],
        })
    return pods


def fetch_metrics(pod):
    if pod["phase"] != "Running":
        return None
    path = "/api/v1/namespaces/{}/pods/{}:8000/proxy/metrics".format(
        NAMESPACE, pod["name"])
    try:
        return json.loads(kubectl("get", "--raw", path, timeout=3))
    except (RuntimeError, ValueError, subprocess.TimeoutExpired):
        return None


def fmt(value, spec="{:.0f}", missing="-"):
    return missing if value is None else spec.format(value)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--interval", type=float, default=2.0)
    parser.add_argument("--csv", help="append each refresh to this CSV file")
    args = parser.parse_args()

    writer = None
    if args.csv:
        os.makedirs(os.path.dirname(args.csv) or ".", exist_ok=True)
        new_file = not os.path.exists(args.csv)
        csv_file = open(args.csv, "a", newline="")
        writer = csv.DictWriter(csv_file, fieldnames=CSV_FIELDS)
        if new_file:
            writer.writeheader()

    previous = {}  # pod -> (time, cpu_seconds, rx, tx)
    pool = ThreadPoolExecutor(max_workers=8)

    while True:
        now = time.time()
        try:
            pods = list_pods()
        except (RuntimeError, subprocess.TimeoutExpired) as e:
            print("kubectl failed: {}".format(e), file=sys.stderr)
            time.sleep(args.interval)
            continue
        results = list(pool.map(fetch_metrics, pods))

        rows = []
        for pod, m in zip(pods, results):
            row = {
                "time": time.strftime("%H:%M:%S", time.localtime(now)),
                "service": pod["service"].replace("-service", ""),
                "pod": pod["name"],
                "ready": "yes" if pod["ready"] else (
                    "term" if pod["terminating"] else "no"),
                "restarts": pod["restarts"],
            }
            if m:
                w, proc = m["window"], m["process"]
                row.update(
                    count=m["total"]["count"], errors=m["total"]["errors"],
                    rps=w["rps"], error_rate=w["error_rate"],
                    p50_ms=w["p50_ms"], p99_ms=w["p99_ms"],
                    rss_mb=None if proc["rss_bytes"] is None else round(proc["rss_bytes"] / 2**20, 1),
                )
                before = previous.get(pod["name"])
                if before:
                    dt = now - before[0]
                    row["cpu_pct"] = round(100 * (proc["cpu_seconds"] - before[1]) / dt, 1)
                    if proc["net_rx_bytes"] is not None and before[2] is not None:
                        row["net_rx_kbps"] = round((proc["net_rx_bytes"] - before[2]) / dt / 1024, 1)
                        row["net_tx_kbps"] = round((proc["net_tx_bytes"] - before[3]) / dt / 1024, 1)
                previous[pod["name"]] = (
                    now, proc["cpu_seconds"], proc["net_rx_bytes"], proc["net_tx_bytes"])
            rows.append(row)

        rows.sort(key=lambda r: (r["service"], r["pod"]))
        lines = [
            "ChargeFlow per-instance metrics   {}   (rolling window, errors = 5xx)".format(
                time.strftime("%H:%M:%S")),
            "",
            "{:<12} {:<38} {:<5} {:>3} {:>8} {:>6} {:>7} {:>6} {:>7} {:>7} {:>6} {:>6} {:>8}".format(
                "SERVICE", "POD", "READY", "RST", "COUNT", "ERRS", "RPS",
                "ERR%", "P50ms", "P99ms", "CPU%", "MEM", "NET KB/s"),
        ]
        last_service = None
        for r in rows:
            if last_service and r["service"] != last_service:
                lines.append("")
            last_service = r["service"]
            net = "-" if r.get("net_rx_kbps") is None else "{:.0f}/{:.0f}".format(
                r["net_rx_kbps"], r["net_tx_kbps"])
            lines.append(
                "{:<12} {:<38} {:<5} {:>3} {:>8} {:>6} {:>7} {:>6} {:>7} {:>7} {:>6} {:>6} {:>8}".format(
                    r["service"], r["pod"][:38], r["ready"], r["restarts"],
                    fmt(r.get("count")), fmt(r.get("errors")),
                    fmt(r.get("rps"), "{:.1f}"),
                    fmt(None if r.get("error_rate") is None else 100 * r["error_rate"], "{:.1f}"),
                    fmt(r.get("p50_ms"), "{:.1f}"), fmt(r.get("p99_ms"), "{:.1f}"),
                    fmt(r.get("cpu_pct"), "{:.1f}"), fmt(r.get("rss_mb"), "{:.0f}M"),
                    net,
                ))
        if not rows:
            lines.append("(no ChargeFlow pods found in namespace {})".format(NAMESPACE))

        sys.stdout.write("\033[2J\033[H" + "\n".join(lines) + "\n")
        sys.stdout.flush()

        if writer:
            for r in rows:
                writer.writerow({k: r.get(k) for k in CSV_FIELDS})
            csv_file.flush()

        time.sleep(max(0, args.interval - (time.time() - now)))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
