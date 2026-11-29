
import os
import time
from contextlib import closing
from datetime import datetime
import httpx
import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2.errors import UniqueViolation
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI(title="ChargeFlow Queue Service")

STATION_SERVICE_URL = os.getenv(
    "STATION_SERVICE_URL",
    "http://station-service:8000"
)
RESERVATION_SERVICE_URL = os.getenv(
    "RESERVATION_SERVICE_URL",
    "http://reservation-service:8000"
)

class JoinQueueRequest(BaseModel):
    user_id: int
class AssignQueueRequest(BaseModel):
    start_time: datetime
    end_time: datetime


def get_db_connection():
    return psycopg2.connect(
        host=os.getenv("DB_HOST", "postgres"),
        database=os.getenv("DB_NAME", "chargeflow"),
        user=os.getenv("DB_USER", "chargeflow"),
        password=os.environ["DB_PASSWORD"],
        connect_timeout=2,
        options="-c statement_timeout=3000 -c lock_timeout=2000",
    )


def call_station_service(path):
    url = f"{STATION_SERVICE_URL}{path}"

    for attempt in range(3):
        try:
            response = httpx.get(url, timeout=1.0)

        except httpx.RequestError:
            pass  # Only transport failures and 502/503/504 are retryable.
        else:
            if response.status_code == 200:
                try:
                    data = response.json()
                    if not isinstance(data, dict):
                        raise ValueError("Expected an object")
                    return data
                except ValueError:
                    raise HTTPException(status_code=502, detail="Invalid Station Service response")
            if 400 <= response.status_code < 500:
                raise HTTPException(status_code=response.status_code, detail="Station request rejected")
            if response.status_code not in (502, 503, 504):
                raise HTTPException(status_code=502, detail="Unexpected Station Service response")
        if attempt == 2:
            raise HTTPException(status_code=503, detail="Station Service temporarily unavailable")
        time.sleep(0.2 * (attempt + 1))

def call_reservation_service(payload):
    try:
        response = httpx.post(
            f"{RESERVATION_SERVICE_URL}/reservations",
            json=payload,
            timeout=5.0,
        )
        response.raise_for_status()
        try:
            return response.json()
        except ValueError:
            raise HTTPException(status_code=502, detail="Invalid Reservation Service response")

    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (400, 404, 409, 422):
            try:
                detail = exc.response.json().get("detail", "Reservation could not be created")
            except (ValueError, AttributeError):
                detail = "Reservation could not be created"
            raise HTTPException(
                status_code=exc.response.status_code,
                detail=detail,
            )

        raise HTTPException(
            status_code=503,
            detail="Reservation Service temporarily unavailable",
        )

    except httpx.RequestError:
        raise HTTPException(
            status_code=503,
            detail=(
                "Reservation outcome unknown; check reservations before retrying assignment"
            ),
        )

@app.get("/")
def home():
    return {"message": "ChargeFlow Queue Service is running"}


@app.get("/health")
def health():
    return {"status": "healthy", "service": "queue"}


@app.get("/ready")
def ready():
    try:
        with closing(get_db_connection()) as conn, conn:
            with conn.cursor() as cursor:
                cursor.execute("SELECT 1")
        return {"status": "ready", "service": "queue"}
    except psycopg2.Error:
        raise HTTPException(status_code=503, detail="Queue database temporarily unavailable")


@app.get("/queues")
def get_queues():
    """List all drivers currently waiting in queues."""
    try:
        with closing(get_db_connection()) as conn, conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute(
                    """
                    SELECT
                        q.queue_id,
                        q.user_id,
                        u.name AS user_name,
                        q.station_id,
                        q.joined_at,
                        q.status
                    FROM queue_entries q
                    JOIN users u ON u.user_id = q.user_id
                    WHERE q.status = 'waiting'
                    ORDER BY q.station_id, q.joined_at, q.queue_id
                    """
                )
                queues = cursor.fetchall()

        return {"queues": [dict(row) for row in queues]}

    except psycopg2.Error:
        raise HTTPException(
            status_code=503,
            detail="Queue database temporarily unavailable",
        )


@app.get("/queues/stations")
def get_station_information():
    return {
        "source": "Station Service",
        "data": call_station_service("/stations"),
    }


@app.get("/queues/stations/{station_id}/chargers")
def get_station_chargers(station_id: int):
    return {
        "source": "Station Service",
        "data": call_station_service(
            f"/stations/{station_id}/chargers"
        ),
    }


@app.get("/queues/{station_id}")
def get_station_queue(station_id: int):
    """View waiting drivers at one station in queue order."""
    try:
        with closing(get_db_connection()) as conn, conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute(
                    "SELECT station_id FROM stations WHERE station_id = %s",
                    (station_id,),
                )
                if cursor.fetchone() is None:
                    raise HTTPException(
                        status_code=404,
                        detail="Station not found",
                    )

                cursor.execute(
                    """
                    SELECT
                        q.queue_id,
                        q.user_id,
                        u.name AS user_name,
                        q.station_id,
                        q.joined_at,
                        q.status
                    FROM queue_entries q
                    JOIN users u ON u.user_id = q.user_id
                    WHERE q.station_id = %s
                      AND q.status = 'waiting'
                    ORDER BY q.joined_at, q.queue_id
                    """,
                    (station_id,),
                )
                rows = cursor.fetchall()

        return {
            "station_id": station_id,
            "queue": [
                {**dict(row), "position": index}
                for index, row in enumerate(rows, start=1)
            ],
        }

    except psycopg2.Error:
        raise HTTPException(
            status_code=503,
            detail="Queue database temporarily unavailable",
        )


@app.post("/queues/{station_id}/join", status_code=201)
def join_queue(station_id: int, request: JoinQueueRequest):
    """Add a driver to a station's waiting queue."""
    try:
        with closing(get_db_connection()) as conn, conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute(
                    "SELECT station_id FROM stations WHERE station_id = %s",
                    (station_id,),
                )
                if cursor.fetchone() is None:
                    raise HTTPException(
                        status_code=404,
                        detail="Station not found",
                    )

                cursor.execute(
                    "SELECT user_id FROM users WHERE user_id = %s",
                    (request.user_id,),
                )
                if cursor.fetchone() is None:
                    raise HTTPException(
                        status_code=404,
                        detail="User not found",
                    )

                cursor.execute(
                    """
                    INSERT INTO queue_entries (user_id, station_id)
                    VALUES (%s, %s)
                    RETURNING queue_id, user_id, station_id, joined_at, status
                    """,
                    (request.user_id, station_id),
                )
                entry = cursor.fetchone()

        return {
            "message": "Successfully joined queue",
            "queue_entry": dict(entry),
        }

    except UniqueViolation:
        raise HTTPException(
            status_code=409,
            detail="User is already waiting at this station",
        )
    except psycopg2.Error:
        raise HTTPException(
            status_code=503,
            detail="Queue database temporarily unavailable",
        )


@app.delete("/queues/{station_id}/leave")
def leave_queue(station_id: int, user_id: int):
    """Cancel a driver's waiting entry without deleting its history."""
    try:
        with closing(get_db_connection()) as conn, conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute(
                    """
                    UPDATE queue_entries
                    SET status = 'cancelled'
                    WHERE station_id = %s
                      AND user_id = %s
                      AND status = 'waiting'
                    RETURNING queue_id, user_id, station_id, joined_at, status
                    """,
                    (station_id, user_id),
                )
                entry = cursor.fetchone()

                if entry is None:
                    raise HTTPException(
                        status_code=404,
                        detail="No waiting queue entry found for this user at this station",
                    )

        return {
            "message": "Successfully left queue",
            "queue_entry": dict(entry),
        }

    except psycopg2.Error:
        raise HTTPException(
            status_code=503,
            detail="Queue database temporarily unavailable",
        )
@app.post("/queues/{station_id}/assign")
def assign_next_driver(
    station_id: int,
    request: AssignQueueRequest,
):
    """Reserve a charger for the first waiting driver."""
    if (
        request.start_time.tzinfo is None
        or request.end_time.tzinfo is None
    ):
        raise HTTPException(
            status_code=400,
            detail="Reservation times must include a timezone",
        )

    if request.end_time <= request.start_time:
        raise HTTPException(
            status_code=400,
            detail="end_time must be after start_time",
        )

    try:
        with closing(get_db_connection()) as conn, conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute(
                    "SELECT station_id FROM stations WHERE station_id = %s",
                    (station_id,),
                )
                if cursor.fetchone() is None:
                    raise HTTPException(
                        status_code=404,
                        detail="Station not found",
                    )

                cursor.execute(
                    """
                    SELECT queue_id, user_id, station_id
                    FROM queue_entries
                    WHERE station_id = %s AND status = 'waiting'
                    ORDER BY joined_at, queue_id
                    LIMIT 1
                    """,
                    (station_id,),
                )
                entry = cursor.fetchone()

        if entry is None:
            raise HTTPException(
                status_code=404,
                detail="No drivers are waiting at this station",
            )

        reservation = call_reservation_service({
            "user_id": entry["user_id"],
            "station_id": station_id,
            "start_time": request.start_time.isoformat(),
            "end_time": request.end_time.isoformat(),
        })

        with closing(get_db_connection()) as conn, conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute(
                    """
                    UPDATE queue_entries
                    SET status = 'assigned'
                    WHERE queue_id = %s AND status = 'waiting'
                    RETURNING queue_id, user_id, station_id, status
                    """,
                    (entry["queue_id"],),
                )
                updated_entry = cursor.fetchone()

                if updated_entry is None:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            "Reservation was created, but the queue entry "
                            "could not be assigned"
                        ),
                    )

        return {
            "message": "Reservation created for the next waiting driver",
            "queue_entry": dict(updated_entry),
            "reservation": reservation,
        }

    except HTTPException:
        raise
    except psycopg2.Error:
        raise HTTPException(
            status_code=503,
            detail="Queue database temporarily unavailable",
        )
