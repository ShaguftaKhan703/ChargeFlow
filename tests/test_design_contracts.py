
"""Regression checks for the review contracts; no running database required."""

import importlib.util
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, Mock, call

import httpx
import psycopg2
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def services():
    modules = {}
    project_dir = Path(__file__).resolve().parents[1]

    for name in ("station", "reservation", "queue"):
        service_dir = project_dir / f"{name}-service"
        path = service_dir / "main.py"

        # Allow each service to import modules from its own directory.
        service_path = str(service_dir)
        if service_path not in sys.path:
            sys.path.insert(0, service_path)

        spec = importlib.util.spec_from_file_location(
            f"review_{name}", path
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        modules[name] = module

    return modules


def database_connection():
    conn, cursor = MagicMock(), MagicMock()
    conn.__enter__.return_value = conn
    conn.cursor.return_value.__enter__.return_value = cursor
    return conn, cursor


@pytest.fixture(params=["station", "reservation", "queue"])
def service(request, services):
    return services[request.param]


@pytest.fixture(params=["queue", "reservation"])
def station_caller(request, services):
    module = services[request.param]
    call = (
        (lambda: module.call_station_service("/stations/1/chargers"))
        if request.param == "queue"
        else (lambda: module.get_station_chargers(1))
    )
    return module, call


def test_liveness_survives_database_outage(service, monkeypatch):
    monkeypatch.setattr(
        service.psycopg2,
        "connect",
        Mock(side_effect=psycopg2.OperationalError())
    )
    with TestClient(service.app) as client:
        assert client.get("/health").status_code == 200


def test_readiness_reports_database_outage(service, monkeypatch):
    if hasattr(service, "get_db_connection"):
        monkeypatch.setattr(
            service,
            "get_db_connection",
            Mock(side_effect=psycopg2.OperationalError())
        )
    else:
        monkeypatch.setattr(
            service,
            "get_db_pool" if hasattr(service, "get_db_pool") else "get_pool",
            Mock(side_effect=psycopg2.OperationalError())
        )

    with TestClient(service.app) as client:
        assert client.get("/ready").status_code == 503


def test_readiness_checks_database_and_releases_connection(service, monkeypatch):
    conn, cursor = database_connection()

    if hasattr(service, "get_db_connection"):
        monkeypatch.setattr(service, "get_db_connection", lambda: conn)
        release = conn.close
    else:
        pool = Mock()
        pool.getconn.return_value = conn
        getter = "get_db_pool" if hasattr(service, "get_db_pool") else "get_pool"
        monkeypatch.setattr(service, getter, lambda: pool)
        release = pool.putconn

    with TestClient(service.app) as client:
        assert client.get("/ready").status_code == 200

    cursor.execute.assert_called_once_with("SELECT 1")
    assert release.call_count == 1


@pytest.mark.parametrize("code", [400, 401, 403, 404, 409, 422, 429])
def test_station_client_does_not_retry_client_errors(
    station_caller, monkeypatch, code
):
    module, call = station_caller
    get = Mock(return_value=httpx.Response(code, json={"detail": "rejected"}))
    wait = Mock()

    monkeypatch.setattr(module.httpx, "get", get)
    monkeypatch.setattr(module.time, "sleep", wait)

    with pytest.raises(HTTPException) as error:
        call()

    assert error.value.status_code == code
    assert get.call_count == 1
    wait.assert_not_called()


@pytest.mark.parametrize("code", [502, 503, 504])
def test_station_client_retries_temporary_errors_then_succeeds(
    station_caller, monkeypatch, code
):
    module, call = station_caller
    payload = {
        "station_id": 1,
        "chargers": [{"charger_id": 1, "status": "available"}]
    }

    get = Mock(
        side_effect=[
            httpx.Response(code),
            httpx.Response(code),
            httpx.Response(200, json=payload)
        ]
    )
    wait = Mock()

    monkeypatch.setattr(module.httpx, "get", get)
    monkeypatch.setattr(module.time, "sleep", wait)

    result = call()

    assert result == (
        payload if module is sys.modules["review_queue"]
        else payload["chargers"]
    )
    assert get.call_count == 3
    assert [item.args[0] for item in wait.call_args_list] == [0.2, 0.4]
    assert all(
        item.kwargs["timeout"] == 1.0
        for item in get.call_args_list
    )


@pytest.mark.parametrize("failure", ["timeout", "connect", "503"])
def test_station_client_stops_after_three_failures(
    station_caller, monkeypatch, failure
):
    module, call = station_caller

    if failure == "503":
        get = Mock(return_value=httpx.Response(503))
    else:
        exception = (
            httpx.ReadTimeout
            if failure == "timeout"
            else httpx.ConnectError
        )
        get = Mock(side_effect=exception("upstream unavailable"))

    wait = Mock()

    monkeypatch.setattr(module.httpx, "get", get)
    monkeypatch.setattr(module.time, "sleep", wait)

    with pytest.raises(HTTPException) as error:
        call()

    assert error.value.status_code == 503
    assert get.call_count == 3
    assert wait.call_count == 2


@pytest.mark.parametrize(
    "response",
    [httpx.Response(500), httpx.Response(200, text="not JSON")]
)
def test_station_client_rejects_unexpected_response_without_retry(
    station_caller, monkeypatch, response
):
    module, call = station_caller
    get = Mock(return_value=response)

    monkeypatch.setattr(module.httpx, "get", get)

    with pytest.raises(HTTPException) as error:
        call()

    assert error.value.status_code == 502
    assert get.call_count == 1


@pytest.mark.parametrize(
    "payload",
    [{}, {"chargers": None}, {"chargers": [1]}, {"chargers": [{}]}]
)
def test_reservation_rejects_invalid_charger_contract(
    services, monkeypatch, payload
):
    reservation = services["reservation"]

    monkeypatch.setattr(
        reservation.httpx,
        "get",
        lambda *a, **k: httpx.Response(200, json=payload)
    )

    with pytest.raises(HTTPException) as error:
        reservation.get_station_chargers(1)

    assert error.value.status_code == 502


@pytest.mark.parametrize("code", [400, 404, 409, 422])
def test_queue_preserves_reservation_business_errors(
    services, monkeypatch, code
):
    queue = services["queue"]

    response = httpx.Response(
        code,
        json={"detail": "rejected"},
        request=httpx.Request(
            "POST",
            "http://reservation/reservations"
        )
    )
    post = Mock(return_value=response)

    monkeypatch.setattr(queue.httpx, "post", post)

    with pytest.raises(HTTPException) as error:
        queue.call_reservation_service({"user_id": 1})

    assert error.value.status_code == code
    assert error.value.detail == "rejected"
    assert post.call_count == 1


@pytest.mark.parametrize("status,payload,expected,calls",[
    (200,{"eligible":False},409,1),
    (200,{},502,1),
    (200,{"eligible":"true"},502,1),
    (503,{},503,3),
])
def test_queue_eligibility_fails_closed(services,monkeypatch,status,payload,expected,calls):
    queue=services["queue"]
    get=Mock(return_value=httpx.Response(status,json=payload))
    monkeypatch.setattr(queue.httpx,"get",get)
    monkeypatch.setattr(queue.time,"sleep",Mock())
    start=datetime.now(timezone.utc)+timedelta(days=1)
    with pytest.raises(HTTPException) as error:
        queue.ensure_queue_eligible(1,queue.JoinQueueRequest(user_id=1,
            start_time=start,end_time=start+timedelta(hours=1)))
    assert error.value.status_code==expected
    assert get.call_count==calls


@pytest.mark.parametrize(
    "failure",
    ["timeout", "503", "invalid_json"]
)
def test_queue_retries_reservation_creation_safely(
    services, monkeypatch, failure
):
    queue = services["queue"]
    request = httpx.Request(
        "POST",
        "http://reservation/reservations"
    )
    payload = {
        "user_id": 1,
        "assignment_id": "stable-assignment-id",
    }

    if failure == "timeout":
        post = Mock(
            side_effect=httpx.ReadTimeout("outcome unknown")
        )
        expected_calls = 3
    elif failure == "503":
        post = Mock(
            return_value=httpx.Response(503, request=request)
        )
        expected_calls = 3
    else:
        post = Mock(
            return_value=httpx.Response(
                201,
                text="broken",
                request=request
            )
        )
        expected_calls = 1

    wait = Mock()
    monkeypatch.setattr(queue.httpx, "post", post)
    monkeypatch.setattr(queue.time, "sleep", wait)

    with pytest.raises(HTTPException) as error:
        queue.call_reservation_service(payload)

    assert error.value.status_code == (
        502 if failure == "invalid_json" else 503
    )
    assert post.call_count == expected_calls
    assert post.call_args.kwargs["timeout"] == 5.0

    # Every retry must reuse the exact same idempotent payload.
    assert all(
        call.kwargs["json"] == payload
        for call in post.call_args_list
    )

    if failure == "invalid_json":
        wait.assert_not_called()
    else:
        assert wait.call_count == 2


def test_station_cannot_create_booking_status(services, monkeypatch):
    station = services["station"]
    connect = Mock()

    monkeypatch.setattr(station, "get_db_connection", connect)

    with TestClient(station.app) as client:
        assert client.patch(
            "/chargers/1/status",
            json={"status": "reserved"}
        ).status_code == 400

    connect.assert_not_called()


@pytest.mark.parametrize(
    "status",
    ["available", "charging", "offline"]
)
def test_station_updates_operational_status_and_closes_connection(
    services, monkeypatch, status
):
    station = services["station"]
    conn, cursor = database_connection()
    cursor.fetchone.return_value = (1, 1, status)

    monkeypatch.setattr(
        station,
        "get_db_connection",
        lambda: conn
    )

    with TestClient(station.app) as client:
        response = client.patch(
            "/chargers/1/status",
            json={"status": status}
        )

    assert response.status_code == 200
    assert response.json()["status"] == status
    conn.close.assert_called_once()


@pytest.mark.parametrize("exists", [False, True])
def test_station_distinguishes_missing_station_from_empty_station(
    services, monkeypatch, exists
):
    station = services["station"]
    conn, cursor = database_connection()

    cursor.fetchone.return_value = (1,) if exists else None
    cursor.fetchall.return_value = []

    monkeypatch.setattr(
        station,
        "get_db_connection",
        lambda: conn
    )

    with TestClient(station.app) as client:
        response = client.get("/stations/1/chargers")

    assert response.status_code == (200 if exists else 404)

    if exists:
        assert response.json()["chargers"] == []

    conn.close.assert_called_once()


def test_station_closes_connection_after_database_error(
    services, monkeypatch
):
    station = services["station"]
    conn, cursor = database_connection()

    cursor.execute.side_effect = psycopg2.OperationalError(
        "database disconnected"
    )

    monkeypatch.setattr(
        station,
        "get_db_connection",
        lambda: conn
    )

    with TestClient(station.app) as client:
        assert client.get("/stations").status_code == 503

    conn.close.assert_called_once()


def test_idempotent_create_can_replay_after_original_start(services, monkeypatch):
    import uuid
    reservation = services["reservation"]
    start = datetime.now(timezone.utc) - timedelta(minutes=5)
    end = start + timedelta(hours=1)
    key = uuid.uuid4()
    existing = (21, 1, 1, start, end, "cancelled", 1)
    monkeypatch.setattr(reservation, "get_reservation_by_assignment_id", lambda _: existing)
    insert = Mock(side_effect=AssertionError("A replay must never create another booking"))
    monkeypatch.setattr(reservation, "insert_reservation", insert)
    with TestClient(reservation.app) as client:
        response = client.post("/reservations", headers={"Idempotency-Key":str(key)}, json={
            "user_id":1,"charger_id":1,"start_time":start.isoformat(),"end_time":end.isoformat()})
    assert response.status_code == 201
    assert response.json()["reservation_id"] == 21
    assert response.json()["status"] == "cancelled"
    insert.assert_not_called()


def test_queue_delegates_charger_selection_to_reservation(
    services, monkeypatch
):
    queue = services["queue"]

    read_conn, read_cursor = database_connection()
    write_conn, write_cursor = database_connection()

    start = datetime.now(timezone.utc) + timedelta(days=1)
    end = start + timedelta(hours=1)

    entry = {
        "queue_id": 1,
        "user_id": 2,
        "station_id": 1,
        "assignment_id": "test-assignment-123",
        "assignment_start_time": start,
        "assignment_end_time": end,
    }

    read_cursor.fetchone.side_effect = [
        {"station_id": 1},
        entry
    ]
    write_cursor.fetchone.return_value = {
        **entry,
        "status": "assigned"
    }

    connection_pool = Mock()
    connection_pool.getconn.side_effect = [read_conn, write_conn]
    monkeypatch.setattr(queue, "get_db_pool", lambda: connection_pool)

    create = Mock(
        return_value={
            "reservation_id": 1,
            "charger_id": 3
        }
    )

    monkeypatch.setattr(
        queue,
        "call_reservation_service",
        create
    )

    queue.assign_next_driver(
        1,
        queue.AssignQueueRequest(
            start_time=start,
            end_time=end
        )
    )

    payload = create.call_args.args[0]

    assert payload["station_id"] == 1
    assert payload["user_id"] == 2
    assert payload["assignment_id"] == "test-assignment-123"
    assert "charger_id" not in payload

    assert connection_pool.putconn.call_args_list == [call(read_conn), call(write_conn)]
    read_conn.close.assert_not_called()
    write_conn.close.assert_not_called()


def test_reservation_pool_initializes_once_under_concurrent_requests(
    services, monkeypatch
):
    reservation = services["reservation"]
    barrier = threading.Barrier(8)
    expected_pool = object()

    def initialize(*args, **kwargs):
        threading.Event().wait(0.03)
        return expected_pool

    constructor = Mock(side_effect=initialize)

    monkeypatch.setenv("DB_PASSWORD", "unit-test-password")
    monkeypatch.setattr(reservation, "_pool", None)
    monkeypatch.setattr(
        reservation.pool,
        "ThreadedConnectionPool",
        constructor
    )

    def get_pool(_):
        barrier.wait(timeout=5)
        return reservation.get_pool()

    with ThreadPoolExecutor(max_workers=8) as workers:
        assert all(
            result is expected_pool
            for result in workers.map(get_pool, range(8))
        )

    constructor.assert_called_once()
