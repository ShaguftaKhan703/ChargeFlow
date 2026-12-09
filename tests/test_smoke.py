"""Functional review demo. Requires the running Compose stack and seed data.

Run on an otherwise idle demo database with an empty station 1 queue.
Override hosts with STATION_URL, RESERVATION_URL, and QUEUE_URL if needed.
"""

import os
import uuid
from datetime import datetime, timedelta, timezone

import httpx


def test_three_service_review_demo():
    station_url = os.getenv("STATION_URL", "http://localhost:8001")
    reservation_url = os.getenv("RESERVATION_URL", "http://localhost:8002")
    queue_url = os.getenv("QUEUE_URL", "http://localhost:8003")

    with (
        httpx.Client(base_url=station_url, timeout=15) as station,
        httpx.Client(base_url=reservation_url, timeout=15) as reservation,
        httpx.Client(base_url=queue_url, timeout=15) as queue,
    ):
        for client in (station, reservation, queue):
            assert client.get("/health").status_code == 200
            assert client.get("/ready").status_code == 200

        stations = station.get("/stations")
        assert stations.status_code == 200
        assert any(item["station_id"] == 1 for item in stations.json()["stations"])
        proxy = queue.get("/queues/stations")
        assert proxy.status_code == 200
        assert proxy.json()["data"] == stations.json()
        chargers = station.get("/stations/1/chargers")
        assert chargers.status_code == 200 and chargers.json()["chargers"]
        assert queue.get("/queues/stations/999999/chargers").status_code == 404
        assert station.patch("/chargers/1/status", json={"status": "reserved"}).status_code == 400

        waiting = queue.get("/queues/1")
        assert waiting.status_code == 200
        assert waiting.json()["queue"] == [], "Use an empty station 1 queue; do not assign another driver's entry"
        user_id = 20
        start = datetime.now(timezone.utc) + timedelta(days=2, hours=uuid.uuid4().int % (24 * 365))
        window = {"start_time": start.isoformat(), "end_time": (start + timedelta(hours=1)).isoformat()}
        reservation_id = None
        joined = False
        try:
            join = queue.post("/queues/1/join", json={"user_id": user_id})
            assert join.status_code == 201, join.text
            joined = True
            assert queue.post("/queues/1/join", json={"user_id": user_id}).status_code == 409
            entries = queue.get("/queues/1").json()["queue"]
            assert entries[0]["user_id"] == user_id and entries[0]["position"] == 1

            assigned = queue.post("/queues/1/assign", json=window)
            assert assigned.status_code == 200, assigned.text
            body = assigned.json()
            reservation_id = body["reservation"]["reservation_id"]
            assert body["queue_entry"]["status"] == "assigned"
            assert body["queue_entry"]["user_id"] == user_id
            assert body["reservation"]["user_id"] == user_id
            assert body["reservation"]["charger_id"] in {
                charger["charger_id"] for charger in chargers.json()["chargers"]
            }
            fetched = reservation.get(f"/reservations/{reservation_id}")
            assert fetched.status_code == 200 and fetched.json()["status"] == "confirmed"
            conflict = reservation.post("/reservations", json={
                "user_id": 19, "charger_id": body["reservation"]["charger_id"], **window,
            })
            assert conflict.status_code == 409
            assert queue.get("/queues/1").json()["queue"] == []
        finally:
            if reservation_id is not None:
                cancelled = reservation.delete(f"/reservations/{reservation_id}")
                assert cancelled.status_code == 200
            if joined:
                left = queue.delete("/queues/1/leave", params={"user_id": user_id})
                assert left.status_code in (200, 404)
