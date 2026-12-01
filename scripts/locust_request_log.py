"""Locust add-on: log every request to a CSV for SLO and phase analysis.

Load it next to the team's locustfile (it adds no users or tasks):

    locust -f load-test/locustfile.py,scripts/locust_request_log.py ...

Each row is one request as the client saw it: wall-clock time it finished,
method, name, HTTP status (0 = no response, e.g. connection dropped), latency
in ms, and an outcome:

    ok        2xx (or any response the locustfile accepted)
    conflict  409 that the locustfile counts as an expected business outcome
    fail      anything the locustfile marked as a failure, including 5xx,
              unexpected 4xx, timeouts, and dropped connections

Set CHARGEFLOW_REQUEST_LOG (default results/requests.csv).
"""
import csv
import os
import threading
import time

from locust import events

PATH = os.getenv("CHARGEFLOW_REQUEST_LOG", "results/requests.csv")

_lock = threading.Lock()
_file = None
_writer = None


@events.test_start.add_listener
def _open(environment, **kwargs):
    global _file, _writer
    os.makedirs(os.path.dirname(PATH) or ".", exist_ok=True)
    _file = open(PATH, "w", newline="", encoding="utf-8")
    _writer = csv.writer(_file)
    _writer.writerow(["time", "method", "name", "status", "ms", "outcome"])


@events.request.add_listener
def _log(request_type, name, response_time, response=None, exception=None, **kwargs):
    if _writer is None:
        return
    status = getattr(response, "status_code", 0) or 0
    if exception is not None:
        outcome = "fail"
    elif status == 409:
        outcome = "conflict"
    else:
        outcome = "ok"
    with _lock:
        _writer.writerow([
            f"{time.time():.3f}", request_type, name, status,
            f"{response_time:.1f}", outcome,
        ])


@events.test_stop.add_listener
def _close(environment, **kwargs):
    with _lock:
        if _file is not None:
            _file.flush()
            _file.close()
