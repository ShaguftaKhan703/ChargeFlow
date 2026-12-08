"""Reservation owns passwords and revocable, shared PostgreSQL sessions."""
import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode

import psycopg2
from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

COOKIE = "chargeflow_session"
ITERATIONS = 600_000
SESSION_SECONDS = 8 * 60 * 60


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt}${digest.hex()}"


def verify_password(password, encoded):
    # The same expensive check runs for missing accounts/passwords.
    encoded = encoded or f"pbkdf2_sha256${ITERATIONS}${'00' * 16}${'00' * 32}"
    try:
        algorithm, iterations, salt, expected = encoded.split("$")
        if algorithm != "pbkdf2_sha256" or int(iterations) != ITERATIONS:
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
        return hmac.compare_digest(digest.hex(), expected)
    except (ValueError, TypeError):
        return False


def service_request(request):
    expected = os.getenv("SERVICE_API_KEY", "")
    supplied = request.headers.get("X-Service-Key", "")
    return bool(expected and supplied and hmac.compare_digest(expected.encode(), supplied.encode()))


def check_csrf(request):
    # No cross-origin CORS is allowed. A foreign HTML form cannot supply this
    # header, and cross-origin JavaScript must pass a preflight we do not allow.
    if request.headers.get("X-ChargeFlow-Request") != "1":
        raise HTTPException(403, "Missing same-origin request header")
    if request.headers.get("Sec-Fetch-Site") == "cross-site":
        raise HTTPException(403, "Cross-site requests are not allowed")


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=150)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value):
        value = value.strip().lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("Enter a valid email address")
        return value


class Signup(Credentials):
    name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=12, max_length=128)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Enter your name")
        return value


def install(app, db_cursor):
    def session_user(request):
        token = request.cookies.get(COOKIE, "")
        if len(token) != 43:
            raise HTTPException(401, "Please log in to continue")
        with db_cursor() as cur:
            cur.execute("""SELECT u.user_id,u.name,u.email FROM user_sessions s
                JOIN users u USING(user_id)
                WHERE s.session_hash=%s AND s.expires_at>now()""",
                (hashlib.sha256(token.encode()).hexdigest(),))
            row = cur.fetchone()
        if row is None:
            raise HTTPException(401, "Your session expired. Please log in again")
        return {"user_id": row[0], "name": row[1], "email": row[2]}

    def issue_session(request, response, user):
        token = secrets.token_urlsafe(32)
        old = request.cookies.get(COOKIE, "")
        with db_cursor() as cur:
            if old:
                cur.execute("DELETE FROM user_sessions WHERE session_hash=%s",
                            (hashlib.sha256(old.encode()).hexdigest(),))
            cur.execute("DELETE FROM user_sessions WHERE expires_at<=now()")
            cur.execute("""INSERT INTO user_sessions(session_hash,user_id,expires_at)
                VALUES (%s,%s,%s)""", (hashlib.sha256(token.encode()).hexdigest(),
                user["user_id"], datetime.now(timezone.utc)+timedelta(seconds=SESSION_SECONDS)))
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict", path="/",
            secure=os.getenv("AUTH_COOKIE_SECURE", "false").lower()=="true",
            max_age=SESSION_SECONDS)
        response.headers["Cache-Control"] = "no-store"
        return user

    def limit_attempts(key, maximum):
        with db_cursor() as cur:
            cur.execute("""INSERT INTO auth_attempts(attempt_key,attempts,reset_at)
                VALUES (%s,1,now()+interval '15 minutes')
                ON CONFLICT(attempt_key) DO UPDATE SET
                    attempts=CASE WHEN auth_attempts.reset_at<=now() THEN 1 ELSE auth_attempts.attempts+1 END,
                    reset_at=CASE WHEN auth_attempts.reset_at<=now() THEN now()+interval '15 minutes' ELSE auth_attempts.reset_at END
                RETURNING attempts""", (hashlib.sha256(key.encode()).hexdigest(),))
            count = cur.fetchone()[0]
        if count > maximum:
            raise HTTPException(429, "Too many attempts. Try again in 15 minutes")

    @app.middleware("http")
    async def authenticate(request, call_next):
        path = request.url.path
        protected = path.startswith(("/reservations", "/users/", "/queue-eligibility"))
        try:
            if protected and not service_request(request):
                user = await run_in_threadpool(session_user, request)
                if request.method not in ("GET", "HEAD", "OPTIONS"):
                    check_csrf(request)
                uid = user["user_id"]
                if path.startswith("/queue-eligibility"):
                    if request.query_params.get("user_id") != str(uid):
                        raise HTTPException(403, "You can only check your own queue eligibility")
                elif path == "/reservations":
                    if request.method == "GET":
                        pairs = parse_qsl(request.scope["query_string"].decode())
                        if any(k=="user_id" and v!=str(uid) for k,v in pairs):
                            raise HTTPException(403, "You can only view your own bookings")
                        request.scope["query_string"] = urlencode([(k,v) for k,v in pairs if k!="user_id"] + [("user_id",uid)]).encode()
                    elif request.method == "POST":
                        body = await request.json()
                        if body.get("user_id") != uid:
                            raise HTTPException(403, "You can only book for yourself")
                elif path.startswith("/reservations/"):
                    raw_id = path.split("/")[2]
                    if not raw_id.isascii() or not raw_id.isdigit():
                        raise HTTPException(404, "Reservation not found")
                    if raw_id.isdigit():
                        def owns():
                            with db_cursor() as cur:
                                cur.execute("SELECT user_id FROM reservations WHERE reservation_id=%s", (int(raw_id),))
                                row = cur.fetchone()
                            return row is not None and row[0]==uid
                        if not await run_in_threadpool(owns):
                            raise HTTPException(404, "Reservation not found")
                elif path != "/users/"+str(uid):
                    raise HTTPException(403, "You can only view your own profile")
            return await call_next(request)
        except HTTPException as error:
            return JSONResponse({"detail": error.detail}, status_code=error.status_code)
        except (ValueError, AttributeError):
            return JSONResponse({"detail": "Invalid request"}, status_code=422)
        except psycopg2.Error:
            return JSONResponse({"detail": "Account service temporarily unavailable"}, status_code=503)

    @app.post("/auth/signup", status_code=201)
    def signup(body: Signup, request: Request, response: Response):
        check_csrf(request)
        try:
            limit_attempts("signup:" + (request.client.host if request.client else "local"), 30)
            encoded = hash_password(body.password)
            with db_cursor() as cur:
                cur.execute("""INSERT INTO users(name,email,password_hash) VALUES (%s,%s,%s)
                    RETURNING user_id,name,email""", (body.name, body.email, encoded))
                row = cur.fetchone()
            return issue_session(request, response, {"user_id":row[0],"name":row[1],"email":row[2]})
        except psycopg2.errors.UniqueViolation:
            raise HTTPException(409, "This email is already registered. Please log in")

    @app.post("/auth/login")
    def login(body: Credentials, request: Request, response: Response):
        check_csrf(request)
        limit_attempts("login:"+body.email, 10)
        limit_attempts("login-ip:" + (request.client.host if request.client else "local"), 100)
        with db_cursor() as cur:
            cur.execute("SELECT user_id,name,email,password_hash FROM users WHERE lower(email)=%s", (body.email,))
            row = cur.fetchone()
        if not verify_password(body.password, row[3] if row else None):
            raise HTTPException(401, "Email or password is incorrect")
        with db_cursor() as cur:
            cur.execute("DELETE FROM auth_attempts WHERE attempt_key=%s",
                        (hashlib.sha256(("login:"+body.email).encode()).hexdigest(),))
        return issue_session(request, response, {"user_id":row[0],"name":row[1],"email":row[2]})

    @app.get("/auth/me")
    def me(request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return session_user(request)

    @app.post("/auth/logout")
    def logout(request: Request, response: Response):
        check_csrf(request)
        token = request.cookies.get(COOKIE, "")
        with db_cursor() as cur:
            cur.execute("DELETE FROM user_sessions WHERE session_hash=%s",
                        (hashlib.sha256(token.encode()).hexdigest(),))
        response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict",
            secure=os.getenv("AUTH_COOKIE_SECURE", "false").lower()=="true")
        return {"message": "Logged out"}
