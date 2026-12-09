"""Station metric contract checks, run in the Linux test image."""

import importlib.util
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest


@pytest.fixture
def metrics():
    path = Path(__file__).resolve().parents[1] / "station-service/metrics.py"
    spec = importlib.util.spec_from_file_location("isolated_station_metrics", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def app_with_metrics(metrics):
    app = FastAPI()
    metrics.install(app, "station")

    @app.get("/stations")
    def stations(): return {"stations": []}

    @app.get("/health")
    def health(): return {"status": "healthy"}

    @app.get("/ready")
    def ready(): return {"status": "ready"}

    @app.get("/unavailable", status_code=503)
    def unavailable(): return {"detail": "database unavailable"}

    return app


def test_station_metrics_exclude_probes_and_metrics_polling(metrics, monkeypatch):
    monkeypatch.setenv("HOSTNAME", "station-test-instance")
    with TestClient(app_with_metrics(metrics)) as client:
        for _ in range(3):
            client.get("/health")
            client.get("/ready")
            snapshot = client.get("/metrics").json()
        assert snapshot["service"] == "station"
        assert snapshot["instance"] == "station-test-instance"
        assert snapshot["total"] == {"count": 0, "errors": 0}
        assert snapshot["window"]["p99_ms"] is None


def test_station_metrics_count_requests_and_server_errors(metrics):
    with TestClient(app_with_metrics(metrics)) as client:
        client.get("/stations")
        client.get("/does-not-exist")  # 404 is not a server error.
        client.get("/unavailable")
        snapshot = client.get("/metrics").json()
    assert snapshot["total"] == {"count": 3, "errors": 1}
    assert snapshot["window"]["error_rate"] == pytest.approx(1 / 3, abs=0.0001)
    assert snapshot["window"]["p50_ms"] >= 0
    assert snapshot["window"]["p99_ms"] >= snapshot["window"]["p50_ms"]
    assert snapshot["routes"]["GET /stations"]["count"] == 1
    assert set(snapshot["process"]) == {"cpu_seconds", "rss_bytes", "net_rx_bytes", "net_tx_bytes"}
    assert snapshot["process"]["rss_bytes"] > 0


def test_station_metrics_expire_old_samples_but_preserve_totals(metrics, monkeypatch):
    monkeypatch.setattr(metrics, "_started", 100)
    monkeypatch.setattr(metrics.time, "time", lambda: 100)
    metrics._record("GET /stations", 12.0, 200)
    monkeypatch.setattr(metrics.time, "time", lambda: 100 + metrics.WINDOW_SECONDS + 1)
    snapshot = metrics.snapshot("station")
    assert snapshot["total"]["count"] == 1
    assert snapshot["window"]["count"] == 0
    assert snapshot["window"]["p50_ms"] is None
    assert snapshot["window"]["p99_ms"] is None


def test_station_metrics_record_unhandled_errors(metrics):
    app = app_with_metrics(metrics)

    @app.get("/unexpected-error")
    def unexpected_error(): raise RuntimeError("simulated server error")

    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/unexpected-error").status_code == 500
        assert client.get("/metrics").json()["total"]["errors"] == 1
