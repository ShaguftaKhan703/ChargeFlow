from pydantic import BaseModel
from contextlib import closing
import os
import hmac
import psycopg2
from fastapi import FastAPI, Header, HTTPException
import metrics

app = FastAPI(title="ChargeFlow Station Service")
metrics.install(app, "station")
class ChargerStatusUpdate(BaseModel):
    status: str

def get_db_connection():
    return psycopg2.connect(
        host=os.getenv("DB_HOST", "postgres"),
        database=os.getenv("DB_NAME", "chargeflow"),
        user=os.getenv("DB_USER", "chargeflow"),
        password=os.environ["DB_PASSWORD"],
        connect_timeout=2,
        options="-c statement_timeout=3000 -c lock_timeout=2000",
    )


@app.get("/")
def home():
    return {"message": "ChargeFlow Station Service is running"}


@app.get("/health")
def health():
    return {"status": "healthy", "service": "station"}


@app.get("/ready")
def ready():
    try:
        with closing(get_db_connection()) as conn, conn:
            with conn.cursor() as cursor:
                cursor.execute("SELECT 1")
        return {"status": "ready", "service": "station"}
    except psycopg2.Error:
        raise HTTPException(status_code=503, detail="Station database temporarily unavailable")


@app.get("/stations")
def get_stations():
    try:
        with closing(get_db_connection()) as conn, conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    "SELECT station_id, name, location FROM stations ORDER BY station_id"
                )
                rows = cursor.fetchall()

        return {
            "stations": [
                {"station_id": r[0], "name": r[1], "location": r[2]}
                for r in rows
            ]
        }
    except psycopg2.Error:
        raise HTTPException(
            status_code=503,
            detail="Station database temporarily unavailable"
        )


@app.get("/stations/{station_id}/chargers")
def get_chargers(station_id: int):
    try:
        with closing(get_db_connection()) as conn, conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    "SELECT station_id FROM stations WHERE station_id = %s",
                    (station_id,),
                )
                if cursor.fetchone() is None:
                    raise HTTPException(status_code=404, detail="Station not found")
                cursor.execute(
                    """
                    SELECT charger_id, status
                    FROM chargers
                    WHERE station_id = %s
                    ORDER BY charger_id
                    """,
                    (station_id,)
                )
                rows = cursor.fetchall()

        return {
            "station_id": station_id,
            "chargers": [
                {"charger_id": r[0], "status": r[1]}
                for r in rows
            ]
        }
    except psycopg2.Error:
        raise HTTPException(
            status_code=503,
            detail="Charger database temporarily unavailable"
        )


@app.patch("/chargers/{charger_id}/status")
def update_charger_status(
    charger_id: int,
    update: ChargerStatusUpdate,
    x_service_key: str = Header(default=""),
):
    expected = os.getenv("SERVICE_API_KEY", "")
    if not expected or not hmac.compare_digest(expected.encode(), x_service_key.encode()):
        raise HTTPException(403, "Equipment changes require a service credential")
    allowed_statuses = {
        "available", "charging", "offline"
    }

    if update.status not in allowed_statuses:
        raise HTTPException(
            status_code=400,
            detail=(
                "Status must be available, charging, or offline. "
                "Create reservations through the Reservation Service."
            )
        )

    try:
        with closing(get_db_connection()) as conn, conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE chargers
                    SET status = %s
                    WHERE charger_id = %s
                    RETURNING charger_id, station_id, status
                    """,
                    (update.status, charger_id)
                )
                row = cursor.fetchone()

        if row is None:
            raise HTTPException(
                status_code=404,
                detail="Charger not found"
            )

        return {
            "charger_id": row[0],
            "station_id": row[1],
            "status": row[2],
            "message": "Charger status updated"
        }

    except psycopg2.Error:
        raise HTTPException(
            status_code=503,
            detail="Station database temporarily unavailable"
        )
