"""Browser checks against a running Nginx frontend.

Most tests deliberately intercept APIs to exercise UI states independently of
backend availability. Set CHARGEFLOW_LIVE_UI=1 to ALSO run real mutations on
synthetic seed data. No response interception is used by that live test.
"""

import json
import os
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

BASE = os.getenv("FRONTEND_URL", "http://127.0.0.1:18080")


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("BROWSER_CHANNEL", "chrome"), headless=True)
        yield browser
        browser.close()


@pytest.fixture
def page(browser):
    context = browser.new_context(viewport={"width": 1440, "height": 1000}, timezone_id="America/Los_Angeles")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    yield page
    context.close()
    assert not errors, errors


def fixture_api(page, *, station_error=False, partial_error=False, queue_error=False, booking_error=0):
    """Synthetic responses exist only in tests, never in frontend source."""
    calls = []
    waiting = [{"queue_id": 1, "user_id": 9, "station_id": 1, "position": 1, "status": "waiting"}]

    def route(request_route):
        request = request_route.request
        url = urlparse(request.url)
        path = url.path
        calls.append((request.method, path, request.post_data, url.query))
        code = 200
        if path == "/api/station/stations":
            code = 503 if station_error else 200
            body = {"detail": "Unavailable"} if station_error else {"stations": [
                {"station_id": 1, "name": "Downtown Charging Hub", "location": "San Jose"},
                {"station_id": 2, "name": "University <EV> Station", "location": "Santa Clara"},
            ]}
        elif path.startswith("/api/station/stations/"):
            second = "/2/" in path
            code = 503 if second and partial_error else 200
            items = [{"charger_id": 3, "status": "charging"}, {"charger_id": 4, "status": "offline"}] if second else [{"charger_id": 1, "status": "available"}, {"charger_id": 2, "status": "reserved"}]
            body = {"detail": "Unavailable"} if code == 503 else {"station_id": 2 if second else 1, "chargers": items}
        elif path == "/api/reservation/reservations":
            code = booking_error or 201
            payload = request.post_data_json
            body = {"detail": "Charger is already reserved for that time period"} if booking_error else {"reservation_id": 42, "status": "confirmed", **payload}
        elif path.endswith("/join"):
            payload = request.post_data_json
            code = 201
            entry = {"queue_id": 2, "user_id": payload["user_id"], "station_id": 1, "position": 2, "status": "waiting"}
            waiting.append(entry)
            body = {"queue_entry": entry}
        elif path.endswith("/leave"):
            user_id = int(parse_qs(url.query)["user_id"][0])
            waiting[:] = [entry for entry in waiting if entry["user_id"] != user_id]
            body = {"queue_entry": {"queue_id": 2, "user_id": user_id, "status": "cancelled"}}
        elif path.startswith("/api/queue/queues/"):
            code = 503 if queue_error else 200
            body = {"detail": "Unavailable"} if queue_error else {"station_id": 1, "queue": waiting}
        else:
            code, body = 404, {"detail": "Not Found"}
        request_route.fulfill(status=code, content_type="application/json", body=json.dumps(body))

    page.route("**/api/**", route)
    return calls


@pytest.mark.parametrize("width,height", [(1440, 1000), (390, 844), (320, 740)])
def test_dashboard_statuses_and_responsive_layout(page, width, height):
    fixture_api(page)
    page.set_viewport_size({"width": width, "height": height})
    page.goto(BASE)
    expect(page.locator("#total-stations")).to_have_text("2")
    expect(page.locator("#total-chargers")).to_have_text("4")
    expect(page.locator("#available-chargers")).to_have_text("1")
    expect(page.locator("#charger-list")).to_contain_text("Available")
    expect(page.locator("#charger-list")).to_contain_text("Reserved")
    page.get_by_role("button", name="University <EV> Station", exact=False).click()
    expect(page.locator("#charger-list")).to_contain_text("Charging")
    expect(page.locator("#charger-list")).to_contain_text("Offline")
    expect(page.locator('[data-charger-id="4"]')).to_be_disabled()
    assert page.locator(".station-name script").count() == 0
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


def test_station_outage_is_not_displayed_as_zero_stations(page):
    fixture_api(page, station_error=True)
    page.goto(BASE)
    expect(page.locator("#dashboard-message")).to_contain_text("unavailable")
    expect(page.locator("#total-stations")).to_have_text("—")
    expect(page.locator("#reserve-button")).to_be_disabled()


def test_partial_charger_failure_keeps_totals_unknown(page):
    fixture_api(page, partial_error=True)
    page.goto(BASE)
    expect(page.locator("#dashboard-message")).to_contain_text("Totals are unknown")
    expect(page.locator("#total-stations")).to_have_text("2")
    expect(page.locator("#total-chargers")).to_have_text("—")


def test_empty_backend_is_a_real_empty_state(page):
    fixture_api(page)
    page.route("**/api/station/stations", lambda route: route.fulfill(json={"stations": []}))
    page.goto(BASE)
    expect(page.locator("#total-stations")).to_have_text("0")
    expect(page.locator("#total-chargers")).to_have_text("0")
    expect(page.locator("#station-list")).to_contain_text("No charging stations")


@pytest.mark.parametrize("code", [409, 503])
def test_reservation_failure_is_not_a_success(page, code):
    calls = fixture_api(page, booking_error=code)
    page.goto(BASE)
    expect(page.locator("#reserve-button")).to_be_enabled()
    page.locator("#reservation-user").fill("8")
    page.locator("#reserve-button").click()
    expect(page.locator("#reservation-message")).to_have_class("message error")
    expect(page.locator("#reservation-message")).not_to_contain_text("Reservation #")
    if code == 503:
        expect(page.locator("#reservation-message")).to_contain_text("Check its outcome")
    assert len([call for call in calls if call[0] == "POST"]) == 1


def test_reservation_payload_uses_timezone_and_server_confirmation(page):
    calls = fixture_api(page)
    page.goto(BASE)
    expect(page.locator("#reserve-button")).to_be_enabled()
    page.locator("#reservation-user").fill("8")
    page.locator("#reserve-button").click()
    expect(page.locator("#reservation-message")).to_contain_text("Reservation #42 confirmed")
    payload = json.loads(next(call[2] for call in calls if call[0] == "POST"))
    assert payload["user_id"] == 8 and payload["charger_id"] == 1
    assert set(payload) == {"user_id", "charger_id", "start_time", "end_time"}
    assert datetime.fromisoformat(payload["start_time"]).utcoffset() == timedelta(0)
    assert datetime.fromisoformat(payload["end_time"]) > datetime.fromisoformat(payload["start_time"])
    expect(page.locator("#available-chargers")).to_have_text("1")


def test_queue_join_position_and_leave_use_actual_contract(page):
    calls = fixture_api(page)
    page.goto(BASE)
    expect(page.locator("#queue-summary")).to_contain_text("1 driver")
    page.locator("#queue-user").fill("8")
    page.locator("#join-button").click()
    expect(page.locator("#queue-message")).to_contain_text("joined")
    expect(page.locator("#check-queue-button")).to_be_enabled()
    page.locator("#check-queue-button").click()
    expect(page.locator("#queue-message")).to_contain_text("you are #2")
    expect(page.locator("#leave-button")).to_be_enabled()
    page.locator("#leave-button").click()
    expect(page.locator("#queue-message")).to_contain_text("left")
    expect(page.locator("#queue-summary")).to_contain_text("1 driver")
    join = next(call for call in calls if call[1].endswith("/join"))
    leave = next(call for call in calls if call[1].endswith("/leave"))
    assert join[0] == "POST" and json.loads(join[2]) == {"user_id": 8}
    assert leave[0] == "DELETE" and parse_qs(leave[3]) == {"user_id": ["8"]}
    assert all(not call[1].endswith("/assign") for call in calls)


def test_queue_outage_does_not_claim_user_is_not_waiting(page):
    fixture_api(page, queue_error=True)
    page.goto(BASE)
    expect(page.locator("#queue-summary")).to_contain_text("position is unknown")
    expect(page.locator("#queue-message")).to_have_class("message error")


@pytest.mark.skipif(os.getenv("CHARGEFLOW_LIVE_UI") != "1", reason="Opt in to real seed-data mutations with CHARGEFLOW_LIVE_UI=1")
def test_live_dashboard_booking_and_queue(page):
    """Real browser → Nginx → APIs → PostgreSQL; no mocked responses."""
    with httpx.Client(base_url=BASE, timeout=20, trust_env=False) as client:
        stations_response = client.get("/api/station/stations")
        assert stations_response.status_code == 200
        stations = stations_response.json()["stations"]
        chargers = [charger for station in stations for charger in client.get(f"/api/station/stations/{station['station_id']}/chargers").json()["chargers"]]
        assert client.get("/api/queue/queues/1").json()["queue"] == [], "Use an empty station 1 demo queue"
        page.goto(BASE)
        expect(page.locator("#total-stations")).to_have_text(str(len(stations)))
        expect(page.locator("#total-chargers")).to_have_text(str(len(chargers)))
        expect(page.locator("#available-chargers")).to_have_text(str(sum(charger["status"] == "available" for charger in chargers)))
        artifacts = Path(tempfile.gettempdir()) / "chargeflow-frontend-qa"
        artifacts.mkdir(exist_ok=True)
        page.screenshot(path=str(artifacts / "desktop.png"), full_page=True)
        page.set_viewport_size({"width": 390, "height": 844})
        page.screenshot(path=str(artifacts / "mobile.png"), full_page=True)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        page.set_viewport_size({"width": 1440, "height": 1000})
        page.locator('[data-station-id="1"]').click()
        page.locator("#reservation-user").fill("20")
        # A unique future interval prevents collisions with earlier demo runs.
        start = datetime.now(timezone.utc) + timedelta(days=2, hours=uuid.uuid4().int % 8000)
        values = page.evaluate("""(iso) => {
            const local = (d) => new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
            const start = new Date(iso);
            return [local(start), local(new Date(+start + 3600000))];
        }""", start.isoformat())
        page.locator("#start-time").fill(values[0])
        page.locator("#end-time").fill(values[1])
        reservation_id = None
        joined = False
        try:
            with page.expect_response(lambda response: response.url.endswith("/api/reservation/reservations") and response.request.method == "POST") as result:
                page.locator("#reserve-button").click()
            assert result.value.status == 201, result.value.text()
            reservation_id = result.value.json()["reservation_id"]
            expect(page.locator("#reservation-message")).to_contain_text(f"Reservation #{reservation_id} confirmed")
            assert client.get(f"/api/reservation/reservations/{reservation_id}").json()["status"] == "confirmed"
            page.locator("#queue-user").fill("20")
            expect(page.locator("#join-button")).to_be_enabled()
            with page.expect_response(lambda response: response.url.endswith("/queues/1/join")) as join:
                page.locator("#join-button").click()
            assert join.value.status == 201, join.value.text()
            joined = True
            expect(page.locator("#queue-message")).to_contain_text("joined")
            expect(page.locator("#check-queue-button")).to_be_enabled()
            page.locator("#check-queue-button").click()
            expect(page.locator("#queue-message")).to_contain_text("you are #1")
            expect(page.locator("#leave-button")).to_be_enabled()
            with page.expect_response(lambda response: "/queues/1/leave?user_id=20" in response.url) as leave:
                page.locator("#leave-button").click()
            assert leave.value.status == 200, leave.value.text()
            joined = False
            expect(page.locator("#queue-message")).to_contain_text("left")
        finally:
            if reservation_id is not None:
                assert client.delete(f"/api/reservation/reservations/{reservation_id}").status_code == 200
            if joined:
                assert client.delete("/api/queue/queues/1/leave", params={"user_id": 20}).status_code in (200, 404)


@pytest.mark.skipif(not os.getenv("KUBERNETES_FRONTEND_URL"), reason="Set KUBERNETES_FRONTEND_URL to a live forwarded deployment")
def test_live_kubernetes_page_and_backend_availability(page):
    """Read-only cluster checks; no reservation or queue mutations."""
    url = os.environ["KUBERNETES_FRONTEND_URL"]
    with httpx.Client(base_url=url, timeout=20, trust_env=False) as client:
        assert client.get("/healthz").status_code == 200
        response = client.get("/api/station/stations")
        assert response.status_code == 200
        stations = response.json()["stations"]
        page.goto(url)
        expect(page.locator("#total-stations")).to_have_text(str(len(stations)))
        expect(page.locator("#station-list")).to_contain_text(stations[0]["name"])
        queue_response = client.get(f"/api/queue/queues/{stations[0]['station_id']}")
        if queue_response.status_code == 503:
            assert queue_response.json()["detail"]
            expect(page.locator("#queue-summary")).to_contain_text("position is unknown")
            expect(page.locator("#queue-message")).to_have_class("message error")
        else:
            assert queue_response.status_code == 200
        reservation_health = client.get("/api/reservation/health")
        assert reservation_health.status_code in (200, 503)
        if reservation_health.status_code == 503:
            assert reservation_health.json()["detail"]
