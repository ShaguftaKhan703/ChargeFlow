"""Real booking/availability/cancellation/automatic handoff on disposable data."""
from datetime import datetime,timedelta,timezone
import os
import time
import uuid

import httpx
import pytest

RES=os.getenv("RESERVATION_URL","http://localhost:8002")
QUEUE=os.getenv("QUEUE_URL","http://localhost:8003")
STATION=os.getenv("STATION_URL","http://localhost:8001")


def test_cancellation_automatically_assigns_waiters_in_order():
    start=datetime.now(timezone.utc)+timedelta(days=5,hours=uuid.uuid4().int%5000)
    window={"start_time":start.isoformat(),"end_time":(start+timedelta(hours=1)).isoformat()}
    bookings=[]
    with httpx.Client(timeout=20) as c:
        chargers=c.get(STATION+"/stations/2/chargers").json()["chargers"]
        ids=[x["charger_id"] for x in chargers if x["status"]!="offline"]
        assert len(ids)>=2
        try:
            for cid in ids:
                response=c.post(RES+"/reservations",json={"user_id":10,"charger_id":cid,**window})
                assert response.status_code==201,response.text
                bookings.append(response.json()["reservation_id"])
            available=c.get(RES+"/availability",params=window)
            assert available.status_code==200,available.text
            assert not any(x["available"] for x in available.json()["chargers"] if x["station_id"]==2)
            for user in (12,13):
                response=c.post(QUEUE+"/queues/2/join",json={"user_id":user,**window})
                assert response.status_code==201,response.text
            assert c.get(QUEUE+"/queues/2").json()["automatic_assignment"] is True
            assert c.delete(RES+f"/reservations/{bookings[0]}").status_code==200

            def assigned(user):
                deadline=time.monotonic()+25
                while time.monotonic()<deadline:
                    entries=c.get(QUEUE+"/queues/2/history",params={"user_id":user}).json()["entries"]
                    for e in entries:
                        if e["status"]=="assigned":
                            return c.get(RES+f"/reservations/{e['reservation_id']}").json()
                    time.sleep(.3)
                raise AssertionError(f"Driver {user} was not assigned automatically")

            first=assigned(12)
            bookings.append(first["reservation_id"])
            assert first["user_id"]==12 and first["charger_id"]==ids[0]
            second=c.get(QUEUE+"/queues/2/history",params={"user_id":13}).json()["entries"][0]
            assert second["status"] in ("waiting","assigning")
            assert c.delete(RES+f"/reservations/{first['reservation_id']}").status_code==200
            next_booking=assigned(13)
            bookings.append(next_booking["reservation_id"])
            assert next_booking["charger_id"]==ids[0]
            assert next_booking["reservation_id"]!=first["reservation_id"]
            slot=c.get(RES+"/availability",params=window).json()["chargers"]
            charger=next(x for x in slot if x["charger_id"]==ids[0])
            assert charger["available"] is False
            assert any(x["reservation_id"]==next_booking["reservation_id"] for x in charger["bookings"])
            assert charger["next_slot"]["start_time"]>=window["end_time"]
            next_start=datetime.fromisoformat(charger["next_slot"]["start_time"])
            assert next_start.second==0 and next_start.microsecond==0
            next_rows=c.get(RES+"/availability",params=charger["next_slot"]).json()["chargers"]
            assert next(x for x in next_rows if x["charger_id"]==ids[0])["available"] is True
        finally:
            for user in (12,13):
                c.delete(QUEUE+f"/queues/2/leave?user_id={user}")
            for rid in bookings:
                c.delete(RES+f"/reservations/{rid}")


def test_availability_boundary_and_cancellation_and_profile():
    start=datetime.now(timezone.utc)+timedelta(days=8,hours=uuid.uuid4().int%5000)
    end=start+timedelta(hours=1)
    window={"start_time":start.isoformat(),"end_time":end.isoformat()}
    with httpx.Client(timeout=20) as c:
        user=c.get(RES+"/users/14")
        assert user.status_code==200 and "email" not in user.json()
        response=c.post(RES+"/reservations",json={"user_id":14,"charger_id":1,**window})
        assert response.status_code==201,response.text
        rid=response.json()["reservation_id"]
        try:
            rows=c.get(RES+"/availability",params=window).json()["chargers"]
            assert next(x for x in rows if x["charger_id"]==1)["available"] is False
            adjacent={"start_time":end.isoformat(),"end_time":(end+timedelta(hours=1)).isoformat()}
            rows=c.get(RES+"/availability",params=adjacent).json()["chargers"]
            assert next(x for x in rows if x["charger_id"]==1)["available"] is True
            assert c.delete(RES+f"/reservations/{rid}").status_code==200
            rows=c.get(RES+"/availability",params=window).json()["chargers"]
            assert next(x for x in rows if x["charger_id"]==1)["available"] is True
        finally:
            c.delete(RES+f"/reservations/{rid}")


@pytest.mark.parametrize("offset",[0,30,-30])
def test_confirmed_reservation_blocks_overlapping_queue_join(offset):
    start=datetime.now(timezone.utc)+timedelta(days=18,hours=uuid.uuid4().int%5000)
    booked={"start_time":start.isoformat(),"end_time":(start+timedelta(hours=1)).isoformat()}
    other=start+timedelta(minutes=offset)
    requested={"start_time":other.isoformat(),"end_time":(other+timedelta(hours=1)).isoformat()}
    with httpx.Client(timeout=20) as c:
        response=c.post(RES+"/reservations",json={"user_id":18,"charger_id":1,**booked})
        assert response.status_code==201,response.text
        rid=response.json()["reservation_id"]
        try:
            eligibility=c.get(RES+"/queue-eligibility",params={"user_id":18,"station_id":1,**requested})
            assert eligibility.status_code==200,eligibility.text
            assert eligibility.json()["eligible"] is False
            response=c.post(QUEUE+"/queues/1/join",json={"user_id":18,**requested})
            assert response.status_code==409,response.text
            assert "confirmed reservation" in response.json()["detail"]
            assert not any(e["user_id"]==18 for e in c.get(QUEUE+"/queues/1").json()["queue"])
            # A legacy untimed entry cannot be updated into the booked window.
            joined=c.post(QUEUE+"/queues/1/join",json={"user_id":18})
            assert joined.status_code==201,joined.text
            updated=c.patch(QUEUE+"/queues/1/request",json={"user_id":18,**requested})
            assert updated.status_code==409,updated.text
            entry=next(e for e in c.get(QUEUE+"/queues/1").json()["queue"] if e["user_id"]==18)
            assert entry["requested_start_time"] is None
            assert c.delete(RES+f"/reservations/{rid}").status_code==200
            assert c.get(RES+"/queue-eligibility",params={"user_id":18,"station_id":1,**requested}).json()["eligible"] is True
        finally:
            c.delete(QUEUE+"/queues/1/leave?user_id=18")
            c.delete(RES+f"/reservations/{rid}")


def test_queue_eligibility_allows_other_times_stations_and_drivers():
    start=datetime.now(timezone.utc)+timedelta(days=18,hours=uuid.uuid4().int%5000)
    end=start+timedelta(hours=1)
    window={"start_time":start.isoformat(),"end_time":end.isoformat()}
    with httpx.Client(timeout=20) as c:
        response=c.post(RES+"/reservations",json={"user_id":18,"charger_id":1,**window})
        assert response.status_code==201,response.text
        rid=response.json()["reservation_id"]
        try:
            for params in ({"user_id":18,"station_id":2,**window},
                           {"user_id":19,"station_id":1,**window},
                           {"user_id":18,"station_id":1,"start_time":end.isoformat(),"end_time":(end+timedelta(hours=1)).isoformat()}):
                assert c.get(RES+"/queue-eligibility",params=params).json()["eligible"] is True
            assert c.patch(RES+f"/reservations/{rid}/status",json={"status":"completed"}).status_code==200
            assert c.get(RES+"/queue-eligibility",params={"user_id":18,"station_id":1,**window}).json()["eligible"] is True
        finally:
            c.delete(RES+f"/reservations/{rid}")


def test_waiting_request_is_retired_when_driver_reserves_a_matching_time():
    start=datetime.now(timezone.utc)+timedelta(days=18,hours=uuid.uuid4().int%5000)
    middle=start+timedelta(hours=1)
    end=middle+timedelta(hours=1)
    ids=[]
    with httpx.Client(timeout=20) as c:
        chargers=c.get(STATION+"/stations/2/chargers").json()["chargers"]
        try:
            # No charger fits the whole request, but a later partial slot is free.
            for charger in chargers:
                r=c.post(RES+"/reservations",json={"user_id":10,"charger_id":charger["charger_id"],"start_time":start.isoformat(),"end_time":middle.isoformat()})
                assert r.status_code==201,r.text
                ids.append(r.json()["reservation_id"])
            joined=c.post(QUEUE+"/queues/2/join",json={"user_id":18,"start_time":start.isoformat(),"end_time":end.isoformat()})
            assert joined.status_code==201,joined.text
            qid=joined.json()["queue_entry"]["queue_id"]
            r=c.post(RES+"/reservations",json={"user_id":18,"charger_id":chargers[0]["charger_id"],"start_time":middle.isoformat(),"end_time":end.isoformat()})
            assert r.status_code==201,r.text
            ids.append(r.json()["reservation_id"])
            deadline=time.monotonic()+20
            while time.monotonic()<deadline:
                entry=next(e for e in c.get(QUEUE+"/queues/2/history?user_id=18").json()["entries"] if e["queue_id"]==qid)
                if entry["status"]=="cancelled":break
                time.sleep(.2)
            assert entry["status"]=="cancelled",entry
            assert "confirmed reservation" in entry["last_assignment_error"]
            assert entry["reservation_id"] is None
        finally:
            c.delete(QUEUE+"/queues/2/leave?user_id=18")
            for rid in ids:c.delete(RES+f"/reservations/{rid}")


def test_upcoming_reservations_paginate_and_count_after_cancellation():
    start=datetime.now(timezone.utc)+timedelta(days=12,hours=uuid.uuid4().int%5000)
    ids=[]
    params={"user_id":15,"status":"confirmed","end_after":start.isoformat(),"order":"asc","include_counts":"true","limit":2}
    with httpx.Client(timeout=20) as c:
        baseline=c.get(RES+"/reservations",params=params).json()["upcoming_count"]
        try:
            for offset in (2,0,1):
                a=start+timedelta(hours=offset)
                response=c.post(RES+"/reservations",json={"user_id":15,"charger_id":1,"start_time":a.isoformat(),"end_time":(a+timedelta(hours=1)).isoformat()})
                assert response.status_code==201,response.text
                ids.append(response.json()["reservation_id"])
            first=c.get(RES+"/reservations",params=params).json()
            assert first["has_more"] is True and first["upcoming_count"]==baseline+3
            second=c.get(RES+"/reservations",params={**params,"offset":2}).json()
            rows=first["reservations"]+second["reservations"]
            own=[r for r in rows if r["reservation_id"] in ids]
            assert len(own)==3 and own[0]["start_time"]<own[1]["start_time"]<own[2]["start_time"]
            assert c.delete(RES+f"/reservations/{ids[0]}").status_code==200
            after=c.get(RES+"/reservations",params=params).json()
            assert after["upcoming_count"]==baseline+2
            assert ids[0] not in [r["reservation_id"] for r in after["reservations"]]
        finally:
            for rid in ids:c.delete(RES+f"/reservations/{rid}")
