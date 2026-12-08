"""Real session, ownership and CSRF checks; no trusted client injection."""
from datetime import datetime, timedelta, timezone
import hashlib
import os
import uuid

import httpx
import psycopg2
import pytest

RES = os.getenv("RESERVATION_URL", "http://localhost:8002")
QUEUE = os.getenv("QUEUE_URL", "http://localhost:8003")
STATION = os.getenv("STATION_URL", "http://localhost:8001")
HEADERS = {"X-ChargeFlow-Request":"1"}
PASSWORD = "Test account phrase!2026"


@pytest.fixture(scope="module")
def accounts():
    result = []
    for name in ("Alice", "Bob"):
        details = {"name":name,"email":uuid.uuid4().hex+"@example.com","password":PASSWORD}
        with httpx.Client(timeout=20, headers=HEADERS) as client:
            response = client.post(RES+"/auth/signup", json=details)
            assert response.status_code == 201, response.text
            result.append({**details, **response.json()})
    return result


@pytest.fixture
def clients(accounts):
    with httpx.Client(timeout=20, headers=HEADERS) as a, httpx.Client(timeout=20, headers=HEADERS) as b:
        for client, account in zip((a,b), accounts):
            response = client.post(RES+"/auth/login", json={"email":account["email"],"password":PASSWORD})
            assert response.status_code==200, response.text
            token = client.cookies.get("chargeflow_session")
            client.cookies.clear()
            client.cookies.set("chargeflow_session", token)
        yield a,b


def connection():
    return psycopg2.connect(host=os.getenv("DB_TEST_HOST","localhost"),
        port=os.getenv("DB_TEST_PORT","5433"),dbname="chargeflow",user="chargeflow",
        password=os.environ["DB_PASSWORD"])


def test_signup_normalizes_email_and_stores_only_salted_hash(accounts, clients):
    a,_ = clients
    me = a.get(RES+"/auth/me")
    assert me.status_code==200 and me.json()["user_id"]==accounts[0]["user_id"]
    assert "password" not in me.text
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT password_hash FROM users WHERE user_id=%s", (accounts[0]["user_id"],))
        encoded = cur.fetchone()[0]
        assert PASSWORD not in encoded and encoded.startswith("pbkdf2_sha256$600000$")
        token = a.cookies.get("chargeflow_session")
        cur.execute("SELECT session_hash FROM user_sessions WHERE session_hash=%s",
                    (hashlib.sha256(token.encode()).hexdigest(),))
        assert cur.fetchone()[0] != token
    duplicate = a.post(RES+"/auth/signup",json={"name":"Duplicate","email":accounts[0]["email"].upper(),"password":PASSWORD})
    assert duplicate.status_code==409
    login = a.post(RES+"/auth/login",json={"email":accounts[0]["email"].upper(),"password":PASSWORD})
    assert login.status_code==200
    cookie=login.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "max-age=28800" in cookie


def test_users_cannot_access_or_cancel_someone_elses_booking(accounts, clients):
    a,b=clients
    start=datetime.now(timezone.utc)+timedelta(days=20,hours=uuid.uuid4().int%5000)
    body={"user_id":accounts[0]["user_id"],"charger_id":1,"start_time":start.isoformat(),"end_time":(start+timedelta(hours=1)).isoformat()}
    response=a.post(RES+"/reservations",json=body)
    assert response.status_code==201,response.text
    rid=response.json()["reservation_id"]
    try:
        assert b.post(RES+"/reservations",json=body).status_code==403
        eligibility={"user_id":accounts[0]["user_id"],"station_id":1,
            "start_time":body["start_time"],"end_time":body["end_time"]}
        assert a.get(RES+"/queue-eligibility",params=eligibility).json()["eligible"] is False
        assert b.get(RES+"/queue-eligibility",params=eligibility).status_code==403
        assert b.get(RES+f"/reservations/{rid}").status_code==404
        assert b.get(RES+f"/reservations/+{rid}").status_code==404
        assert b.get(RES+f"/reservations/%20{rid}%20").status_code==404
        assert b.delete(RES+f"/reservations/{rid}").status_code==404
        assert b.patch(RES+f"/reservations/{rid}/status",json={"status":"completed"}).status_code==404
        assert b.get(RES+"/reservations",params={"user_id":accounts[0]["user_id"]}).status_code==403
        mine=b.get(RES+"/reservations").json()["reservations"]
        assert all(r["user_id"]==accounts[1]["user_id"] for r in mine)
        assert a.get(RES+f"/reservations/{rid}").json()["status"]=="confirmed"
        assert b.get(RES+"/users/"+str(accounts[0]["user_id"])).status_code==403
    finally:
        a.delete(RES+f"/reservations/{rid}")


def test_queue_identity_is_enforced_at_service_boundary(accounts, clients):
    a,b=clients
    uid=accounts[0]["user_id"]
    assert a.post(QUEUE+"/queues/3/join",json={"user_id":uid}).status_code==422
    start=datetime.now(timezone.utc)+timedelta(days=12,hours=uuid.uuid4().int%5000)
    window={"start_time":start.isoformat(),"end_time":(start+timedelta(hours=1)).isoformat()}
    assert a.post(QUEUE+"/queues/3/join",json={"user_id":uid,**window}).status_code==201
    try:
        assert b.post(QUEUE+"/queues/2/join",json={"user_id":uid}).status_code==403
        assert b.delete(QUEUE+f"/queues/3/leave?user_id={uid}").status_code==403
        assert b.get(QUEUE+f"/queues/3/history?user_id={uid}").status_code==403
        assert a.post(QUEUE+"/queues/3/assign",json={}).status_code==403
        entries=a.get(QUEUE+f"/queues/3/history?user_id={uid}").json()["entries"]
        assert any(r["user_id"]==uid for r in entries)
        assert a.delete(QUEUE+f"/queues/3/leave?user_id={uid}").status_code in (200,404)
    finally:
        a.delete(QUEUE+f"/queues/3/leave?user_id={uid}")
        for entry in a.get(QUEUE+f"/queues/3/history?user_id={uid}").json()["entries"]:
            if entry.get("reservation_id"):
                a.delete(RES+f"/reservations/{entry['reservation_id']}")


def test_csrf_missing_or_cross_site_headers_are_rejected(accounts, clients):
    a,_=clients
    with httpx.Client(timeout=20) as client:
        assert client.post(RES+"/auth/login",json={"email":accounts[0]["email"],"password":PASSWORD}).status_code==403
    token=a.cookies.get("chargeflow_session")
    with httpx.Client(timeout=20,cookies={"chargeflow_session":token}) as client:
        assert client.post(RES+"/auth/logout").status_code==403
        assert client.post(QUEUE+"/queues/1/join",json={"user_id":accounts[0]["user_id"]}).status_code==403
        assert client.post(RES+"/auth/logout",headers={**HEADERS,"Sec-Fetch-Site":"cross-site"}).status_code==403


def test_logout_revokes_cookie_and_anonymous_calls_fail(clients):
    a,_=clients
    token=a.cookies.get("chargeflow_session")
    assert a.post(RES+"/auth/logout").status_code==200
    with httpx.Client(timeout=20,cookies={"chargeflow_session":token}) as client:
        assert client.get(RES+"/auth/me").status_code==401
        assert client.get(RES+"/reservations").status_code==401
        assert client.get(QUEUE+"/queues/1").status_code==401
    assert a.get(RES+"/auth/me").status_code==401


def test_expired_sessions_are_rejected(clients):
    a,_=clients
    token=a.cookies.get("chargeflow_session")
    with connection() as conn, conn.cursor() as cur:
        cur.execute("UPDATE user_sessions SET expires_at=now()-interval '1 second' WHERE session_hash=%s",
                    (hashlib.sha256(token.encode()).hexdigest(),))
    assert a.get(RES+"/auth/me").status_code==401
    assert a.get(QUEUE+"/queues/1").status_code==401


def test_equipment_changes_are_reserved_for_service_tools(clients):
    a,_=clients
    assert a.patch(STATION+"/chargers/1/status",json={"status":"offline"}).status_code==403
    with httpx.Client(timeout=20) as client:
        assert client.get(STATION+"/stations").status_code==200
        assert client.patch(STATION+"/chargers/1/status",json={"status":"offline"}).status_code==403


def test_invalid_signup_and_login_throttle():
    with httpx.Client(timeout=20, headers=HEADERS) as client:
        email=uuid.uuid4().hex+"@example.com"
        assert client.post(RES+"/auth/signup",json={"name":"A","email":email,"password":"short"}).status_code==422
        for _ in range(10):
            assert client.post(RES+"/auth/login",json={"email":email,"password":PASSWORD}).status_code==401
        assert client.post(RES+"/auth/login",json={"email":email,"password":PASSWORD}).status_code==429
