import os
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

import httpx
import psycopg2
from psycopg2 import errors, pool
from fastapi import FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, model_validator

import metrics
import authentication

app = FastAPI(title="ChargeFlow Reservation Service")
metrics.install(app, "reservation")

STATION_SERVICE_URL = os.getenv(
    "STATION_SERVICE_URL",
    "http://station-service:8000"
)

MAX_DURATION = timedelta(hours=8)
START_GRACE = timedelta(minutes=1)

COLUMNS = "reservation_id, user_id, charger_id, start_time, end_time, status"

POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "10"))
POOL_WAIT_SECONDS = 5

_pool = None
_pool_lock = threading.Lock()
# ThreadedConnectionPool raises when exhausted instead of waiting, so
# requests queue on this semaphore for a free connection.
_slots = threading.BoundedSemaphore(POOL_SIZE)


def get_pool():
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = pool.ThreadedConnectionPool(
                1,
                POOL_SIZE,
                host=os.getenv("DB_HOST", "postgres"),
                database=os.getenv("DB_NAME", "chargeflow"),
                user=os.getenv("DB_USER", "chargeflow"),
                password=os.environ["DB_PASSWORD"],
                connect_timeout=2,
                options="-c statement_timeout=3000 -c lock_timeout=2000",
            )
    return _pool


@contextmanager
def db_cursor():
    """One transaction per request: commit on success, rollback on error."""
    if not _slots.acquire(timeout=POOL_WAIT_SECONDS):
        raise HTTPException(
            status_code=503,
            detail="Reservation service busy, please retry",
        )
    try:
        p = get_pool()
        conn = p.getconn()
        try:
            with conn:
                with conn.cursor() as cursor:
                    yield cursor
        finally:
            p.putconn(conn)
    finally:
        _slots.release()


def row_to_dict(row):
    return {
        "reservation_id": row[0],
        "user_id": row[1],
        "charger_id": row[2],
        "start_time": row[3].isoformat(),
        "end_time": row[4].isoformat(),
        "status": row[5],
    }


authentication.install(app, db_cursor)


class ReservationCreate(BaseModel):
    user_id: int
    # Idempotency key: a retry with the same ID returns the original
    # reservation instead of booking again. The Queue Service sends this in
    # the body; other clients may use the Idempotency-Key header instead.
    assignment_id: Optional[UUID] = None
    # Provide exactly one: a specific charger, or a station (the service
    # picks a free charger there, used by the Queue Service).
    charger_id: Optional[int] = None
    station_id: Optional[int] = None
    start_time: datetime
    end_time: datetime

    @model_validator(mode="after")
    def check_fields(self):
        if (self.charger_id is None) == (self.station_id is None):
            raise ValueError("Provide exactly one of charger_id or station_id")
        if self.start_time.tzinfo is None or self.end_time.tzinfo is None:
            raise ValueError("start_time and end_time must include a timezone")
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be after start_time")
        if self.end_time - self.start_time > MAX_DURATION:
            raise ValueError("Reservation cannot exceed 8 hours")
        return self


class StatusUpdate(BaseModel):
    status: str


def get_station_chargers(station_id):
    """Ask the Station Service (owner of charger data) for a station's chargers."""
    url = f"{STATION_SERVICE_URL}/stations/{station_id}/chargers"

    for attempt in range(3):
        try:
            response = httpx.get(url, timeout=1.0)
        except httpx.RequestError:
            pass  # Only transport failures and 502/503/504 are retryable.
        else:
            if response.status_code == 200:
                try:
                    chargers = response.json()["chargers"]
                    if not isinstance(chargers, list) or any(
                        not isinstance(charger, dict)
                        or "charger_id" not in charger or "status" not in charger
                        for charger in chargers
                    ):
                        raise ValueError("Invalid charger list")
                    return chargers
                except (ValueError, KeyError, TypeError):
                    raise HTTPException(status_code=502, detail="Invalid Station Service response")
            if 400 <= response.status_code < 500:
                raise HTTPException(status_code=response.status_code, detail="Station request rejected")
            if response.status_code not in (502, 503, 504):
                raise HTTPException(status_code=502, detail="Unexpected Station Service response")
        if attempt == 2:
            raise HTTPException(status_code=503, detail="Station Service temporarily unavailable")
        time.sleep(0.2 * (attempt + 1))


def get_reservation_by_assignment_id(assignment_id):
    """Return (reservation columns..., station_id) for an assignment ID, or None."""
    with db_cursor() as cursor:
        cursor.execute(
            """
            SELECT r.reservation_id, r.user_id, r.charger_id,
                   r.start_time, r.end_time, r.status, c.station_id
            FROM reservations r
            JOIN chargers c ON c.charger_id = r.charger_id
            WHERE r.assignment_id = %s
            """,
            (str(assignment_id),),
        )
        return cursor.fetchone()


def validate_existing_assignment(body, row):
    """Reject reuse of an assignment ID for a different reservation."""
    if (
        row[1] != body.user_id
        or row[3] != body.start_time
        or row[4] != body.end_time
        or (body.charger_id is not None and row[2] != body.charger_id)
        or (body.station_id is not None and row[6] != body.station_id)
    ):
        raise HTTPException(
            status_code=409,
            detail="Assignment ID was already used with different reservation details",
        )


def insert_reservation(user_id, charger_id, start_time, end_time, assignment_id=None,
                       prevent_user_overlap=False):
    """Insert a confirmed reservation.

    Double booking is prevented by the database exclusion constraint
    (no_overlapping_confirmed_reservations), not by a check-then-insert,
    so it holds across concurrent requests and multiple service instances.
    The unique assignment_id index makes a retried create apply once.
    Returns the row, or None if the charger is already booked for that time.
    """
    try:
        with db_cursor() as cursor:
            cursor.execute("SELECT station_id FROM chargers WHERE charger_id=%s", (charger_id,))
            charger = cursor.fetchone()
            if charger is None:
                raise HTTPException(status_code=404, detail="Charger not found")
            station_id = charger[0]
            # Queue join/update takes the same user/station lock while checking
            # eligibility over HTTP, so a committed booking cannot be missed.
            cursor.execute("SELECT pg_advisory_xact_lock(%s)",
                           ((user_id << 32) | station_id,))
            if prevent_user_overlap:
                cursor.execute("""SELECT r.reservation_id FROM reservations r
                    JOIN chargers c USING(charger_id)
                    WHERE r.user_id=%s AND c.station_id=%s AND r.status='confirmed'
                      AND r.start_time<%s AND r.end_time>%s
                      AND r.assignment_id IS DISTINCT FROM %s LIMIT 1""",
                    (user_id, station_id, end_time, start_time,
                     str(assignment_id) if assignment_id else None))
                if cursor.fetchone() is not None:
                    raise HTTPException(status_code=409,
                        detail="You already have a confirmed reservation at this station for this time")
            cursor.execute(
                f"""
                INSERT INTO reservations
                    (user_id, charger_id, start_time, end_time, status, assignment_id)
                VALUES (%s, %s, %s, %s, 'confirmed', %s)
                ON CONFLICT (assignment_id) WHERE assignment_id IS NOT NULL
                DO NOTHING
                RETURNING {COLUMNS}
                """,
                (user_id, charger_id, start_time, end_time,
                 str(assignment_id) if assignment_id else None),
            )
            row = cursor.fetchone()
        if row is None and assignment_id is not None:
            # A concurrent request with the same ID created it first.
            return get_reservation_by_assignment_id(assignment_id)
        return row
    except errors.ExclusionViolation:
        return None
    except errors.ForeignKeyViolation as e:
        constraint = e.diag.constraint_name or ""
        what = "User" if "user" in constraint else "Charger"
        raise HTTPException(status_code=404, detail=f"{what} not found")


@app.get("/")
def home():
    return {"message": "ChargeFlow Reservation Service is running"}


@app.get("/health")
def health():
    return {"status": "healthy", "service": "reservation"}


@app.get("/ready")
def ready():
    try:
        with db_cursor() as cursor:
            cursor.execute("SELECT 1")
        return {"status": "ready", "service": "reservation"}
    except psycopg2.Error:
        raise HTTPException(status_code=503, detail="Reservation database temporarily unavailable")


@app.post("/reservations", status_code=201)
def create_reservation(
    body: ReservationCreate,
    idempotency_key: Optional[UUID] = Header(None),
):
    if idempotency_key is not None:
        if body.assignment_id not in (None, idempotency_key):
            raise HTTPException(
                status_code=400,
                detail="Idempotency-Key header and assignment_id differ",
            )
        body.assignment_id = idempotency_key

    try:
        # A retry of a completed create returns the original reservation.
        # Checking first also lets it succeed while Station is down.
        if body.assignment_id is not None:
            existing = get_reservation_by_assignment_id(body.assignment_id)
            if existing is not None:
                validate_existing_assignment(body, existing)
                return row_to_dict(existing)

        if body.start_time < datetime.now(timezone.utc) - START_GRACE:
            raise HTTPException(status_code=422, detail="start_time cannot be in the past")

        if body.charger_id is not None:
            with db_cursor() as cursor:
                cursor.execute("SELECT status FROM chargers WHERE charger_id=%s", (body.charger_id,))
                equipment = cursor.fetchone()
            if equipment is None:
                raise HTTPException(status_code=404, detail="Charger not found")
            if equipment[0] in ("offline", "reserved"):
                raise HTTPException(status_code=409, detail="Charger is not in service")
            if equipment[0] == "charging" and body.start_time <= datetime.now(timezone.utc) + START_GRACE:
                raise HTTPException(status_code=409,detail="Charger is physically charging now; choose a later time")
            row = insert_reservation(
                body.user_id, body.charger_id, body.start_time, body.end_time,
                body.assignment_id,
            )
            if row is None:
                raise HTTPException(
                    status_code=409,
                    detail="Charger is already reserved for that time period",
                )
            if len(row) > 6:
                validate_existing_assignment(body, row)
            return row_to_dict(row)

        chargers = get_station_chargers(body.station_id)
        if not chargers:
            raise HTTPException(status_code=404, detail="Station not found")

        for charger in chargers:
            if charger["status"] in ("offline", "reserved"):
                continue
            if charger["status"] == "charging" and body.start_time <= datetime.now(timezone.utc) + START_GRACE:
                continue
            row = insert_reservation(
                body.user_id, charger["charger_id"],
                body.start_time, body.end_time, body.assignment_id,
                prevent_user_overlap=body.assignment_id is not None,
            )
            if row is not None:
                if len(row) > 6:
                    validate_existing_assignment(body, row)
                return row_to_dict(row)

        raise HTTPException(
            status_code=409,
            detail="No charger at this station is free for that time period",
        )
    except psycopg2.Error:
        raise HTTPException(
            status_code=503,
            detail="Reservation database temporarily unavailable",
        )


@app.get("/reservations")
def list_reservations(
    user_id: Optional[int] = None,
    charger_id: Optional[int] = None,
    status: Optional[str] = Query(None, pattern="^(confirmed|cancelled|completed)$"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    end_after: Optional[datetime] = None,
    order: str = Query("desc", pattern="^(asc|desc|recent)$"),
    include_counts: bool = False,
):
    filters, params = [], []
    for column, value in (
        ("user_id", user_id), ("charger_id", charger_id), ("status", status)
    ):
        if value is not None:
            filters.append(f"{column} = %s")
            params.append(value)
    where = "WHERE " + " AND ".join(filters) if filters else ""
    if end_after is not None:
        if end_after.tzinfo is None:
            raise HTTPException(status_code=422,detail="end_after must include a timezone")
        filters.append("end_time > %s")
        params.append(end_after)
        where = "WHERE " + " AND ".join(filters)
    ordering = "reservation_id DESC" if order == "recent" else "start_time " + order.upper() + ", reservation_id " + order.upper()

    try:
        with db_cursor() as cursor:
            cursor.execute(
                f"""
                SELECT {COLUMNS} FROM reservations
                {where}
                ORDER BY {ordering}
                LIMIT %s OFFSET %s
                """,
                (*params, limit + 1, offset),
            )
            rows = cursor.fetchall()
            count = None
            if include_counts:
                cursor.execute("SELECT count(*) FROM reservations WHERE status='confirmed' AND end_time>now() AND (%s IS NULL OR user_id=%s)",(user_id,user_id))
                count=cursor.fetchone()[0]
        return {"reservations": [row_to_dict(r) for r in rows[:limit]], "has_more": len(rows)>limit, "upcoming_count":count}
    except psycopg2.Error:
        raise HTTPException(
            status_code=503,
            detail="Reservation database temporarily unavailable",
        )


@app.get("/reservations/{reservation_id}")
def get_reservation(reservation_id: int):
    try:
        with db_cursor() as cursor:
            cursor.execute(
                f"SELECT {COLUMNS} FROM reservations WHERE reservation_id = %s",
                (reservation_id,),
            )
            row = cursor.fetchone()
    except psycopg2.Error:
        raise HTTPException(
            status_code=503,
            detail="Reservation database temporarily unavailable",
        )

    if row is None:
        raise HTTPException(status_code=404, detail="Reservation not found")
    return row_to_dict(row)


def transition(reservation_id, new_status):
    """Move a confirmed reservation to new_status.

    Only confirmed reservations can change state; the UPDATE is conditional
    so concurrent cancel/complete requests cannot both win.
    """
    try:
        with db_cursor() as cursor:
            cursor.execute(
                f"""
                UPDATE reservations SET status = %s
                WHERE reservation_id = %s AND status = 'confirmed'
                RETURNING {COLUMNS}
                """,
                (new_status, reservation_id),
            )
            row = cursor.fetchone()
            if row is not None:
                return row_to_dict(row)

            cursor.execute(
                f"SELECT {COLUMNS} FROM reservations WHERE reservation_id = %s",
                (reservation_id,),
            )
            current = cursor.fetchone()
    except psycopg2.Error:
        raise HTTPException(
            status_code=503,
            detail="Reservation database temporarily unavailable",
        )

    if current is None:
        raise HTTPException(status_code=404, detail="Reservation not found")
    if current[5] == new_status:
        return row_to_dict(current)  # idempotent retry
    raise HTTPException(
        status_code=409,
        detail=f"Reservation is already {current[5]}",
    )


@app.delete("/reservations/{reservation_id}")
def cancel_reservation(reservation_id: int):
    reservation = transition(reservation_id, "cancelled")
    return {"message": "Reservation cancelled", "reservation": reservation}


@app.patch("/reservations/{reservation_id}/status")
def update_reservation_status(reservation_id: int, update: StatusUpdate):
    if update.status not in ("cancelled", "completed"):
        raise HTTPException(
            status_code=400,
            detail="Status must be 'cancelled' or 'completed'",
        )
    return transition(reservation_id, update.status)


@app.get("/users/{user_id}")
def get_user(user_id: int):
    try:
        with db_cursor() as cursor:
            cursor.execute("SELECT user_id,name FROM users WHERE user_id=%s", (user_id,))
            row = cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="User ID is not provisioned")
        return {"user_id":row[0], "name":row[1]}
    except psycopg2.Error:
        raise HTTPException(status_code=503, detail="User information temporarily unavailable")


@app.get("/queue-eligibility")
def queue_eligibility(user_id: int, station_id: int, start_time: datetime, end_time: datetime):
    if user_id < 1 or station_id < 1:
        raise HTTPException(status_code=422, detail="User and station IDs must be positive")
    if start_time.tzinfo is None or end_time.tzinfo is None:
        raise HTTPException(status_code=422, detail="Times must include a timezone")
    if not timedelta(0) < end_time-start_time <= MAX_DURATION:
        raise HTTPException(status_code=422, detail="Choose a time window up to eight hours")
    effective_start = max(start_time, datetime.now(timezone.utc))
    try:
        with db_cursor() as cursor:
            cursor.execute("""SELECT r.reservation_id FROM reservations r
                JOIN chargers c USING(charger_id)
                WHERE r.user_id=%s AND c.station_id=%s AND r.status='confirmed'
                  AND r.start_time<%s AND r.end_time>%s
                ORDER BY r.start_time,r.reservation_id LIMIT 1""",
                (user_id, station_id, end_time, effective_start))
            conflict = cursor.fetchone() if effective_start < end_time else None
        return {"eligible": conflict is None,
                "conflicting_reservation_id": conflict[0] if conflict else None,
                "reason": "You already have a confirmed reservation at this station for this time" if conflict else ""}
    except psycopg2.Error:
        raise HTTPException(status_code=503, detail="Queue eligibility temporarily unavailable")


@app.get("/availability")
def availability(start_time: datetime, end_time: datetime):
    if start_time.tzinfo is None or end_time.tzinfo is None:
        raise HTTPException(status_code=422, detail="Times must include a timezone")
    if not timedelta(0) < end_time-start_time <= MAX_DURATION:
        raise HTTPException(status_code=422, detail="Choose a time window between zero and eight hours")
    now = datetime.now(timezone.utc)
    horizon = start_time + timedelta(hours=48)
    try:
        with db_cursor() as cursor:
            cursor.execute("""SELECT c.charger_id,c.station_id,c.status,
                EXISTS(SELECT 1 FROM reservations r WHERE r.charger_id=c.charger_id
                  AND r.status='confirmed' AND r.start_time<=%s AND r.end_time>%s)
                FROM chargers c ORDER BY c.station_id,c.charger_id""", (now,now))
            chargers = cursor.fetchall()
            cursor.execute("""SELECT reservation_id,user_id,charger_id,start_time,end_time
                FROM reservations WHERE status='confirmed' AND start_time<%s AND end_time>%s
                ORDER BY charger_id,start_time""", (horizon,start_time))
            bookings = cursor.fetchall()
        by_charger = {}
        for booking in bookings:
            by_charger.setdefault(booking[2],[]).append(booking)
        result = []
        duration = end_time-start_time
        for cid,sid,status,occupied_now in chargers:
            schedule = by_charger.get(cid,[])
            blocked = any(b[3]<end_time and b[4]>start_time for b in schedule)
            in_service = status not in ("offline","reserved")
            physically_busy = status == "charging" and start_time <= now + START_GRACE
            def minute_ceiling(value):
                floor = value.replace(second=0, microsecond=0)
                return floor + timedelta(minutes=1) if value > floor else floor
            candidate = minute_ceiling(max(start_time,now))
            for b in schedule:
                if b[4]<=candidate:
                    continue
                if candidate+duration<=b[3]:
                    break
                candidate=minute_ceiling(max(candidate,b[4]))
            next_slot = None
            if in_service and not physically_busy and candidate+duration<=horizon:
                next_slot={"start_time":candidate.isoformat(),"end_time":(candidate+duration).isoformat()}
            result.append({"charger_id":cid,"station_id":sid,"operational_status":status,
                "occupied_now":occupied_now or status=="charging","available":in_service and not blocked and not physically_busy,
                "next_slot":next_slot,
                "bookings":[{"reservation_id":b[0],"user_id":b[1],"start_time":b[3].isoformat(),"end_time":b[4].isoformat()} for b in schedule]})
        return {"start_time":start_time.isoformat(),"end_time":end_time.isoformat(),
                "schedule_end":horizon.isoformat(),"as_of":now.isoformat(),"chargers":result}
    except psycopg2.Error:
        raise HTTPException(status_code=503, detail="Booking availability temporarily unavailable")
