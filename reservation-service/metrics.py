"""Per-instance request metrics for ChargeFlow services.

Self-contained so any service can copy this file and call:

    import metrics
    metrics.install(app, "reservation")

GET /metrics then returns this instance's request count, error count
(5xx only; 4xx such as a 409 conflict are expected answers), p50/p99
latency over a rolling window, and process CPU, memory, and network bytes.
scripts/dashboard.py polls /metrics on every pod.

A request dropped because the process died is never recorded here, so
crash errors must be counted by the client (the load generator).
"""
import os
import socket
import threading
import time
from collections import deque

from fastapi import Request

try:
    import resource  # Unix only; Windows can still import this module.
except ImportError:
    resource = None

# Short enough that a failure shows up within seconds on the dashboard.
WINDOW_SECONDS = int(os.getenv("METRICS_WINDOW_SECONDS", "15"))
SKIP_PATHS = {"/metrics", "/health", "/ready"}

_lock = threading.Lock()
_started = time.time()
_total = {"count": 0, "errors": 0}
_routes = {}  # "POST /reservations" -> {"count", "errors"}
_window = deque()  # (finished_at, latency_ms, is_error)


def _record(route, latency_ms, status):
    now = time.time()
    is_error = status >= 500
    with _lock:
        _total["count"] += 1
        _total["errors"] += is_error
        stats = _routes.setdefault(route, {"count": 0, "errors": 0})
        stats["count"] += 1
        stats["errors"] += is_error
        _window.append((now, latency_ms, is_error))
        while _window and _window[0][0] < now - WINDOW_SECONDS:
            _window.popleft()


def _percentile(ordered, p):
    if not ordered:
        return None
    index = min(len(ordered) - 1, int(round(p / 100 * (len(ordered) - 1))))
    return round(ordered[index], 1)


def _rss_bytes():
    try:
        with open("/proc/self/statm") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except OSError:  # not Linux; fall back to peak RSS where available
        if resource is None:
            return None
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024


def _network_bytes():
    """Bytes received/sent on the pod's network interfaces (excluding loopback)."""
    rx = tx = 0
    try:
        with open("/proc/net/dev") as f:
            for line in f.readlines()[2:]:
                name, data = line.split(":", 1)
                if name.strip() == "lo":
                    continue
                fields = data.split()
                rx += int(fields[0])
                tx += int(fields[8])
    except OSError:
        return None, None
    return rx, tx


def snapshot(service):
    now = time.time()
    with _lock:
        while _window and _window[0][0] < now - WINDOW_SECONDS:
            _window.popleft()
        latencies = sorted(item[1] for item in _window)
        window_errors = sum(item[2] for item in _window)
        total = dict(_total)
        routes = {k: dict(v) for k, v in _routes.items()}

    elapsed = min(WINDOW_SECONDS, now - _started) or 1
    rx, tx = _network_bytes()
    return {
        "service": service,
        "instance": os.getenv("HOSTNAME") or socket.gethostname(),
        "uptime_seconds": round(now - _started, 1),
        "total": total,
        "window": {
            "seconds": WINDOW_SECONDS,
            "count": len(latencies),
            "rps": round(len(latencies) / elapsed, 2),
            "errors": window_errors,
            "error_rate": round(window_errors / len(latencies), 4) if latencies else 0.0,
            "p50_ms": _percentile(latencies, 50),
            "p99_ms": _percentile(latencies, 99),
        },
        "routes": routes,
        "process": {
            # Cumulative CPU seconds; the dashboard turns deltas into CPU %.
            "cpu_seconds": round(time.process_time(), 3),
            "rss_bytes": _rss_bytes(),
            "net_rx_bytes": rx,
            "net_tx_bytes": tx,
        },
    }


def install(app, service):
    @app.middleware("http")
    async def record_request(request: Request, call_next):
        if request.url.path in SKIP_PATHS:
            return await call_next(request)
        started = time.perf_counter()
        status = 500  # an unhandled exception counts as a server error
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = request.scope.get("route")
            path = route.path if route is not None else "unmatched"
            _record(
                f"{request.method} {path}",
                (time.perf_counter() - started) * 1000,
                status,
            )

    @app.get("/metrics", include_in_schema=False)
    def get_metrics():
        return snapshot(service)
