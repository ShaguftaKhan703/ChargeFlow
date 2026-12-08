#!/usr/bin/env python3
"""Repeatable Reservation Service experiments under load, with a saved report.

    python scripts/experiment.py failure              # kill 1 of 2 replicas (crash)
    python scripts/experiment.py failure --mode delete
    python scripts/experiment.py scale --from 1 --to 3
    python scripts/experiment.py report results/<run-folder>   # recompute
    python scripts/experiment.py cleanup      # take load users out of queues

Each run writes results/<time>-<kind>/ containing:
    requests.csv  every request as the load generator saw it
    pods.csv      per-pod /metrics and CPU-throttling samples
    events.csv    timeline: load start, injection, recovery, scaling
    locust_*.csv  Locust's own statistics
    report.md     before/during/after table, SLO and error budget, requests
                  and CPU per Reservation pod, and the data check

Load comes from the team's Locust file through the frontend entry point
(http://127.0.0.1:18081). Needs Python 3.9+, kubectl, and `pip install
locust`; the crash mode also needs Docker Desktop's kind node (as in
scripts/dev.py). Only the standard library is used beyond Locust.

The SLO is defined in SLO.md and checked here: the share of Reservation API
requests that get an expected answer (2xx, or a 409 business conflict) in
under --slo-ms, against --slo-target, over the run.
"""
import argparse
import csv
import json
import os
import random
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from service_access import internal_headers
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import dashboard  # noqa: E402  (pod listing and /metrics fetching)

NS = "chargeflow"
DEPLOY = "reservation-service"
WARMUP = 10       # seconds of load ignored at the start
SETTLE = 10       # seconds after recovery/scale before "after" begins
SAMPLE_EVERY = 2  # seconds between pod samples
CGROUP_APPS = ("reservation-service", "chargeflow-frontend", "postgres")


# ----------------------------------------------------------------- helpers

def kubectl(*args, timeout=10, check=True):
    result = subprocess.run(["kubectl", "-n", NS, *args], capture_output=True,
                            text=True, timeout=timeout)
    if check and result.returncode != 0:
        raise RuntimeError(f"kubectl {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


def ready_replicas():
    data = json.loads(kubectl("get", "deploy", DEPLOY, "-o", "json"))
    return data["status"].get("readyReplicas", 0), data["spec"]["replicas"]


def wait_ready(replicas, timeout=180):
    deadline = time.time() + timeout
    while time.time() < deadline:
        ready, wanted = ready_replicas()
        if ready == wanted == replicas:
            return
        time.sleep(1)
    raise RuntimeError(f"{DEPLOY} did not reach {replicas} ready replicas")


class Events:
    def __init__(self, path):
        self.path = path
        with open(path, "w", newline="") as f:
            csv.writer(f).writerow(["time", "event", "detail"])

    def log(self, event, detail=""):
        now = time.time()
        with open(self.path, "a", newline="") as f:
            csv.writer(f).writerow([f"{now:.3f}", event, detail])
        print(f"{datetime.fromtimestamp(now):%H:%M:%S}  {event}  {detail}", flush=True)
        return now


# --------------------------------------------------------------- sampling

def cgroup_cpu(pod):
    """cgroup v2 cpu.stat for a pod's first container: usage and throttling."""
    try:
        text = kubectl("exec", pod, "--", "cat", "/sys/fs/cgroup/cpu.stat", timeout=5)
    except (RuntimeError, subprocess.TimeoutExpired):
        return {}
    stats = dict(line.split() for line in text.splitlines() if len(line.split()) == 2)
    return {k: int(stats[k]) for k in ("usage_usec", "nr_periods", "nr_throttled") if k in stats}


def pod_app(pod_name):
    for app in (*dashboard.SERVICES, *CGROUP_APPS):
        if pod_name.startswith(app):
            return app
    return "other"


class Sampler(threading.Thread):
    """Every few seconds: /metrics from each API pod, cpu.stat from key pods."""

    FIELDS = ["time", "app", "pod", "ready", "restarts", "count", "errors",
              "cpu_seconds", "rss_bytes", "cg_usage_usec", "cg_periods", "cg_throttled"]

    def __init__(self, path):
        super().__init__(daemon=True)
        self.path = path
        self.stop = threading.Event()
        self.pool = ThreadPoolExecutor(max_workers=8)

    def run(self):
        with open(self.path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=self.FIELDS)
            writer.writeheader()
            while not self.stop.is_set():
                started = time.time()
                try:
                    self.sample(writer)
                    f.flush()
                except Exception as e:  # keep sampling through transient errors
                    print(f"  (sampler: {e})", file=sys.stderr)
                self.stop.wait(max(0, SAMPLE_EVERY - (time.time() - started)))

    def sample(self, writer):
        now = time.time()
        api_pods = dashboard.list_pods()
        selector = "app in ({})".format(",".join(CGROUP_APPS))
        items = json.loads(kubectl("get", "pods", "-l", selector, "-o", "json"))["items"]
        cg_pods = [i["metadata"]["name"] for i in items if i["status"].get("phase") == "Running"]

        metrics = dict(zip([p["name"] for p in api_pods],
                           self.pool.map(dashboard.fetch_metrics, api_pods)))
        cgroups = dict(zip(cg_pods, self.pool.map(cgroup_cpu, cg_pods)))
        info = {p["name"]: p for p in api_pods}

        for name in sorted(set(metrics) | set(cgroups)):
            m, cg, p = metrics.get(name) or {}, cgroups.get(name) or {}, info.get(name, {})
            writer.writerow({
                "time": f"{now:.3f}", "app": pod_app(name), "pod": name,
                "ready": p.get("ready", ""), "restarts": p.get("restarts", ""),
                "count": m.get("total", {}).get("count", ""),
                "errors": m.get("total", {}).get("errors", ""),
                "cpu_seconds": m.get("process", {}).get("cpu_seconds", ""),
                "rss_bytes": m.get("process", {}).get("rss_bytes", ""),
                "cg_usage_usec": cg.get("usage_usec", ""),
                "cg_periods": cg.get("nr_periods", ""),
                "cg_throttled": cg.get("nr_throttled", ""),
            })


# ------------------------------------------------------------------- load

def start_load(args, out, duration):
    env = dict(os.environ)
    env["SERVICE_API_KEY"] = internal_headers()["X-Service-Key"]
    # A fresh booking date per run, so earlier runs' bookings do not turn
    # every creation into a conflict.
    date = f"{random.randint(2028, 2036)}-{random.randint(1, 12):02d}-{random.randint(1, 28):02d}"
    env.update({
        "CHARGEFLOW_BASE_URL": args.url,
        "CHARGEFLOW_BOOKING_DATE": date,
        "CHARGEFLOW_REQUEST_LOG": str(out / "requests.csv"),
        "CHARGEFLOW_CONFLICTS_CSV": str(out / "expected-conflicts.csv"),
    })
    files = f"{args.locustfile},{ROOT / 'scripts' / 'locust_request_log.py'}"
    command = [sys.executable, "-m", "locust", "-f", files, "--headless",
               "-u", str(args.users), "-r", str(args.users), "-t", f"{duration}s",
               "--csv", str(out / "locust"), "--csv-full-history", "--only-summary"]
    log = open(out / "locust.log", "w")
    return subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT), date


# ---------------------------------------------------------------- actions

def crash_pod(pod):
    """SIGKILL the container: no graceful shutdown, like a process crash."""
    node = kubectl("get", "pod", pod, "-o", "jsonpath={.spec.nodeName}").strip()
    container = subprocess.run(
        ["docker", "exec", node, "crictl", "ps", "-q", "--name", DEPLOY,
         "--label", f"io.kubernetes.pod.name={pod}"],
        capture_output=True, text=True, check=True).stdout.split()[0]
    subprocess.run(["docker", "exec", node, "crictl", "stop", "--timeout", "0", container],
                   capture_output=True, check=True)


def watch_recovery(events, wanted, timeout=120):
    """Record when the loss became visible and when all replicas were ready again."""
    deadline, lost = time.time() + timeout, None
    while time.time() < deadline:
        ready, _ = ready_replicas()
        if ready < wanted and lost is None:
            lost = events.log("replica-lost", f"ready={ready}/{wanted}")
        elif ready >= wanted and lost is not None:
            return events.log("recovered", f"ready={ready}/{wanted}")
        elif lost is None and time.time() > deadline - timeout + 15:
            # Never observed a ready-count drop within 15s.
            return events.log("recovered", f"ready={ready}/{wanted} (no drop observed)")
        time.sleep(0.5)
    raise RuntimeError("Replicas did not recover within the timeout; inspect the pods.")


def leave_queues(url, users, stations=(1, 2, 3)):
    """Take the load generator's drivers out of every queue, through the Queue
    API. Locust stops mid-task, leaving some waiting; the integration tests
    need empty queues."""
    left = 0
    for user in range(1, users + 1):
        for station in stations:
            request = urllib.request.Request(
                f"{url}/api/queue/queues/{station}/leave?user_id={user}", method="DELETE",
                headers=internal_headers())
            try:
                urllib.request.urlopen(request, timeout=5)
                left += 1
            except urllib.error.HTTPError as e:
                if e.code != 404:  # 404: this user was not waiting there
                    raise
    return left


DATA_CHECK_SQL = """
SELECT 'overlapping_confirmed_pairs', count(*) FROM reservations a
JOIN reservations b ON a.charger_id = b.charger_id AND a.reservation_id < b.reservation_id
 AND a.status = 'confirmed' AND b.status = 'confirmed'
 AND tstzrange(a.start_time, a.end_time, '[)') && tstzrange(b.start_time, b.end_time, '[)');
SELECT 'duplicate_assignment_ids', count(*) FROM (SELECT assignment_id FROM reservations
 WHERE assignment_id IS NOT NULL GROUP BY assignment_id HAVING count(*) > 1) d;
SELECT 'confirmed_reservations', count(*) FROM reservations WHERE status = 'confirmed';
"""


def data_check():
    result = subprocess.run(
        ["kubectl", "-n", NS, "exec", "-i", "postgres-0", "--", "psql", "-U", "chargeflow",
         "-d", "chargeflow", "-tA", "-F", " ", "-v", "ON_ERROR_STOP=1"],
        input=DATA_CHECK_SQL, capture_output=True, text=True, timeout=60, check=True)
    return {k: int(v) for k, v in (line.split() for line in result.stdout.split("\n") if line.strip())}


# ----------------------------------------------------------- experiments

def run_failure(args):
    ready, wanted = ready_replicas()
    if ready < 2:
        raise SystemExit(f"Need at least 2 ready Reservation replicas (have {ready}). "
                         "Run: python scripts/experiment.py ... after `kubectl -n chargeflow "
                         "scale deploy reservation-service --replicas=2`.")
    out, events = prepare(args, f"failure-{args.mode}")
    sampler = Sampler(out / "pods.csv")
    sampler.start()
    load, date = start_load(args, out, args.baseline + args.after)
    events.log("load-start", f"users={args.users} booking_date={date} replicas={wanted}")

    time.sleep(args.baseline)
    pod = kubectl("get", "pods", "-l", f"app={DEPLOY}", "-o",
                  "jsonpath={.items[0].metadata.name}").strip()
    events.log("inject", f"mode={args.mode} pod={pod}")
    if args.mode == "crash":
        crash_pod(pod)
    else:
        kubectl("delete", "pod", pod, "--wait=false")
    watch_recovery(events, wanted)

    finish(load, sampler, events, out, args)


def run_scale(args):
    out, events = prepare(args, f"scale-{args.start}-to-{args.end}")
    events.log("prepare", f"scaling {DEPLOY} to {args.start}")
    kubectl("scale", "deploy", DEPLOY, f"--replicas={args.start}")
    wait_ready(args.start)
    time.sleep(5)

    sampler = Sampler(out / "pods.csv")
    sampler.start()
    load, date = start_load(args, out, args.baseline + args.after)
    events.log("load-start", f"users={args.users} booking_date={date} replicas={args.start}")

    time.sleep(args.baseline)
    events.log("scale", f"{args.start} -> {args.end}")
    kubectl("scale", "deploy", DEPLOY, f"--replicas={args.end}")
    wait_ready(args.end)
    events.log("scaled", f"ready={args.end}/{args.end}")

    finish(load, sampler, events, out, args)
    print(f"\n{DEPLOY} is left at {args.end} replicas. The failure experiment needs >= 2.")


def prepare(args, kind):
    if not Path(args.locustfile).exists():
        raise SystemExit(f"Locust file not found: {args.locustfile} (set --locustfile)")
    out = ROOT / "results" / f"{datetime.now():%Y%m%d-%H%M%S}-{kind}"
    out.mkdir(parents=True)
    settings = dict(vars(args))
    settings["git_commit"] = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    settings["git_dirty"] = bool(subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=no"],
        cwd=ROOT, capture_output=True, text=True,
    ).stdout.strip())
    settings["images"] = kubectl(
        "get", "deploy", "-o",
        "jsonpath={range .items[*]}{.metadata.name}={.spec.template.spec.containers[0].image}{'\\n'}{end}",
        check=False,
    ).splitlines()
    (out / "settings.json").write_text(json.dumps(settings, indent=2, default=str))
    print(f"Writing to {out.relative_to(ROOT)}", flush=True)
    return out, Events(out / "events.csv")


def finish(load, sampler, events, out, args):
    code = load.wait()
    events.log("load-end", f"locust exit={code}")
    time.sleep(SAMPLE_EVERY)
    sampler.stop.set()
    sampler.join()
    events.log("queue-cleanup", f"left={leave_queues(args.url, args.users)}")
    check = data_check()
    (out / "data-check.json").write_text(json.dumps(check, indent=2))
    events.log("data-check", " ".join(f"{k}={v}" for k, v in check.items()))
    print()
    print(write_report(out, args.slo_ms, args.slo_target))


# ------------------------------------------------------------------ report

def percentile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, int(round(p / 100 * len(ordered) + 0.5)) - 1))]


def load_events(out):
    with open(out / "events.csv") as f:
        rows = list(csv.DictReader(f))
    return [(float(r["time"]), r["event"], r["detail"]) for r in rows]


def phases(events):
    """(name, start, end) windows derived from the timeline."""
    first = {}
    for t, name, _ in events:
        first.setdefault(name, t)
    start, end = first["load-start"] + WARMUP, first.get("load-end", time.time()) - 2
    if "inject" in first:
        change, back = first["inject"], first.get("recovered", first["inject"])
    else:
        change, back = first["scale"], first.get("scaled", first["scale"])
    return [("before", start, change), ("during", change, back + SETTLE),
            ("after", back + SETTLE, end)]


def summarize(requests, t0, t1, slo_ms):
    rows = [r for r in requests if t0 <= r["time"] < t1]
    res = [r for r in rows if r["name"].startswith("/api/reservation")]
    seconds = max(t1 - t0, 1e-9)

    def block(items):
        fails = sum(r["outcome"] == "fail" for r in items)
        good = sum(r["outcome"] != "fail" and r["ms"] < slo_ms for r in items)
        return {
            "requests": len(items), "rps": len(items) / seconds,
            "fails": fails, "fail_pct": 100 * fails / len(items) if items else 0,
            "conflicts": sum(r["outcome"] == "conflict" for r in items),
            "p50": percentile([r["ms"] for r in items], 50),
            "p99": percentile([r["ms"] for r in items], 99),
            "good": good, "bad": len(items) - good,
        }

    statuses = {}
    for r in rows:
        if r["outcome"] == "fail":
            statuses[r["status"]] = statuses.get(r["status"], 0) + 1
    return {"seconds": seconds, "all": block(rows), "reservation": block(res),
            "fail_statuses": statuses}


def pod_usage(samples, t0, t1):
    """Per Reservation pod in [t0, t1): requests served, CPU, throttling."""
    by_pod = {}
    for s in samples:
        if s["app"] == DEPLOY:
            by_pod.setdefault(s["pod"], []).append(s)
    result = {}
    for pod, rows in by_pod.items():
        rows = [r for r in rows if t0 - SAMPLE_EVERY <= r["time"] <= t1]
        if len(rows) < 2:
            continue

        def increase(field):
            total, prev = 0.0, None
            for r in rows:
                value = r[field]
                if value is None:
                    continue
                if prev is not None:
                    # A restart resets counters; count what the new process did.
                    total += value - prev if value >= prev else value
                prev = value
            return total

        seconds = rows[-1]["time"] - rows[0]["time"]
        periods, throttled = increase("cg_periods"), increase("cg_throttled")
        result[pod] = {
            "requests": int(increase("count")),
            "cpu_pct": 100 * increase("cg_usage_usec") / 1e6 / seconds if seconds else None,
            "throttled_pct": 100 * throttled / periods if periods else None,
            "restarts": rows[-1]["restarts"],
        }
    return result


def number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def write_report(out, slo_ms, slo_target):
    events = load_events(out)
    with open(out / "requests.csv") as f:
        requests = [{"time": float(r["time"]), "name": r["name"], "status": r["status"],
                     "ms": float(r["ms"]), "outcome": r["outcome"]} for r in csv.DictReader(f)]
    with open(out / "pods.csv") as f:
        samples = [{**r, **{k: number(r[k]) for k in
                            ("time", "count", "cpu_seconds", "cg_usage_usec", "cg_periods", "cg_throttled")}}
                   for r in csv.DictReader(f)]
    check_path = out / "data-check.json"
    check = json.loads(check_path.read_text()) if check_path.exists() else {}

    windows = phases(events)
    summaries = {name: summarize(requests, t0, t1, slo_ms) for name, t0, t1 in windows}
    run = summarize(requests, windows[0][1], windows[-1][2], slo_ms)["reservation"]
    budget = int((1 - slo_target) * run["requests"])
    met = run["bad"] <= budget
    t_zero = windows[0][1] - WARMUP

    lines = [f"# Experiment report: {out.name}", "", "## Timeline", "",
             "| t (s) | event | detail |", "|---|---|---|"]
    lines += [f"| {t - t_zero:.1f} | {name} | {detail} |" for t, name, detail in events]

    lines += ["", "## Before / during / after (client side, through the frontend)", "",
              f"Phases skip the first {WARMUP}s of load; \"during\" runs from the change until "
              f"{SETTLE}s after recovery/readiness.", "",
              "| phase | seconds | requests | req/s | failed | fail % | p50 ms | p99 ms "
              "| Reservation req | Res. failed | Res. p50 | Res. p99 | 409s (expected) |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, _, _ in windows:
        s = summaries[name]
        a, r = s["all"], s["reservation"]
        lines.append(
            f"| {name} | {s['seconds']:.0f} | {a['requests']} | {a['rps']:.1f} | {a['fails']} "
            f"| {a['fail_pct']:.2f} | {fmt(a['p50'])} | {fmt(a['p99'])} | {r['requests']} "
            f"| {r['fails']} | {fmt(r['p50'])} | {fmt(r['p99'])} | {a['conflicts']} |")
    lines += ["", "Failed requests by HTTP status (0 = no response):", ""]
    for name, _, _ in windows:
        statuses = summaries[name]["fail_statuses"]
        lines.append(f"- {name}: " + (", ".join(f"{k}: {v}" for k, v in sorted(statuses.items()))
                                      if statuses else "none"))

    lines += ["", "## SLO and error budget (see SLO.md)", "",
              f"Indicator: share of Reservation API requests answered with 2xx or an expected "
              f"409 in under {slo_ms:.0f} ms. Target {100 * slo_target:g}% over the run.", "",
              f"- Reservation requests in the run: {run['requests']}",
              f"- Good: {run['good']} ({100 * run['good'] / max(run['requests'], 1):.3f}%)",
              f"- Bad: {run['bad']} (failed: {run['fails']}, slow but answered: "
              f"{run['bad'] - run['fails']})",
              f"- Error budget: {budget} requests ({100 * (1 - slo_target):g}% of {run['requests']})",
              f"- Budget used: {100 * run['bad'] / budget:.1f}%" if budget else "- Budget used: n/a",
              f"- Bad requests in the \"during\" phase: {summaries['during']['reservation']['bad']}",
              f"- **Objective {'MET' if met else 'MISSED'}**"]

    lines += ["", "## Reservation pods (server side)", "",
              "| phase | pod | requests served | CPU % of a core | CPU-throttled periods % | restarts |",
              "|---|---|---|---|---|---|"]
    for name, t0, t1 in windows:
        for pod, u in sorted(pod_usage(samples, t0, t1).items()):
            lines.append(f"| {name} | {pod} | {u['requests']} | {fmt(u['cpu_pct'])} "
                         f"| {fmt(u['throttled_pct'])} | {u['restarts']} |")
    lines += ["", "CPU and throttling come from each pod's cgroup (limit 500m = 50% of a core). "
              "Requests a crashed process was serving are not counted server side; see the "
              "client-side table.", ""]

    other = {}
    for name, t0, t1 in windows:
        rows = [s for s in samples if s["app"] in ("chargeflow-frontend", "postgres")
                and t0 <= s["time"] <= t1]
        for app in ("chargeflow-frontend", "postgres"):
            pts = [s for s in rows if s["app"] == app and s["cg_usage_usec"] is not None]
            if len(pts) >= 2:
                used = (pts[-1]["cg_usage_usec"] - pts[0]["cg_usage_usec"]) / 1e6
                periods = (pts[-1]["cg_periods"] or 0) - (pts[0]["cg_periods"] or 0)
                thr = (pts[-1]["cg_throttled"] or 0) - (pts[0]["cg_throttled"] or 0)
                other.setdefault(app, []).append(
                    f"{name}: CPU {100 * used / (pts[-1]['time'] - pts[0]['time']):.0f}%"
                    + (f", throttled {100 * thr / periods:.0f}% of periods" if periods else ""))
    if other:
        lines += ["Shared components (possible limits):", ""]
        lines += [f"- {app}: " + "; ".join(v) for app, v in other.items()]
        lines.append("")

    if check:
        ok = check.get("overlapping_confirmed_pairs") == 0 and check.get("duplicate_assignment_ids") == 0
        lines += ["## Data check after the run", "",
                  f"- Overlapping confirmed reservations on a charger: {check.get('overlapping_confirmed_pairs')}",
                  f"- Idempotency keys used by more than one reservation: {check.get('duplicate_assignment_ids')}",
                  f"- Confirmed reservations in the database: {check.get('confirmed_reservations')}",
                  f"- **{'PASS' if ok else 'FAIL'}**", ""]
    if any(name == "recovered" for _, name, _ in events):
        lines += ["Recovery needed no manual action: the script only injected the failure "
                  "and watched the ready-replica count.", ""]

    report = "\n".join(lines)
    (out / "report.md").write_text(report, encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(
        {"phases": summaries, "slo": {**run, "budget": budget, "met": met,
                                      "slo_ms": slo_ms, "target": slo_target},
         "data_check": check}, indent=2, default=str))
    return report


def fmt(value):
    return "-" if value is None else f"{value:.0f}" if value >= 10 else f"{value:.1f}"


# -------------------------------------------------------------------- main

def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p):
        p.add_argument("--users", type=int, default=20,
                       help="Locust users (each needs a seeded user ID; default 20)")
        p.add_argument("--baseline", type=int, default=60, help="seconds of load before the change")
        p.add_argument("--after", type=int, default=90, help="seconds of load after the change")
        p.add_argument("--url", default="http://127.0.0.1:18081")
        p.add_argument("--locustfile", default=str(ROOT / "load-test" / "locustfile.py"))
        p.add_argument("--slo-ms", type=float, default=500)
        p.add_argument("--slo-target", type=float, default=0.99)

    failure = sub.add_parser("failure", help="kill one Reservation replica under load")
    failure.add_argument("--mode", choices=("crash", "delete"), default="crash")
    common(failure)
    scale = sub.add_parser("scale", help="scale Reservation under load")
    scale.add_argument("--from", dest="start", type=int, default=1)
    scale.add_argument("--to", dest="end", type=int, default=3)
    common(scale)
    report = sub.add_parser("report", help="rebuild report.md for a saved run")
    report.add_argument("folder")
    report.add_argument("--slo-ms", type=float, default=500)
    report.add_argument("--slo-target", type=float, default=0.99)

    cleanup = sub.add_parser("cleanup", help="remove load users from all queues")
    cleanup.add_argument("--users", type=int, default=20)
    cleanup.add_argument("--url", default="http://127.0.0.1:18081")

    args = parser.parse_args()
    if args.command == "cleanup":
        print(f"Removed {leave_queues(args.url, args.users)} waiting queue entries.")
    elif args.command == "report":
        print(write_report(Path(args.folder), args.slo_ms, args.slo_target))
    elif args.command == "failure":
        run_failure(args)
    else:
        run_scale(args)


if __name__ == "__main__":
    main()
