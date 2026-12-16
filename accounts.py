"""Supabase and local accounts with a shared Streamlit session gate."""
import hashlib
import hmac
import re
import secrets
import sqlite3
import time
import os
from uuid import UUID
from contextlib import closing
from pathlib import Path

import streamlit as st
import requests
from dotenv import load_dotenv
import supabase_backend as cloud

from database import journal_context
from gemini_budget import Limits, LLMServiceError, resolve_model
from theme import page_header

load_dotenv(Path(__file__).with_name(".env"))
DATA_DIR = Path(__file__).resolve().parent / ".pluto-accounts"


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


def submit_account(mode):
    username = st.session_state.login_username
    password = st.session_state.login_password
    if cloud.configured():
        signup = mode == "Register"
        st.session_state.login_password = ""
        st.session_state.pop("login_notice", None)
        email = username.strip()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            st.session_state.login_error = "Enter a valid email address."
            return
        if not password or (signup and len(password) < 6):
            st.session_state.login_error = (
                "Use a password with at least 6 characters." if signup else "Enter your password."
            )
            return
        try:
            session = cloud.auth_request("signup" if signup else "token?grant_type=password",
                                         {"email": email, "password": password})
        except requests.RequestException as exc:
            st.session_state.login_error = account_error(exc, signup)
            return
        if not session.get("access_token"):
            st.session_state.login_notice = "Check your email to confirm your account, then sign in."
            st.session_state.pop("login_error", None)
            return
        st.session_state.clear()
        store_session(session)
        return
    try:
        identity = register(username, password) if mode == "Register" else authenticate(username, password)
    except ValueError as exc:
        st.session_state.login_error = str(exc)
        return
    if identity:
        st.session_state.clear()
        st.session_state.account_identity = identity
    else:
        st.session_state.login_error = "Sign-in failed. Check your details or try again in a minute."


def store_session(session):
    st.session_state.cloud_session = {
        "access_token": session["access_token"], "refresh_token": session["refresh_token"],
        "expires": time.time() + session["expires_in"],
    }


def sign_out():
    session = st.session_state.get("cloud_session")
    st.session_state.clear()
    if session:
        try:
            cloud.auth_request("logout?scope=local", {}, session["access_token"])
        except requests.RequestException:
            pass  # The local session has already been discarded.


def require_account():
    hosted = cloud.configured()
    if hosted or os.getenv("PLUTO_STORAGE", "").lower() != "local":
        missing = [k for k in (*cloud.SETTINGS, "GEMINI_API_KEY") if not os.getenv(k, "").strip()]
        if missing:
            st.error("Missing hosting settings: " + ", ".join(missing))
            st.stop()
        if not os.environ["SUPABASE_URL"].startswith("https://"):
            st.error("The Supabase project URL must use HTTPS.")
            st.stop()
        try:
            Limits.configured(resolve_model())
        except (LLMServiceError, ValueError):
            st.error("Check the Gemini model and quota settings in the hosting secrets.")
            st.stop()
        session = st.session_state.get("cloud_session")
        if session:
            try:
                now = time.time()
                refreshed = False
                if session["expires"] <= now + 60:
                    store_session(cloud.auth_request("token?grant_type=refresh_token",
                                  {"refresh_token": session["refresh_token"]}))
                    session = st.session_state.cloud_session
                    refreshed = True
                if (
                    refreshed
                    or not st.session_state.get("account_identity")
                    or now - session.get("verified_at", 0) >= 300
                ):
                    user = cloud.auth_request("user", token=session["access_token"])
                    st.session_state.account_identity = (str(UUID(user["id"])), user["email"])
                    session["verified_at"] = now
            except requests.HTTPError as exc:
                if exc.response.status_code in (400, 401, 403):
                    st.session_state.clear()
                else:
                    st.error("Supabase sign-in is temporarily unavailable.")
                    st.stop()
            except requests.RequestException:
                st.error("Couldn’t contact Supabase. Refresh to retry.")
                st.stop()
        elif st.session_state.get("account_identity"):
            st.session_state.clear()
    elif st.session_state.get("cloud_session"):
        st.session_state.clear()
    identity = st.session_state.get("account_identity")
    if identity:
        journal_context.set(str(journal_path(identity[0])))
        return
    page_header("Welcome to Pluto", "Your private journal", opening=True)
    mode = st.radio("Account", ["Sign in", "Register"], horizontal=True, label_visibility="collapsed")
    if mode != st.session_state.get("account_form_mode"):
        st.session_state.account_form_mode = mode
        st.session_state.pop("login_error", None)
        st.session_state.pop("login_notice", None)
    if hosted and mode == "Register":
        st.caption("Use at least 6 characters for your password. A longer, unique password is safer.")
    with st.form("account_access", clear_on_submit=not hosted):
        st.text_input("Email" if hosted else "Username", key="login_username",
                      max_chars=254 if hosted else 32, autocomplete="email" if hosted else "username")
        st.text_input("Password", key="login_password", type="password", max_chars=256,
                      autocomplete="new-password" if mode == "Register" else "current-password",
                      help="Use at least 12 characters." if mode == "Register" and not hosted else None)
        st.form_submit_button("Create account" if mode == "Register" else "Sign in", type="primary",
                              on_click=submit_account, args=(mode,))
    if st.session_state.get("login_error"):
        st.error(st.session_state.login_error)
    elif st.session_state.get("login_notice"):
        st.info(st.session_state.login_notice)
    st.stop()
