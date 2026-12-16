"""Transactional Gemini admission control. SQLite contains counts and timestamps only."""
from __future__ import annotations

import math
import os
import random
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from models import RateLimitSnapshot

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"


def resolve_model(model=None):
    """Keep old .env files on the same quota ledger as Google's replacement."""
    name = (model or os.getenv("GEMINI_MODEL") or "").strip().removeprefix("models/")
    return DEFAULT_GEMINI_MODEL if name in ("", "gemini-2.5-flash") else name

KNOWN_GEMINI_PROFILES: dict[str, dict[str, int | None]] = {
    # Local admission caps. Project-specific limits can be set in the environment.
    DEFAULT_GEMINI_MODEL: {"tpm": 250000, "rpm": 15, "tpd": None, "rpd": 1000, "context": 1048576, "output": 65536},
    "gemini-2.5-flash-lite": {"tpm": 250000, "rpm": 15, "tpd": None, "rpd": 1000, "context": 1048576, "output": 65536},
    "gemini-2.5-pro": {"tpm": 125000, "rpm": 5, "tpd": None, "rpd": 250, "context": 1048576, "output": 65536},
    "gemini-2.0-flash": {"tpm": 1000000, "rpm": 15, "tpd": None, "rpd": 1500, "context": 1048576, "output": 8192},
    "gemini-flash-latest": {"tpm": 250000, "rpm": 15, "tpd": None, "rpd": 1000, "context": 1048576, "output": 65536},
    "gemini-flash-lite-latest": {"tpm": 250000, "rpm": 15, "tpd": None, "rpd": 1000, "context": 1048576, "output": 65536},
    "gemini-pro-latest": {"tpm": 125000, "rpm": 5, "tpd": None, "rpd": 250, "context": 1048576, "output": 65536},
}


class LLMServiceError(RuntimeError):
    """Safe to display without exposing the request or provider error body."""


class DailyQuotaError(LLMServiceError):
    pass


def parse_duration_seconds(raw):
    if raw is None:
        return None
    value = str(raw).strip().lower()
    if re.fullmatch(r"\d+(?:\.\d+)?", value):
        return float(value)
    parts = re.findall(r"(\d+(?:\.\d+)?)(ms|s|m|h|d)", value)
    if not parts or "".join(n + unit for n, unit in parts) != value:
        return None
    return sum(float(n) * {"ms": .001, "s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
               for n, unit in parts)


@dataclass(frozen=True)
class Limits:
    tpm: int
    rpm: int
    tpd: int | None
    rpd: int | None
    context: int
    output: int
    utilization: float = .8
    reserve: int = 1400
    itpm: int | None = None
    otpm: int | None = None

    @classmethod
    def configured(cls, model):
        normalized = resolve_model(model)
        profile = KNOWN_GEMINI_PROFILES.get(normalized)
        known = profile is not None

        def setting(name, default=None, optional=False):
            raw = os.getenv("GEMINI_" + name, str(default) if default is not None else "")
            if optional and raw.lower() == "none":
                return None
            if not raw and optional and default is None:
                return None
            if not raw.isdigit() or int(raw) < 1:
                raise LLMServiceError(f"Set GEMINI_{name} to the limit for {model}.")
            return int(raw)

        if not known and any(os.getenv("GEMINI_" + k) is None for k in ("TPD_LIMIT", "RPD_LIMIT")):
            raise LLMServiceError("Set daily limits for this model, or 'none' for an unlimited quota.")
        provider_context = setting("CONTEXT_LIMIT", profile["context"] if profile else None)
        provider_output = setting("MODEL_OUTPUT_LIMIT", profile["output"] if profile else None)
        if profile:
            provider_context = min(provider_context, profile["context"])
            provider_output = min(provider_output, profile["output"])
        limits = cls(setting("TPM_LIMIT", profile["tpm"] if profile else None),
                     setting("RPM_LIMIT", profile["rpm"] if profile else None),
                     setting("TPD_LIMIT", profile["tpd"] if profile else None, True),
                     setting("RPD_LIMIT", profile["rpd"] if profile else None, True),
                     min(provider_context, setting("CONTEXT_BUDGET", provider_context)), provider_output,
                     float(os.getenv("GEMINI_BUDGET_UTILIZATION", ".80")),
                     int(os.getenv("GEMINI_REFLECTION_RESERVE", "1400")),
                     setting("ITPM_LIMIT", optional=True), setting("OTPM_LIMIT", optional=True))
        if not 0 < limits.utilization <= 1 or limits.reserve < 0:
            raise LLMServiceError("Check GEMINI_BUDGET_UTILIZATION and GEMINI_REFLECTION_RESERVE.")
        return limits


def _process_alive(pid):
    """Check a local reservation owner only after its transport lease has elapsed."""
    if pid == os.getpid():
        return True
    if os.name == "nt":
        import _winapi
        try:
            handle = _winapi.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        except OSError as exc:
            return exc.winerror != 87  # ERROR_INVALID_PARAMETER means the PID is gone
        try:
            return _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT
        finally:
            _winapi.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@dataclass
class Admission:
    id: int
    choice: int
    started: float
    waited: float
    reserved_rolling: int


class RateLimitController:
    def __init__(self, max_auto_wait_s=None, *, model=None, limits=None, path=None,
                 clock=time.time, sleep=time.sleep):
        self.model = resolve_model(model)
        self.limits = limits or Limits.configured(self.model)
        self.clock, self.sleep = clock, sleep
        self.max_auto_wait_s = float(os.getenv("GEMINI_WAIT_TIMEOUT", "180")
                                     if max_auto_wait_s is None else max_auto_wait_s)
        self.path = path or os.getenv("GEMINI_BUDGET_DB") or Path(__file__).with_name("gemini_budget.sqlite3")
        self.last_snapshot = None
        with self.transaction() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS usage(
                id INTEGER PRIMARY KEY, model TEXT, started REAL, charged_at REAL,
                input INTEGER, output INTEGER, owner_pid INTEGER)""")
            conn.execute("CREATE INDEX IF NOT EXISTS usage_model ON usage(model, charged_at)")
            conn.execute("""CREATE TABLE IF NOT EXISTS quota(
                model TEXT PRIMARY KEY, tpm INTEGER, rpd INTEGER, tokens INTEGER, token_reset REAL,
                requests INTEGER, request_reset REAL, cooldown REAL DEFAULT 0, daily_until REAL DEFAULT 0)""")
            conn.execute("INSERT OR IGNORE INTO quota(model) VALUES (?)", (self.model,))

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    def record_headers(self, headers, ticket=None):
        h = {k.lower(): v for k, v in headers.items()}
        if not any(k.startswith("x-ratelimit-") or k == "retry-after" for k in h):
            return None

        def number(key):
            raw = str(h.get("x-ratelimit-" + key, ""))
            return int(raw) if raw.isdigit() else None

        now = self.clock()
        retry = parse_duration_seconds(h.get("retry-after"))
        if retry is None and "retry-after" in h:
            try:
                stamp = parsedate_to_datetime(h["retry-after"])
                retry = max(0, stamp.replace(tzinfo=stamp.tzinfo or timezone.utc).timestamp() - now)
            except (ValueError, TypeError, OverflowError):
                pass
        snap = RateLimitSnapshot(
            limit_requests=number("limit-requests"), remaining_requests=number("remaining-requests"),
            limit_tokens=number("limit-tokens"), remaining_tokens=number("remaining-tokens"),
            reset_requests_seconds=parse_duration_seconds(h.get("x-ratelimit-reset-requests")),
            reset_tokens_seconds=parse_duration_seconds(h.get("x-ratelimit-reset-tokens")),
            retry_after_seconds=retry, observed_at_epoch=now)
        with self.transaction() as conn:
            conn.execute("""UPDATE quota SET tpm=coalesce(?,tpm), rpd=coalesce(?,rpd),
                         cooldown=max(cooldown,?) WHERE model=?""",
                         (snap.limit_tokens, snap.limit_requests, now + (retry or 0), self.model))
            # Overlapping calls may be absent from the provider snapshot. Hold their costs back.
            overlap = conn.execute("""SELECT coalesce(sum(input+output),0), count(*) FROM usage
                WHERE model=? AND id!=? AND charged_at>=?""",
                (self.model, ticket.id, ticket.started)).fetchone() if ticket else (0, 0)
            for balance, reset, remaining, duration, other, window in (
                ("tokens", "token_reset", snap.remaining_tokens, snap.reset_tokens_seconds, overlap[0], 60),
                ("requests", "request_reset", snap.remaining_requests, snap.reset_requests_seconds, overlap[1], 86400),
            ):
                if remaining is not None:
                    conn.execute(f"UPDATE quota SET {balance}=?, {reset}=? WHERE model=?",
                                 (max(0, remaining-other), now + (window if duration is None else duration), self.model))
        self.last_snapshot = snap
        return snap

    @staticmethod
    def _retry_seconds(exc, attempt, retry_after):
        match = re.search(r"try again in\s+([\d.hmsd]+)", str(exc), re.I)
        hint = parse_duration_seconds(match[1].rstrip(".")) if match else None
        if hint is not None or retry_after is not None:
            return max(hint or 0, retry_after or 0) + .25
        return min(30, 2**attempt + random.random())

    def compute_backoff_seconds(self, exc, attempt):
        snap = self.last_snapshot
        retry = snap.retry_after_seconds if snap else None
        if snap and self.clock() > snap.observed_at_epoch + (retry or 0):
            retry = None
        seconds = self._retry_seconds(exc, attempt, retry)
        return seconds if seconds <= self.max_auto_wait_s else None

    def penalize(self, exc, attempt, retry_after=None):
        now = self.clock()
        delay = self._retry_seconds(exc, attempt, retry_after)
        daily = bool(re.search(r"\b(tpd|rpd)\b|(?:per|a) day|daily", str(exc), re.I))
        if daily and retry_after is None and "try again in" not in str(exc).lower():
            delay = 86400
        col = "daily_until" if daily else "cooldown"
        with self.transaction() as conn:
            conn.execute(f"UPDATE quota SET {col}=max({col},?) WHERE model=?", (now+delay, self.model))
        if daily:
            raise DailyQuotaError(f"Gemini's daily quota is exhausted. Try again in {math.ceil(delay)} seconds.")

    def acquire(self, inputs, output, operation, on_wait=None):
        """Choose the richest fitting prompt and reserve both dimensions in one transaction."""
        start = self.clock()
        limits = self.limits
        while True:
            with self.transaction() as conn:
                now = self.clock()
                lease = max(60, float(os.getenv("GEMINI_TIMEOUT", "25")) * 2)
                stale = conn.execute("SELECT DISTINCT owner_pid FROM usage WHERE model=? "
                                     "AND charged_at<=? AND owner_pid IS NOT NULL", (self.model, now))
                for (pid,) in stale.fetchall():
                    if _process_alive(pid):
                        conn.execute("UPDATE usage SET charged_at=? WHERE model=? AND owner_pid=?",
                                     (now+lease, self.model, pid))
                    else:
                        conn.execute("UPDATE usage SET owner_pid=NULL WHERE model=? AND owner_pid=?",
                                     (self.model, pid))
                conn.execute("DELETE FROM usage WHERE model=? AND charged_at<=? AND owner_pid IS NULL",
                             (self.model, now-86400))
                rows = conn.execute("SELECT * FROM usage WHERE model=? ORDER BY charged_at",
                                    (self.model,)).fetchall()
                minute = [r for r in rows if r["charged_at"] > now-60]
                q = conn.execute("SELECT * FROM quota WHERE model=?", (self.model,)).fetchone()
                tpm = min(limits.tpm, q["tpm"] or limits.tpm)
                cap = int(tpm * limits.utilization)
                used_in = sum(r["input"] for r in minute)
                used_out = sum(r["output"] for r in minute)
                day_tokens = sum(r["input"] + r["output"] for r in rows)
                rpd = min(x for x in (q["rpd"], limits.rpd, math.inf) if x is not None)
                daily_left = rpd - len(rows)
                if (q["request_reset"] or 0) > now:
                    daily_left = min(daily_left, q["requests"])
                if daily_left < 1 or q["daily_until"] > now:
                    raise DailyQuotaError("Gemini's daily request or token quota is exhausted. Retry after it refills.")
                day_left = limits.tpd - day_tokens if limits.tpd else math.inf
                if min(inputs) + output > day_left:
                    raise DailyQuotaError("Insufficient daily token quota for this request. Retry after it refills.")
                room = cap - used_in - used_out
                if (q["token_reset"] or 0) > now:
                    room = min(room, q["tokens"] - (tpm-cap))
                hard_cap = min(cap, limits.context)
                if limits.itpm:
                    hard_cap = min(hard_cap, int(limits.itpm*limits.utilization) + output)
                if min(inputs)+output > hard_cap or output > limits.output or (
                    limits.otpm and output > int(limits.otpm*limits.utilization)
                ):
                    raise LLMServiceError("This request exceeds the configured token budget even with compact context. "
                                          "The conversation and recorded state are available for a factual reflection.")
                reserve = 0 if operation == "reflection_report" else min(limits.reserve, cap-min(inputs)-output)
                for index, inp in enumerate(inputs):
                    cost = inp + output
                    if (cost <= min(room-reserve, limits.context, day_left)
                        and len(minute) < limits.rpm and now >= q["cooldown"]
                        and (not limits.itpm or inp+used_in <= int(limits.itpm*limits.utilization))
                        and (not limits.otpm or output+used_out <= int(limits.otpm*limits.utilization))):
                        # A crashed/in-flight call retains a reservation through its transport timeout.
                        cur = conn.execute("INSERT INTO usage(model,started,charged_at,input,output,owner_pid) VALUES(?,?,?,?,?,?)",
                                           (self.model, now, now+lease, inp, output, os.getpid()))
                        conn.execute("UPDATE quota SET tokens=tokens-?, requests=requests-1 WHERE model=?",
                                     (cost, self.model))
                        return Admission(cur.lastrowid, index, now, now-start, used_in+used_out+cost)
                deadlines = [r["charged_at"]+60 for r in minute]
                deadlines.extend(t for t in (q["token_reset"], q["cooldown"]) if t and t > now)
                delay = max(.01, min(deadlines)-now) if deadlines else 1
            if now-start >= self.max_auto_wait_s:
                raise LLMServiceError("Waiting for available AI capacity timed out. Your conversation is preserved. Retry later.")
            if on_wait:
                on_wait(math.ceil(delay))
            self.sleep(min(delay, 1 if on_wait else 5, self.max_auto_wait_s-(now-start)))

    def settle(self, ticket, usage):
        with self.transaction() as conn:
            now = self.clock()
            if usage is None:
                conn.execute("UPDATE usage SET charged_at=?, owner_pid=NULL WHERE id=?", (now, ticket.id))
            else:
                inp, out = usage
                conn.execute("UPDATE usage SET charged_at=?, owner_pid=NULL, input=?, output=? WHERE id=?",
                             (now, inp, out, ticket.id))
