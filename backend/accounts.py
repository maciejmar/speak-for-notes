"""Global authentication and billing, separate from tenant data."""
from contextlib import contextmanager
from datetime import date
import hashlib
import json
import math
import os
import re
import secrets
import sqlite3
import threading
import time

from fastapi import APIRouter, HTTPException, Request, Response, WebSocket
from starlette.requests import HTTPConnection

from backend.config import settings

router = APIRouter(prefix="/api")
_ADMIN_DIGEST = "1ceca47d7d2d85cdcaf04ecd05dc1fb32ee51bbeb733efc569083da51ca8fc68"
_COOKIE = "__Host-sfn"
_TTL = 7 * 86400
_HASH_SLOTS = threading.BoundedSemaphore(2)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _reserved(email: str) -> bool:
    configured = os.getenv("ADMIN_EMAIL", "").strip().lower()
    return secrets.compare_digest(_digest(email), _digest(configured) if configured else _ADMIN_DIGEST)


@contextmanager
def _db():
    db = sqlite3.connect(settings.data_dir / "accounts.sqlite3")
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        with db:
            yield db
    finally:
        db.close()


def initialize() -> None:
    settings.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = settings.data_dir / "accounts.sqlite3"
    os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    path.chmod(0o600)
    activation = settings.data_dir / "admin-activation.txt"
    with _db() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY, email TEXT UNIQUE, is_admin INTEGER NOT NULL DEFAULT 0,
                salt BLOB, password_hash BLOB, activation_hash TEXT,
                CHECK (is_admin = 1 OR email IS NOT NULL)
            );
            CREATE UNIQUE INDEX IF NOT EXISTS single_admin ON users(is_admin) WHERE is_admin=1;
            CREATE TABLE IF NOT EXISTS sessions (
                digest TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
                expires INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS session_expiry ON sessions(expires);
            CREATE TABLE IF NOT EXISTS attempts (
                bucket TEXT PRIMARY KEY, expires INTEGER NOT NULL, hits INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS attempt_expiry ON attempts(expires);
            CREATE TABLE IF NOT EXISTS billing (
                user_id TEXT NOT NULL REFERENCES users(id),
                period_start TEXT NOT NULL, period_end TEXT NOT NULL,
                price_grosz INTEGER NOT NULL, paid_grosz INTEGER NOT NULL,
                PRIMARY KEY(user_id, period_start, period_end)
            );
        """)
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT OR IGNORE INTO users(id,is_admin) VALUES(?,1)", (secrets.token_hex(16),))
        row = db.execute("SELECT * FROM users WHERE is_admin=1").fetchone()
        if row["password_hash"] is not None:
            activation.unlink(missing_ok=True)
            return
        if activation.is_file() and not activation.is_symlink():
            activation.chmod(0o600)
            if _digest(activation.read_text().strip()) == row["activation_hash"]:
                return
        code = secrets.token_urlsafe(32)
        activation.unlink(missing_ok=True)
        with os.fdopen(os.open(activation, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(code + "\n")
        db.execute("UPDATE users SET activation_hash=? WHERE is_admin=1", (_digest(code),))


def _same_origin(conn: HTTPConnection) -> None:
    # TLS may terminate at nginx. Never take the expected host from client-supplied forwarding headers.
    host = conn.headers.get("host")
    if not host or conn.headers.getlist("origin") != [f"https://{host}"]:
        raise HTTPException(403, "Niedozwolone źródło żądania.")


def _public(row: sqlite3.Row) -> dict:
    return {"id": row["id"], "email": row["email"], "is_admin": bool(row["is_admin"])}


def _session(conn: HTTPConnection) -> dict:
    with _db() as db:
        row = db.execute("""SELECT id, email, is_admin FROM users JOIN sessions ON users.id=sessions.user_id
                            WHERE digest=? AND expires>?""",
                         (_digest(conn.cookies.get(_COOKIE, "")), int(time.time()))).fetchone()
    if not row:
        raise HTTPException(401, "Zaloguj się.")
    return _public(row)


@router.get("/auth/me")
def current_user(request: Request) -> dict:
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        _same_origin(request)
    return _session(request)


def socket_user(websocket: WebSocket) -> dict:
    _same_origin(websocket)
    return _session(websocket)


def _password(password: str, salt: bytes) -> bytes:
    with _HASH_SLOTS:
        return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=3,
                              maxmem=64 * 1024**2, dklen=32)


def _activate(db, email, password, code):
    admin = db.execute("SELECT * FROM users WHERE is_admin=1").fetchone()
    invalid = HTTPException(403, "Nieprawidłowy lub wykorzystany kod aktywacyjny.")
    if (not _reserved(email) or not isinstance(code, str) or len(code) > 128
            or not admin["activation_hash"]
            or not secrets.compare_digest(_digest(code), admin["activation_hash"])):
        raise invalid
    salt = secrets.token_bytes(16)
    updated = db.execute("""UPDATE OR IGNORE users SET email=?,salt=?,password_hash=?,activation_hash=NULL
                            WHERE is_admin=1 AND activation_hash=? AND password_hash IS NULL""",
                         (email, salt, _password(password, salt), admin["activation_hash"]))
    if not updated.rowcount:
        raise invalid


def _throttle(request: Request, email: str) -> None:
    # Commit before credential verification, including on rejected logins. Shared by workers.
    now = int(time.time())
    host = request.client.host if request.client else "unknown"
    with _db() as db:
        db.execute("DELETE FROM attempts WHERE expires<=?", (now,))
        for key, limit in (("ip:" + host, 60), ("email:" + email, 10)):
            bucket = _digest(key)
            row = db.execute("SELECT hits FROM attempts WHERE bucket=?", (bucket,)).fetchone()
            if row and row["hits"] >= limit:
                raise HTTPException(429, "Za dużo prób. Spróbuj ponownie za minutę.")
            db.execute("""INSERT INTO attempts VALUES(?,?,1)
                          ON CONFLICT(bucket) DO UPDATE SET hits=hits+1""", (bucket, now + 60))


def _authenticate(action: str, request: Request, response: Response, body: dict) -> dict:
    _same_origin(request)
    email, password = body.get("email"), body.get("password")
    if not isinstance(email, str) or not isinstance(password, str):
        raise HTTPException(422, "Podaj e-mail i hasło.")
    email = email.strip().lower()
    if len(email) > 254 or not re.fullmatch(r"[^@\s]{1,64}@[^@.\s]+(?:\.[^@.\s]+)+", email):
        raise HTTPException(422, "Niepoprawny adres e-mail.")
    if not 10 <= len(password) <= 256:
        raise HTTPException(422, "Hasło musi mieć od 10 do 256 znaków.")
    _throttle(request, email)
    with _db() as db:
        row = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if action == "login":
            derived = _password(password, row["salt"] if row else bytes(16))
            if not row or not secrets.compare_digest(derived, row["password_hash"]):
                raise HTTPException(401, "Błędny e-mail lub hasło.")
        elif action == "register":
            if row or _reserved(email):
                raise HTTPException(409, "Adres e-mail zajęty.")
            salt = secrets.token_bytes(16)
            inserted = db.execute("INSERT OR IGNORE INTO users(id,email,salt,password_hash) VALUES(?,?,?,?)",
                                  (secrets.token_hex(16), email, salt, _password(password, salt)))
            if not inserted.rowcount:
                raise HTTPException(409, "Adres e-mail zajęty.")
        else:
            _activate(db, email, password, body.get("code"))
        row = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
        db.execute("DELETE FROM sessions WHERE digest=?", (_digest(request.cookies.get(_COOKIE, "")),))
        db.execute("INSERT INTO sessions VALUES(?,?,?)", (_digest(token), row["id"], now + _TTL))
    if action == "activate":
        (settings.data_dir / "admin-activation.txt").unlink(missing_ok=True)
    response.set_cookie(_COOKIE, token, max_age=_TTL, secure=True, httponly=True, samesite="strict")
    return _public(row)


@router.post("/auth/register")
def register(request: Request, response: Response, body: dict):
    return _authenticate("register", request, response, body)


@router.post("/auth/login")
def login(request: Request, response: Response, body: dict):
    return _authenticate("login", request, response, body)


@router.post("/auth/activate")
def activate(request: Request, response: Response, body: dict):
    return _authenticate("activate", request, response, body)


@router.post("/auth/logout")
def logout(request: Request, response: Response):
    _same_origin(request)
    with _db() as db:
        db.execute("DELETE FROM sessions WHERE digest=?", (_digest(request.cookies.get(_COOKIE, "")),))
    response.delete_cookie(_COOKIE, secure=True, httponly=True, samesite="strict")
    return {"ok": True}


def _require_admin(request: Request) -> None:
    if not current_user(request)["is_admin"]:
        raise HTTPException(403, "Brak uprawnień administratora.")


def _costs(uid: str) -> dict:
    path = settings.data_dir / "users" / uid / "costs.json"
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(entries, list):
            raise ValueError
        total = round(sum(e["cost_usd"] for e in entries), 6)
        inputs = sum(e["input_tokens"] for e in entries)
        outputs = sum(e["output_tokens"] for e in entries)
        if not math.isfinite(total) or type(inputs) is not int or type(outputs) is not int:
            raise ValueError
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        entries, total, inputs, outputs = [], 0.0, 0, 0
    return {"total_cost_usd": total, "total_calls": len(entries),
            "total_input_tokens": inputs, "total_output_tokens": outputs}


def _billing(row) -> dict:
    price, paid = row["price_grosz"] or 0, row["paid_grosz"] or 0
    return {"period_start": row["period_start"], "period_end": row["period_end"],
            "price_grosz": price, "paid_grosz": paid, "balance_grosz": price - paid}


@router.get("/admin/users")
def users(request: Request) -> list[dict]:
    _require_admin(request)
    with _db() as db:
        rows = db.execute("""
            SELECT id,email,is_admin,period_start,period_end,price_grosz,paid_grosz
            FROM users LEFT JOIN billing ON billing.rowid=(
                SELECT rowid FROM billing WHERE user_id=users.id
                ORDER BY period_start DESC, period_end DESC LIMIT 1
            ) ORDER BY email
        """).fetchall()
    return [{**_public(row), "billing": _billing(row), "costs": _costs(row["id"])} for row in rows]


@router.put("/admin/users/{id}/billing")
def update_billing(id: str, request: Request, body: dict) -> dict:
    _require_admin(request)
    for key in ("price_grosz", "paid_grosz"):
        if type(body.get(key)) is not int or not 0 <= body[key] <= 2**53 - 1:
            raise HTTPException(422, "Podaj nieujemną liczbę całkowitą groszy.")
    try:
        start = date.fromisoformat(body["period_start"])
        end = date.fromisoformat(body["period_end"])
        if start > end or start.isoformat() != body["period_start"] or end.isoformat() != body["period_end"]:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise HTTPException(422, "Nieprawidłowy okres rozliczeniowy (RRRR-MM-DD).") from None
    with _db() as db:
        if not db.execute("SELECT 1 FROM users WHERE id=?", (id,)).fetchone():
            raise HTTPException(404, "Nie znaleziono użytkownika.")
        db.execute("""INSERT INTO billing(user_id,period_start,period_end,price_grosz,paid_grosz)
                      VALUES(?,?,?,?,?) ON CONFLICT(user_id,period_start,period_end)
                      DO UPDATE SET price_grosz=excluded.price_grosz, paid_grosz=excluded.paid_grosz""",
                   (id, body["period_start"], body["period_end"], body["price_grosz"], body["paid_grosz"]))
    return _billing(body)
