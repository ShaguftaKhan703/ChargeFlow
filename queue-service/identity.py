"""Ask Reservation to authenticate browser sessions; Queue owns no passwords."""
import hmac
import os

import httpx
from fastapi import HTTPException
from starlette.responses import JSONResponse


def install(app, reservation_url):
    @app.middleware("http")
    async def authenticate(request, call_next):
        if not request.url.path.startswith(("/queues", "/queue-summary")):
            return await call_next(request)
        expected = os.getenv("SERVICE_API_KEY", "")
        supplied = request.headers.get("X-Service-Key", "")
        if expected and supplied and hmac.compare_digest(expected.encode(), supplied.encode()):
            return await call_next(request)
        try:
            token = request.cookies.get("chargeflow_session", "")
            if len(token) != 43:
                raise HTTPException(401, "Please log in to continue")
            async with httpx.AsyncClient(timeout=3) as client:
                response = await client.get(reservation_url+"/auth/me",
                    cookies={"chargeflow_session":token})
            if response.status_code == 401:
                raise HTTPException(401, "Your session expired. Please log in again")
            if response.status_code != 200:
                raise HTTPException(503, "Account service temporarily unavailable")
            uid = response.json()["user_id"]
            path = request.url.path
            if path.endswith("/assign"):
                raise HTTPException(403, "Charger assignment is managed by Queue Service")
            if request.method not in ("GET", "HEAD", "OPTIONS"):
                if request.headers.get("X-ChargeFlow-Request") != "1" or request.headers.get("Sec-Fetch-Site")=="cross-site":
                    raise HTTPException(403, "Missing same-origin request header")
                if path.endswith(("/join", "/request")):
                    body = await request.json()
                    if body.get("user_id") != uid:
                        raise HTTPException(403, "You can only change your own queue request")
                    if not body.get("start_time") or not body.get("end_time"):
                        raise HTTPException(422, "Choose a start and end time before joining the queue")
                elif path.endswith("/leave") and request.query_params.get("user_id") != str(uid):
                    raise HTTPException(403, "You can only leave your own queue")
            if path.endswith("/history") and request.query_params.get("user_id") != str(uid):
                raise HTTPException(403, "You can only view your own queue history")
            return await call_next(request)
        except HTTPException as error:
            return JSONResponse({"detail":error.detail}, status_code=error.status_code)
        except (httpx.RequestError, ValueError, KeyError):
            return JSONResponse({"detail":"Account service temporarily unavailable"}, status_code=503)
