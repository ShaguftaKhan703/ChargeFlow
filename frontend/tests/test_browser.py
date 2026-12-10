"""Browser behavior checks plus an opt-in disposable real-backend handoff."""
import functools
import http.server
import json
import os
from pathlib import Path
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse, parse_qs

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

BASE=os.getenv("FRONTEND_URL")
PASSWORD="Test account phrase!2026"


@pytest.fixture(scope="session",autouse=True)
def server():
    global BASE
    if BASE:
        yield
        return
    handler=functools.partial(http.server.SimpleHTTPRequestHandler,directory=str(Path(__file__).parents[1]))
    app=http.server.ThreadingHTTPServer(("127.0.0.1",0),handler)
    threading.Thread(target=app.serve_forever,daemon=True).start()
    BASE="http://127.0.0.1:"+str(app.server_port)
    yield
    app.shutdown()


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        browser=p.chromium.launch(channel=os.getenv("BROWSER_CHANNEL","chrome"),headless=True)
        yield browser
        browser.close()


@pytest.fixture
def page(browser):
    context=browser.new_context(viewport={"width":1440,"height":1000},timezone_id="America/Los_Angeles")
    page=context.new_page()
    errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    yield page
    context.close()
    assert not errors,errors


def fixture_api(page,**settings):
    now=datetime.now(timezone.utc)
    bookings=[{"reservation_id":2,"user_id":99,"charger_id":2,
        "start_time":(now-timedelta(minutes=5)).isoformat(),
        "end_time":(now+timedelta(hours=8)).isoformat(),"status":"confirmed"}]
    queues=[]
    calls=[]
    config={"station_error":False,"availability_error":False,"queue_error":False,"booking_error":0,"auth_user":1,**settings}
    profiles={n:{"user_id":n,"name":"Driver "+str(n),"email":f"driver{n}@example.com"} for n in range(1,21)}
    chargers=[{"charger_id":1,"station_id":1,"operational_status":"available"},
        {"charger_id":2,"station_id":1,"operational_status":"available"},
        {"charger_id":3,"station_id":2,"operational_status":"charging"},
        {"charger_id":4,"station_id":2,"operational_status":"offline"}]

    def overlap(b,a,z):
        return b["status"]=="confirmed" and datetime.fromisoformat(b["start_time"].replace("Z","+00:00"))<z and datetime.fromisoformat(b["end_time"].replace("Z","+00:00"))>a

    def dispatch():
        for e in queues:
            if e["status"]!="waiting" or not e.get("requested_start_time"):continue
            a=datetime.fromisoformat(e["requested_start_time"].replace("Z","+00:00"))
            z=datetime.fromisoformat(e["requested_end_time"].replace("Z","+00:00"))
            for c in chargers:
                if c["station_id"]!=e["station_id"] or c["operational_status"]=="offline":continue
                if not any(b["charger_id"]==c["charger_id"] and overlap(b,a,z) for b in bookings):
                    rid=max(b["reservation_id"] for b in bookings)+1
                    bookings.append({"reservation_id":rid,"user_id":e["user_id"],"charger_id":c["charger_id"],"start_time":e["requested_start_time"],"end_time":e["requested_end_time"],"status":"confirmed"})
                    e.update(status="assigned",reservation_id=rid,assigned_at=now.isoformat())
                    break

    def route(r):
        req=r.request; u=urlparse(req.url); path=u.path; q=parse_qs(u.query)
        payload=req.post_data_json if req.post_data else None
        calls.append({"method":req.method,"path":path,"query":q,"body":payload,"headers":req.headers})
        status=200
        if path=="/api/reservation/auth/me":
            status=200 if config["auth_user"] else 401
            data=profiles[config["auth_user"]] if status==200 else {"detail":"Please log in to continue"}
        elif path=="/api/reservation/auth/logout":
            config["auth_user"]=None;data={"message":"Logged out"}
        elif path=="/api/reservation/auth/login":
            profile=next((p for p in profiles.values() if p["email"]==payload["email"].lower()),None)
            if profile and payload["password"]==PASSWORD:
                config["auth_user"]=profile["user_id"];data=profile
            else:status=401;data={"detail":"Email or password is incorrect"}
        elif path=="/api/reservation/auth/signup":
            if any(p["email"]==payload["email"].lower() for p in profiles.values()):
                status=409;data={"detail":"This email is already registered. Please log in"}
            else:
                uid=max(profiles)+1
                data={"user_id":uid,"name":payload["name"],"email":payload["email"].lower()}
                profiles[uid]=data;config["auth_user"]=uid;status=201
        elif path=="/api/reservation/queue-eligibility":
            if config.get("eligibility_error"):
                status=503;data={"detail":"Eligibility unavailable"}
            else:
                uid=int(q["user_id"][0]);sid=int(q["station_id"][0])
                a=datetime.fromisoformat(q["start_time"][0].replace("Z","+00:00"))
                z=datetime.fromisoformat(q["end_time"][0].replace("Z","+00:00"))
                conflict=next((b for b in bookings if b["user_id"]==uid
                    and next(c for c in chargers if c["charger_id"]==b["charger_id"])["station_id"]==sid
                    and overlap(b,a,z)),None)
                data={"eligible":conflict is None,"conflicting_reservation_id":conflict["reservation_id"] if conflict else None,
                    "reason":"You already have a confirmed reservation at this station for this time" if conflict else ""}
        elif path.startswith("/api/reservation/users/"):
            uid=int(path.rsplit("/",1)[1])
            status=200 if 1<=uid<=20 else 404
            data={"user_id":uid,"name":"Driver "+str(uid)} if status==200 else {"detail":"User ID is not provisioned"}
        elif path=="/api/station/stations":
            status=503 if config["station_error"] else 200
            data={"detail":"Unavailable"} if status==503 else {"stations":[{"station_id":1,"name":"Downtown Charging Hub","location":"San Jose"},{"station_id":2,"name":"University <EV> Station","location":"Santa Clara"}]}
        elif path=="/api/reservation/availability":
            status=503 if config["availability_error"] else 200
            a=datetime.fromisoformat(q["start_time"][0].replace("Z","+00:00")); z=datetime.fromisoformat(q["end_time"][0].replace("Z","+00:00"))
            rows=[]
            for c in chargers:
                schedule=[b for b in bookings if b["charger_id"]==c["charger_id"] and b["status"]=="confirmed"]
                blocked=any(overlap(b,a,z) for b in schedule)
                candidate=max([z]+[datetime.fromisoformat(b["end_time"].replace("Z","+00:00")) for b in schedule]) if blocked else a
                if candidate.second or candidate.microsecond:
                    candidate=candidate.replace(second=0,microsecond=0)+timedelta(minutes=1)
                rows.append({**c,"occupied_now":False,"available":not blocked and c["operational_status"]!="offline",
                    "next_slot":None if c["operational_status"]=="offline" else {"start_time":candidate.isoformat(),"end_time":(candidate+(z-a)).isoformat()},
                    "bookings":schedule})
            data={"detail":"Unavailable"} if status==503 else {"chargers":rows,"start_time":a.isoformat(),"end_time":z.isoformat(),"schedule_end":(a+timedelta(hours=48)).isoformat()}
        elif path=="/api/reservation/reservations" and req.method=="GET":
            uid=int(q["user_id"][0])
            rows=[b for b in bookings if b["user_id"]==uid and ("status" not in q or b["status"]==q["status"][0])]
            data={"reservations":rows,"has_more":False,"upcoming_count":sum(b["user_id"]==uid and b["status"]=="confirmed" for b in bookings)}
        elif path=="/api/reservation/reservations" and req.method=="POST":
            status=config["booking_error"] or 201
            if status==201:
                data={"reservation_id":max(b["reservation_id"] for b in bookings)+1,"status":"confirmed",**payload}
                bookings.append(data.copy())
            else:data={"detail":"Charger is already reserved" if status==409 else "Unavailable"}
        elif path.startswith("/api/reservation/reservations/"):
            rid=int(path.split("/")[4]); b=next(b for b in bookings if b["reservation_id"]==rid)
            if req.method != "GET":
                b["status"]="cancelled" if req.method=="DELETE" else "completed";dispatch()
            data={"reservation":b,"message":"Reservation cancelled"} if req.method=="DELETE" else b
        elif path=="/api/queue/queue-summary":
            data={"stations":[{"station_id":s,"waiting":sum(e["station_id"]==s and e["status"]=="waiting" for e in queues),"assigning":0} for s in (1,2)],"automatic_assignment":True}
        elif path.startswith("/api/queue/queues/"):
            parts=path.split("/");sid=int(parts[4]);action=parts[5] if len(parts)>5 else ""
            if config["queue_error"]:
                status=503;data={"detail":"Unavailable"}
            elif action=="join":
                e={"queue_id":len(queues)+1,"station_id":sid,"user_id":payload["user_id"],"user_name":"Driver "+str(payload["user_id"]),"status":"waiting","joined_at":now.isoformat(),"requested_start_time":payload.get("start_time"),"requested_end_time":payload.get("end_time"),"reservation_id":None}
                queues.append(e);data={"queue_entry":e.copy()};status=201;dispatch()
            elif action=="request":
                e=next(e for e in queues if e["station_id"]==sid and e["user_id"]==payload["user_id"] and e["status"]=="waiting")
                e.update(requested_start_time=payload["start_time"],requested_end_time=payload["end_time"]);dispatch();data={"queue_entry":e}
            elif action=="leave":
                if config.get("leave_error"):
                    status=config["leave_error"];data={"detail":"Queue change temporarily unavailable"}
                else:
                    e=next(e for e in queues if e["station_id"]==sid and e["user_id"]==int(q["user_id"][0]) and e["status"]=="waiting")
                    e["status"]="cancelled";data={"queue_entry":e}
            elif action=="history":
                data={"entries":[e for e in reversed(queues) if e["station_id"]==sid and e["user_id"]==int(q["user_id"][0])],"automatic_assignment":True}
            else:
                rows=[{**e,"position":i+1} for i,e in enumerate(e for e in queues if e["station_id"]==sid and e["status"] in ("waiting","assigning"))]
                data={"station_id":sid,"queue":rows,"automatic_assignment":True}
        else:status=404;data={"detail":"Not Found"}
        r.fulfill(status=status,content_type="application/json",body=json.dumps(data))
    page.route("**/api/**",route)
    return {"calls":calls,"bookings":bookings,"queues":queues,"config":config}


def ready(page):
    page.goto(BASE)
    expect(page.locator("#driver-name")).to_contain_text("Driver 1")
    expect(page.locator("#available-chargers")).to_have_text("2")


def load_driver(page,user,email=None):
    if page.locator("#logout-button").is_visible():
        page.locator("#logout-button").click()
    expect(page.locator("#auth-panel")).to_be_visible()
    page.locator("#auth-email").fill(email or f"driver{user}@example.com")
    page.locator("#auth-password").fill(PASSWORD)
    page.locator("#auth-submit").click()
    expect(page.locator("#booker-label")).to_contain_text("driver #"+str(user))


@pytest.mark.parametrize("width,height",[(1440,1000),(390,844),(320,740)])
def test_booking_workspace_responsive_and_safe_text(page,width,height):
    fixture_api(page);page.set_viewport_size({"width":width,"height":height});ready(page)
    expect(page.locator("#total-chargers")).to_have_text("4")
    page.get_by_role("button",name="University <EV> Station",exact=False).click()
    expect(page.locator('[data-charger-id="4"]')).to_be_disabled()
    expect(page.locator("#selected-station-title")).to_have_text("University <EV> Station")
    assert page.locator(".station-name script").count()==0
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")


def test_booking_updates_selected_time_and_reservation_list(page):
    f=fixture_api(page);ready(page)
    page.locator("#reserve-button").click()
    expect(page.locator("#reservation-message")).to_contain_text("confirmed")
    expect(page.locator("#available-chargers")).to_have_text("1")
    expect(page.locator("#my-reservations")).to_contain_text("Charger #1")
    expect(page.locator("#my-reservations")).to_contain_text("Upcoming")
    expect(page.locator("#reserve-button")).to_be_disabled()
    post=next(c for c in f["calls"] if c["method"]=="POST")
    assert post["headers"]["idempotency-key"]
    assert post["body"]["start_time"].endswith("Z")
    assert not any(c["path"].endswith("/status") and c["method"]=="PATCH" for c in f["calls"])


def test_cancel_is_confirmed_and_releases_booking_window(page):
    f=fixture_api(page);ready(page);page.locator("#reserve-button").click()
    cancel=page.get_by_role("button",name="Cancel reservation",exact=True)
    expect(cancel).to_be_visible();cancel.click()
    page.get_by_role("button",name="Keep booking",exact=True).click()
    assert not any(c["method"]=="DELETE" for c in f["calls"])
    cancel.click();page.locator("#confirm-booking-change").click()
    expect(page.locator("#my-reservations")).to_contain_text("Cancelled")
    expect(page.locator("#available-chargers")).to_have_text("2")
    expect(page.locator("#bookings-message")).to_contain_text("cancelled")
    expect(page.locator("#join-button")).to_be_enabled()


def test_own_booking_blocks_queue_only_for_overlapping_station_time(page):
    fixture_api(page);ready(page)
    page.locator("#reserve-button").click()
    expect(page.locator("#reservation-message")).to_contain_text("confirmed")
    expect(page.locator("#join-button")).to_be_disabled()
    expect(page.locator("#queue-eligibility")).to_contain_text("already have a confirmed reservation")
    # Changing the booking list filter must not bypass the eligibility check.
    page.locator("#reservation-filter").select_option("cancelled")
    expect(page.locator("#my-reservations")).to_contain_text("No reservations")
    expect(page.locator("#join-button")).to_be_disabled()
    page.get_by_role("button",name="University <EV> Station",exact=False).click()
    expect(page.locator("#join-button")).to_be_enabled()
    page.get_by_role("button",name="Downtown Charging Hub",exact=False).click()
    expect(page.locator("#join-button")).to_be_disabled()
    end=page.locator("#end-time").input_value()
    next_end=page.evaluate("s=>{const d=new Date(s);d.setHours(d.getHours()+1);return new Date(d-d.getTimezoneOffset()*60000).toISOString().slice(0,16)}",end)
    page.locator("#end-time").fill(next_end)
    page.locator("#start-time").fill(end)
    page.locator("#apply-time").click()
    expect(page.locator("#join-button")).to_be_enabled()


def test_unknown_eligibility_disables_join_without_affecting_leave(page):
    f=fixture_api(page,eligibility_error=True)
    f["queues"].append({"queue_id":1,"station_id":1,"user_id":1,"status":"waiting",
        "requested_start_time":None,"requested_end_time":None,"reservation_id":None})
    ready(page)
    expect(page.locator("#join-button")).to_be_disabled()
    expect(page.locator("#queue-eligibility")).to_contain_text("could not be verified")
    expect(page.locator("#leave-button")).to_be_enabled()


def test_queue_progress_shows_real_assignment_after_cancellation(page):
    f=fixture_api(page);ready(page);page.locator("#reserve-button").click()
    expect(page.locator("#available-chargers")).to_have_text("1")
    load_driver(page,2);page.locator("#join-button").click()
    expect(page.locator("#my-queue-status")).to_contain_text("You are #1")
    load_driver(page,1);page.get_by_role("button",name="Cancel reservation",exact=True).click()
    page.locator("#confirm-booking-change").click()
    load_driver(page,2)
    expect(page.locator("#my-queue-status")).to_contain_text("Assigned charger #1")
    expect(page.locator("#my-reservations")).to_contain_text("Charger #1")
    assert not any(c["path"].endswith("/assign") for c in f["calls"])


@pytest.mark.parametrize("width",[1440,320])
def test_each_waiting_driver_can_leave_from_own_row(page,width):
    f=fixture_api(page)
    for uid,status in ((1,"waiting"),(2,"waiting"),(3,"assigning")):
        f["queues"].append({"queue_id":uid,"station_id":1,"user_id":uid,
            "user_name":"Driver "+str(uid),"status":status,
            "requested_start_time":None,"requested_end_time":None,"reservation_id":None})
    page.set_viewport_size({"width":width,"height":900});ready(page)
    expect(page.get_by_role("button",name="Leave queue for driver #3",exact=True)).to_be_disabled()
    expect(page.get_by_role("button",name="Leave queue for driver #2",exact=True)).to_be_disabled()
    load_driver(page,2)
    page.get_by_role("button",name="Leave queue for driver #2",exact=True).click()
    expect(page.locator('#queue-list [data-queue-id="2"]')).to_have_count(0)
    expect(page.locator('#queue-list [data-queue-id="1"]')).to_be_visible()
    expect(page.locator('#queue-list [data-queue-id="3"] .queue-position')).to_have_text("2")
    expect(page.locator("#queue-summary")).to_contain_text("2 drivers")
    expect(page.locator("#queue-message")).to_contain_text("You left")
    deletes=[c for c in f["calls"] if c["method"]=="DELETE"]
    assert len(deletes)==1 and deletes[0]["query"]["user_id"]==["2"]
    assert f["queues"][0]["status"]=="waiting"
    assert f["queues"][1]["status"]=="cancelled"
    expect(page.locator("#account-email")).to_have_text("driver2@example.com")
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
    load_driver(page,1)
    page.get_by_role("button",name="Leave queue for driver #1",exact=True).click()
    expect(page.locator('#queue-list [data-queue-id="1"]')).to_have_count(0)
    expect(page.locator("#my-queue-status")).to_contain_text("You left")


def test_failed_row_leave_keeps_driver_and_displays_error(page):
    f=fixture_api(page,leave_error=503)
    f["queues"].append({"queue_id":2,"station_id":1,"user_id":1,
        "status":"waiting","requested_start_time":None,"requested_end_time":None,
        "reservation_id":None})
    ready(page)
    page.get_by_role("button",name="Leave queue for driver #1",exact=True).click()
    expect(page.locator("#queue-message")).to_have_class("message error")
    expect(page.locator("#queue-message")).to_contain_text("temporarily unavailable")
    expect(page.locator('#queue-list [data-queue-id="2"]')).to_be_visible()
    assert f["queues"][0]["status"]=="waiting"


def test_next_available_time_changes_window(page):
    fixture_api(page);ready(page)
    card=page.locator(".charger-schedule").filter(has=page.get_by_role("heading",name="Charger #2",exact=True))
    old=page.locator("#start-time").input_value()
    card.get_by_role("button",name="Use next free time").click()
    expect(page.locator("#available-chargers")).to_have_text("3")
    assert page.locator("#start-time").input_value()!=old
    card.locator("summary").click()
    expect(card.locator(".schedule-list")).to_contain_text("Free")


def test_availability_outage_is_unknown_and_booking_disabled(page):
    fixture_api(page,availability_error=True);page.goto(BASE)
    expect(page.locator("#dashboard-message")).to_contain_text("availability is unknown")
    expect(page.locator("#available-chargers")).to_have_text("—")
    expect(page.locator("#reserve-button")).to_be_disabled()


def test_queue_outage_never_claims_empty_queue(page):
    fixture_api(page,queue_error=True);ready(page)
    expect(page.locator("#queue-summary")).to_contain_text("does not mean the queue is empty")
    expect(page.locator("#my-queue-status")).to_contain_text("unknown")


def test_station_outage_does_not_show_zero(page):
    fixture_api(page,station_error=True);page.goto(BASE)
    expect(page.locator("#dashboard-message")).to_contain_text("unavailable")
    expect(page.locator("#total-stations")).to_have_text("—")


@pytest.mark.parametrize("code",[409,503])
def test_failed_booking_does_not_create_frontend_success(page,code):
    fixture_api(page,booking_error=code);ready(page)
    page.locator("#reserve-button").click()
    expect(page.locator("#reservation-message")).to_have_class("message error")
    expect(page.locator("#my-reservations")).to_contain_text("No reservations")
    expect(page.locator("#available-chargers")).to_have_text("2")


def test_unknown_write_retry_reuses_idempotency_key(page):
    f=fixture_api(page,booking_error=503);ready(page)
    page.locator("#reserve-button").click()
    expect(page.locator("#reservation-message")).to_contain_text("Check its outcome")
    f["config"]["booking_error"]=0
    expect(page.locator("#reserve-button")).to_be_enabled();page.locator("#reserve-button").click()
    expect(page.locator("#reservation-message")).to_contain_text("confirmed")
    posts=[c for c in f["calls"] if c["method"]=="POST"]
    assert len(posts)==2 and posts[0]["headers"]["idempotency-key"]==posts[1]["headers"]["idempotency-key"]


def test_login_errors_and_logout_remove_private_records(page):
    fixture_api(page,auth_user=None);page.goto(BASE)
    expect(page.locator("#auth-panel")).to_be_visible()
    expect(page.locator("#workspace")).to_be_hidden()
    page.locator("#auth-email").fill("driver1@example.com")
    page.locator("#auth-password").fill("Incorrect password")
    page.locator("#auth-submit").click()
    expect(page.locator("#auth-message")).to_contain_text("incorrect")
    page.locator("#auth-password").fill(PASSWORD);page.locator("#auth-submit").click()
    expect(page.locator("#workspace")).to_be_visible()
    page.locator("#reserve-button").click()
    expect(page.locator("#my-reservations")).to_contain_text("Charger #1")
    page.locator("#logout-button").click()
    expect(page.locator("#auth-panel")).to_be_visible()
    expect(page.locator("#workspace")).to_be_hidden()
    expect(page.locator("#my-reservations")).to_be_empty()


@pytest.mark.parametrize("width",[1440,320])
def test_signup_form_confirms_password_and_creates_account(page,width):
    f=fixture_api(page,auth_user=None);page.set_viewport_size({"width":width,"height":900});page.goto(BASE)
    page.locator("#signup-tab").click()
    page.locator("#auth-name").fill("Shagufta")
    page.locator("#auth-email").fill("newuser@example.com")
    page.locator("#auth-password").fill(PASSWORD)
    page.locator("#auth-confirm-password").fill("Different password")
    page.locator("#auth-submit").click()
    expect(page.locator("#auth-message")).to_contain_text("do not match")
    assert not any(c["path"].endswith("/signup") for c in f["calls"])
    page.locator("#auth-confirm-password").fill(PASSWORD);page.locator("#auth-submit").click()
    expect(page.locator("#driver-name")).to_have_text("Shagufta")
    expect(page.locator("#account-email")).to_have_text("newuser@example.com")
    signup=next(c for c in f["calls"] if c["path"].endswith("/signup"))
    assert signup["headers"]["x-chargeflow-request"]=="1"
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
    assert PASSWORD not in page.evaluate("JSON.stringify(localStorage)")
    page.reload()
    expect(page.locator("#driver-name")).to_have_text("Shagufta")


@pytest.mark.skipif(os.getenv("CHARGEFLOW_DISPOSABLE_UI")!="true",reason="Real mutations only in the explicitly disposable UI stack")
def test_live_closed_browser_handoff_and_booking_management(page,browser):
    base=BASE
    start=datetime.now(timezone.utc)+timedelta(days=3,hours=int(time.time())%2000)
    end=start+timedelta(hours=1)
    window={"start_time":start.isoformat(),"end_time":end.isoformat()}
    ids=[]
    second=None
    with httpx.Client(base_url=base,timeout=25,trust_env=False,headers={
        "X-Service-Key":os.environ["CHARGEFLOW_TEST_SERVICE_KEY"],"X-ChargeFlow-Request":"1"}) as c:
        email="browser-"+uuid.uuid4().hex+"@example.com"
        uid=None
        chargers=c.get("/api/station/stations/2/chargers").json()["chargers"]
        try:
            for charger in chargers:
                response=c.post("/api/reservation/reservations",json={"user_id":8,"charger_id":charger["charger_id"],**window})
                assert response.status_code==201,response.text
                ids.append(response.json()["reservation_id"])
            page.goto(base)
            expect(page.locator("#auth-panel")).to_be_visible()
            out=Path(os.getenv("CHARGEFLOW_SCREENSHOT_DIR","results/shared-checks/frontend-v2"));out.mkdir(parents=True,exist_ok=True)
            page.screenshot(path=str(out/"login-desktop.png"),full_page=True)
            page.set_viewport_size({"width":390,"height":844})
            page.screenshot(path=str(out/"login-mobile.png"),full_page=True)
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
            page.set_viewport_size({"width":1440,"height":1000})
            page.locator("#signup-tab").click()
            page.locator("#auth-name").fill("Queue Driver")
            page.locator("#auth-email").fill(email)
            page.locator("#auth-password").fill(PASSWORD)
            page.locator("#auth-confirm-password").fill(PASSWORD)
            page.locator("#auth-submit").click()
            expect(page.locator("#driver-name")).to_have_text("Queue Driver")
            uid=page.request.get(base+"/api/reservation/auth/me").json()["user_id"]
            load_driver(page,uid,email)
            page.get_by_role("button",name="University Charging Station",exact=False).click()
            inputs=page.evaluate("""([a,b])=>{const local=s=>{const d=new Date(s);return new Date(d-d.getTimezoneOffset()*60000).toISOString().slice(0,16)};return [local(a),local(b)]}""",[start.isoformat(),end.isoformat()])
            page.locator("#start-time").fill(inputs[0]);page.locator("#end-time").fill(inputs[1])
            page.locator("#apply-time").click()
            expect(page.locator("#join-button")).to_be_enabled();page.locator("#join-button").click()
            expect(page.locator("#my-queue-status")).to_contain_text("You are #1")
            page.close()
            assert c.delete("/api/reservation/reservations/"+str(ids[0])).status_code==200
            deadline=time.monotonic()+25
            assigned=None
            while time.monotonic()<deadline:
                history=c.get("/api/queue/queues/2/history",params={"user_id":uid}).json()["entries"]
                assigned=next((e for e in history if e["status"]=="assigned"),None)
                if assigned:break
                time.sleep(.4)
            assert assigned,"Server did not assign after the waiting driver's browser closed"
            ids.append(assigned["reservation_id"])
            reservation=c.get("/api/reservation/reservations/"+str(assigned["reservation_id"])).json()
            assert reservation["user_id"]==uid and reservation["charger_id"]==chargers[0]["charger_id"]
            context=browser.new_context(viewport={"width":1440,"height":1000},timezone_id="America/Los_Angeles")
            second=context.new_page();second.goto(base);load_driver(second,uid,email)
            expect(second.locator("#my-reservations")).to_contain_text("Charger #"+str(reservation["charger_id"]))
            second.get_by_role("button",name="View booked time",exact=True).click()
            expect(second.locator("#selected-station-title")).to_have_text("University Charging Station")
            expect(second.locator("#my-queue-status")).to_contain_text("Assigned charger #")
            expect(second.locator("#available-chargers")).to_have_text("4")
            second.locator(".charger-calendar summary").first.click()
            out=Path(os.getenv("CHARGEFLOW_SCREENSHOT_DIR","results/shared-checks/frontend-v2"));out.mkdir(parents=True,exist_ok=True)
            second.screenshot(path=str(out/"desktop.png"),full_page=True)
            second.set_viewport_size({"width":390,"height":844})
            second.screenshot(path=str(out/"mobile.png"),full_page=True)
            assert second.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
            second.get_by_role("button",name="Cancel reservation",exact=True).click()
            second.locator("#confirm-booking-change").click()
            expect(second.locator("#my-reservations")).to_contain_text("Cancelled")
            assert c.get("/api/reservation/reservations/"+str(assigned["reservation_id"])).json()["status"]=="cancelled"
            context.close()
        finally:
            if uid is not None:c.delete("/api/queue/queues/2/leave?user_id="+str(uid))
            for rid in ids:c.delete("/api/reservation/reservations/"+str(rid))
