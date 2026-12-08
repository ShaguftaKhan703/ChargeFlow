"""Capture a short baseline using seeded users with no active queue entries.

python scripts/measure_local.py
Runs the existing proposal workload for 75 seconds, captures the dashboard and
per-pod resources, restores charger statuses, and cancels its own new bookings.
No assignment requests are sent. Do not run concurrently with manual writes.
"""

import csv
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import time
import urllib.error
import urllib.request
from service_access import internal_headers


OUT = Path("results/shared-checks/baseline")
BASE = "http://127.0.0.1:18081"


def api(path, method="GET", body=None):
    request = urllib.request.Request(BASE + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **internal_headers()})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def sql_json(query):
    # psql() prints SQL results; query only synthetic IDs/statuses, never secrets.
    from dev import k
    text = k("exec", "postgres-0", "--", "psql", "-U", "chargeflow", "-d", "chargeflow", "-tA",
             "-v", "ON_ERROR_STOP=1", "-c", query, capture=True)
    return json.loads(text)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    if (OUT / "resources.json").exists():
        raise SystemExit("Saved baseline already exists; archive it before a new run.")
    queue_query = "SELECT COALESCE(json_agg(row_to_json(q) ORDER BY queue_id),'[]'::json) FROM (SELECT * FROM queue_entries WHERE status IN ('waiting','assigning')) q"
    original_queue = sql_json(queue_query)
    blocked = {int(q["user_id"]) for q in original_queue}
    users = sorted(set(range(1, 21)) - blocked)
    if not users:
        raise SystemExit("No idle seeded identities available; no load was started.")
    stations = api("/api/station/stations")["stations"]
    chargers = [c for s in stations for c in api(f"/api/station/stations/{s['station_id']}/chargers")["chargers"]]
    if any(c["status"] not in {"available", "charging", "offline"} for c in chargers):
        raise SystemExit("Legacy equipment status cannot be safely restored by the API.")
    before_id = sql_json("SELECT COALESCE(max(reservation_id),0) FROM reservations")
    booking_date = f"{random.randint(2040, 2090)}-{random.randint(1,12):02d}-{random.randint(1,28):02d}"
    env = dict(os.environ, PYTHONUNBUFFERED="1", CHARGEFLOW_USER_IDS=",".join(map(str, users)),
               CHARGEFLOW_BASE_URL=BASE, CHARGEFLOW_BOOKING_DATE=booking_date,
               CHARGEFLOW_REQUEST_LOG=str(OUT / "requests.csv"), CHARGEFLOW_CONFLICTS_CSV=str(OUT / "conflicts.csv"))
    load = dashboard = None
    try:
        with (OUT / "load.log").open("w") as log, (OUT / "dashboard.txt").open("w") as screen:
            load = subprocess.Popen([sys.executable,"-m","locust","-f","load-test/locustfile.py,scripts/locust_request_log.py",
                "--headless","-u",str(len(users)),"-r",str(len(users)),"-t","75s","--only-summary",
                "--csv",str(OUT / "locust")], env=env, stdout=log, stderr=subprocess.STDOUT)
            dashboard = subprocess.Popen([sys.executable,"scripts/dashboard.py","--csv",str(OUT / "dashboard.csv")],
                stdout=screen, stderr=subprocess.STDOUT, env=env)
            print(f"Measuring {len(users)} idle users; preserving active users {sorted(blocked)}.", flush=True)
            time.sleep(10)
            subprocess.run([sys.executable,"scripts/capture_resources.py","--seconds","45","--out",str(OUT / "resources.json")], check=True)
            code = load.wait(timeout=60)
            if code not in (0, 1):
                raise RuntimeError(f"Locust returned {code}; inspect {OUT / 'load.log'}")
            print(f"Locust exit={code}; client errors are retained in the measurement.", flush=True)
    finally:
        for process in (load, dashboard):
            if process is not None and process.poll() is None:
                process.terminate(); process.wait(timeout=15)
        # Only these idle identities and this run's new reservation IDs qualify.
        for s in stations:
            for entry in api(f"/api/queue/queues/{s['station_id']}")["queue"]:
                if entry["user_id"] in users:
                    api(f"/api/queue/queues/{s['station_id']}/leave?user_id={entry['user_id']}", "DELETE")
        ids = ",".join(map(str,users))
        reservations = sql_json(f"SELECT COALESCE(json_agg(reservation_id),'[]'::json) FROM reservations WHERE reservation_id>{int(before_id)} AND user_id IN ({ids}) AND start_time::date='{booking_date}'::date AND status='confirmed'")
        for reservation in reservations:
            api(f"/api/reservation/reservations/{reservation}", "DELETE")
        for c in chargers:
            api(f"/api/station/chargers/{c['charger_id']}/status", "PATCH", {"status":c["status"]})
        remaining = sql_json(queue_query)
        if remaining != original_queue:
            raise RuntimeError("Active queue changed; inspect before claiming preservation.")
    resources = json.loads((OUT / "resources.json").read_text())
    start = max(p["time"] for p in resources["first"])
    end = min(p["time"] for p in resources["last"])
    with (OUT / "requests.csv").open() as f:
        requests = [r for r in csv.DictReader(f) if start <= float(r["time"]) < end]
    if not requests or end <= start:
        raise RuntimeError("No valid common measurement window")
    cores = sum(p["cpu_cores"] for p in resources["per_pod"])
    memory = sum(p["memory_bytes_mean_of_two"] for p in resources["per_pod"]) / 2**30
    # AWS public example rates checked 2026-12-01, Linux/x86, us-east-1.
    cpu_price = 0.000011244; memory_price = 0.000001235
    rps = len(requests)/(end-start)
    capacity_hour = 3600 * (4.25*cpu_price + 8.5*memory_price)
    reservation_rows = [r for r in requests if r["name"].startswith("/api/reservation")]
    reservation_bad = sum(r["outcome"] == "fail" or float(r["ms"]) >= 500 for r in reservation_rows)
    reservation_budget = len(reservation_rows) // 100
    summary = {"users":len(users),"user_ids":users,"preserved_active_users":sorted(blocked),
        "locust_exit":code,"client_failures_in_window":sum(r["outcome"] == "fail" for r in requests),
        "booking_date":booking_date,"seconds":end-start,"client_requests":len(requests),
        "client_rps":len(requests)/(end-start),"cpu_cores":cores,"memory_gib_two_samples":memory,
        "cpu_usd_per_core_second":cpu_price,"memory_usd_per_gib_second":memory_price,
        "usage_reference_usd_per_1000":(cores*cpu_price+memory*memory_price)*(end-start)/len(requests)*1000,
        "capacity_compute_usd_per_hour":capacity_hour,
        "capacity_compute_usd_per_1000":capacity_hour/(rps*3600)*1000,
        "reservation_slo_common_window":{"requests":len(reservation_rows),"bad":reservation_bad,
            "budget":reservation_budget,"met":bool(reservation_rows) and reservation_bad<=reservation_budget},
        "git_commit":subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
        "git_dirty":bool(subprocess.check_output(["git","status","--porcelain","--untracked-files=no"],text=True).strip()),
        "model":"Usage-based reference only, not a Fargate invoice; excludes provisioned idle capacity, storage, control plane and egress. Local demo has no cloud bill.",
        "original_active_queue_preserved":True}
    (OUT / "summary.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    deployments = json.loads(subprocess.check_output(["kubectl","--context","docker-desktop","-n","chargeflow","get","deploy","-o","json"],text=True))
    (OUT / "images.json").write_text(json.dumps({d["metadata"]["name"]:d["spec"]["template"]["spec"]["containers"][0]["image"] for d in deployments["items"]},indent=2),encoding="utf-8")
    lines = ["# Measured local resource and cost reference", "",
        f"Users: {len(users)}. Window: {end-start:.2f}s. Client requests: {len(requests)}. Rate: {rps:.2f}/s.",
        f"Unexpected client failures in window: {summary['client_failures_in_window']}.", "",
        "| Pod | CPU cores | Memory MiB (two samples) | RX KiB/s | TX KiB/s |",
        "|---|---:|---:|---:|---:|"]
    for p in resources["per_pod"]:
        lines.append(f"| {p['pod']} | {p['cpu_cores']:.4f} | {p['memory_bytes_mean_of_two']/2**20:.2f} | {p['rx_bytes_per_second']/1024:.2f} | {p['tx_bytes_per_second']/1024:.2f} |")
    lines += ["",f"Observed CPU: {cores:.4f} cores; observed cgroup memory: {memory:.4f} GiB.",
        f"Reservation latency/availability SLO in this common window: {reservation_bad} bad / {len(reservation_rows)} requests, budget {reservation_budget}; {'MET' if summary['reservation_slo_common_window']['met'] else 'MISSED'}. This is not Evan's different run or the full 75s window.",
        f"Usage-based reference: USD {summary['usage_reference_usd_per_1000']:.8f} per 1,000 client requests.",
        f"Illustrative requested-capacity compute: USD {capacity_hour:.6f}/hour, or USD {summary['capacity_compute_usd_per_1000']:.8f} per 1,000 client requests at this rate.","",
        "Rates, formulas, exclusions, tenant boundary and 10x limitations: docs/cost-and-tenancy.md.",
        "Network is all non-loopback interface traffic, including internal hops/monitoring, not billable internet bytes.",
        "No pods changed or restarted during the accepted capture. Original active queue entries and charger statuses were preserved."]
    (OUT / "cost.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    print(json.dumps(summary,indent=2))


if __name__ == "__main__":
    main()
