"""Account access. Only an opaque HttpOnly cookie leaves the API."""
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from uuid import UUID

import requests
from dotenv import load_dotenv
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

import sessions
import supabase_backend as cloud

from gemini_budget import Limits, LLMServiceError, resolve_model

load_dotenv(Path(__file__).with_name(".env"))
DATA_DIR = Path(os.getenv("PLUTO_DATA_DIR") or Path(__file__).resolve().parent / ".pluto-accounts")


def account_db():
    DATA_DIR.mkdir(mode=0o700, exist_ok=True)
    db = sqlite3.connect(DATA_DIR / "accounts.sqlite3")
    db.execute("""CREATE TABLE IF NOT EXISTS accounts (
        id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, salt BLOB NOT NULL,
        digest BLOB NOT NULL, failures INTEGER NOT NULL DEFAULT 0,
        retry_after INTEGER NOT NULL DEFAULT 0)""")
    return db


def password_digest(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)


def register(username, password):
    username = username.strip().lower()
    if not re.fullmatch(r"[a-z0-9_]{3,32}", username):
        raise ValueError("Use 3–32 letters, numbers, or underscores for your username.")
    if not 12 <= len(password) <= 256:
        raise ValueError("Use a password between 12 and 256 characters.")
    salt = secrets.token_bytes(16)
    with closing(account_db()) as db, db:
        try:
            row = db.execute("INSERT INTO accounts(username,salt,digest) VALUES(?,?,?)",
                             (username, salt, password_digest(password, salt)))
        except sqlite3.IntegrityError:
            raise ValueError("That username is unavailable.") from None
        return row.lastrowid, username


def authenticate(username, password):
    username = username.strip().lower()
    with closing(account_db()) as db, db:
        row = db.execute("SELECT id,salt,digest,retry_after FROM accounts WHERE username=?",
                         (username,)).fetchone()
        now = int(time.time())
        if row and row[3] > now:
            return None
        candidate = password_digest(password[:256], row[1] if row else bytes(16))
        if row and len(password) <= 256 and hmac.compare_digest(candidate, row[2]):
            db.execute("UPDATE accounts SET failures=0,retry_after=0 WHERE id=?", (row[0],))
            return row[0], username
        if row:
            db.execute("""UPDATE accounts SET failures=(failures+1)%5,
                       retry_after=CASE WHEN failures=4 THEN ? ELSE retry_after END WHERE id=?""",
                       (now + 60, row[0]))
    return None


def journal_path(account_id):
    if cloud.configured():
        return f"supabase:{UUID(str(account_id))}"
    return DATA_DIR / f"journal-{int(account_id)}.sqlite3"


def account_error(exc, signup):
    """Show actionable messages without echoing provider text or credentials."""
    response = exc.response
    if response is None:
        return "Couldn’t reach the account service. Please try again in a moment."
    try:
        body = response.json()
    except ValueError:
        body = {}
    code = body.get("error_code") if isinstance(body, dict) else None
    if code == "weak_password":
        return "Choose a stronger password. Use at least 6 characters."
    if code == "email_address_not_authorized":
        return "Pluto can’t send confirmation emails to this address yet. Public registration is limited until email delivery is configured."
    if code == "email_address_invalid":
        return "Enter a valid email address that can receive a confirmation link."
    if code == "email_not_confirmed":
        return "Confirm your email using the link in your inbox before signing in."
    if response.status_code == 429:
        return "Too many requests. Wait a while before trying again."
    if response.status_code >= 500 or response.status_code in (401, 403):
        return "The account service is unavailable. Please try again later."
    if signup:
        return "Couldn’t register. Check your email address and password, or sign in if you already have an account."
    return "Sign-in failed. Check your email address and password."


router = APIRouter()


class Credentials(BaseModel):
    username: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=256)
    signup: bool = False
    remember: bool = True


def check_settings():
    if not cloud.configured() and os.getenv("PLUTO_STORAGE") == "local" and not os.getenv("RENDER"):
        return
    if not all(os.getenv(k, "").strip() for k in (*cloud.SETTINGS, "GEMINI_API_KEY")):
        raise HTTPException(503, "Missing Supabase or Gemini settings on the server.")
    if not os.environ["SUPABASE_URL"].startswith("https://"):
        raise HTTPException(503, "The Supabase project URL must use HTTPS.")
    try:
        Limits.configured(resolve_model())
    except (LLMServiceError, ValueError):
        raise HTTPException(503, "Check the Gemini model and quota settings.") from None


def cookie_name(request):
    secure = os.getenv("RENDER") or request.url.scheme == "https"
    return sessions.COOKIE if secure else sessions.LOCAL_COOKIE


def cloud_tokens(result):
    return {"access_token": result["access_token"], "refresh_token": result["refresh_token"],
            "expires": time.time() + result["expires_in"]}


def verified_identity(tokens):
    user = cloud.auth_request("user", token=tokens["access_token"])
    return str(UUID(user["id"])), user["email"]


def current_user(request: Request):
    check_settings()
    token = request.cookies.get(cookie_name(request))
    with sessions.session_lock(token):
        data = sessions.read(DATA_DIR, token)
        if not data or cloud.configured() != bool(data["cloud"]):
            raise HTTPException(401, "Please sign in again.")
        identity = tuple(data["identity"])
        tokens = data["cloud"]
        if tokens:
            try:
                if tokens["expires"] <= time.time() + 60:
                    tokens = cloud_tokens(cloud.auth_request("token?grant_type=refresh_token",
                                          {"refresh_token": tokens["refresh_token"]}))
                    sessions.update(DATA_DIR, token, identity, tokens)
                # Supabase verifies the access token before we choose the RLS owner.
                if verified_identity(tokens)[0] != identity[0]:
                    sessions.revoke(DATA_DIR, token)
                    raise HTTPException(401, "Please sign in again.")
            except requests.RequestException as exc:
                if exc.response is not None and exc.response.status_code in (400, 401, 403):
                    sessions.revoke(DATA_DIR, token)
                    raise HTTPException(401, "Please sign in again.") from None
                raise HTTPException(503, "Can’t reach Supabase. Please retry.") from None
        else:
            with closing(account_db()) as db:
                if not db.execute("SELECT 1 FROM accounts WHERE id=? AND username=?", identity).fetchone():
                    raise HTTPException(401, "Please sign in again.")
    session_id = hashlib.sha256(token.encode()).hexdigest()
    if request.headers.get("X-Session", session_id) != session_id:
        raise HTTPException(401, "Your session changed. Reload this page.")
    return {"name": identity[1], "session": session_id, "path": journal_path(identity[0])}


@router.get("/session")
def session(request: Request):
    try:
        user = current_user(request)
    except HTTPException as exc:
        if exc.status_code != 401:
            raise
        user = None
    return {"hosted": cloud.configured(), "user": user and user["name"],
            "session": user and user["session"]}


@router.post("/login")
def login(form: Credentials, request: Request, response: Response):
    check_settings()
    name = form.username.strip()
    tokens = None
    if cloud.configured():
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", name):
            raise HTTPException(422, "Enter a valid email address.")
        if form.signup and len(form.password) < 6:
            raise HTTPException(422, "Use at least 6 characters for your password.")
        try:
            result = cloud.auth_request("signup" if form.signup else "token?grant_type=password",
                                        {"email": name, "password": form.password})
            if not result.get("access_token"):
                return {"notice": "Check your email to confirm your account, then sign in."}
            tokens = cloud_tokens(result)
            identity = verified_identity(tokens)
        except requests.RequestException as exc:
            raise HTTPException(400, account_error(exc, form.signup)) from None
    else:
        try:
            identity = (register if form.signup else authenticate)(name, form.password)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        if not identity:
            raise HTTPException(400, "Sign-in failed. Check your details or try again in a minute.")
    token = sessions.create(DATA_DIR, identity, tokens)
    cookie = cookie_name(request)
    response.set_cookie(cookie, token, httponly=True, secure=cookie == sessions.COOKIE,
                        samesite="lax", max_age=sessions.LIFETIME if form.remember else None)
    return {"user": identity[1], "session": hashlib.sha256(token.encode()).hexdigest(),
            "hosted": cloud.configured()}


def logout(request: Request, response: Response):
    cookie = cookie_name(request)
    token = request.cookies.get(cookie)
    if not token:
        return
    session_id = hashlib.sha256(token.encode()).hexdigest()
    if request.headers.get("X-Session", session_id) != session_id:
        raise HTTPException(401, "Your session changed.")
    response.delete_cookie(cookie, secure=cookie == sessions.COOKIE, httponly=True)
    with sessions.session_lock(token):
        data = sessions.read(DATA_DIR, token)
        sessions.revoke(DATA_DIR, token)
    if data and data["cloud"]:
        try:
            cloud.auth_request("logout?scope=local", {}, data["cloud"]["access_token"])
        except requests.RequestException:
            pass  # The browser session has already been revoked.
    return session_id
