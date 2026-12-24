import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.config import settings

ORIGIN = "https://testserver"
USER = {"email": "Test@example.com", "password": "long test password"}
ADMIN = {**USER, "email": "owner@example.org"}


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(settings, "data_dir", self.data))
        from backend import accounts
        self.accounts = accounts
        self.enterContext(patch.dict(os.environ, ADMIN_EMAIL=""))
        self.enterContext(patch.object(accounts, "_ADMIN_DIGEST", hashlib.sha256(ADMIN["email"].encode()).hexdigest()))
        accounts.initialize()
        self.file = self.data / "admin-activation.txt"
        app = FastAPI()
        app.include_router(accounts.router)
        self.client = self.enterContext(TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}))

    def test_reserved_activation(self):
        db = sqlite3.connect(self.data / "accounts.sqlite3")
        self.addCleanup(db.close)
        uid, email = db.execute("SELECT id,email FROM users WHERE is_admin=1").fetchone()
        self.assertRegex(uid, r"^[0-9a-f]{32}$")
        self.assertIsNone(email)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        code = self.file.read_text().strip()
        self.assertGreaterEqual(len(code), 32)
        self.accounts.initialize()
        self.assertTrue(self.file.read_text().strip() == code)
        post = self.client.post
        self.assertEqual(post("/api/auth/register", json={**ADMIN, "email": " OWNER@example.org "}).status_code, 409)
        self.assertEqual(post("/api/auth/login", json=ADMIN).status_code, 401)
        self.assertEqual(post("/api/auth/activate", json={**ADMIN, "code": "wrong"}).status_code, 403)
        self.assertEqual(post("/api/auth/activate", json={**USER, "code": code}).status_code, 403)
        payload = {**ADMIN, "code": code}
        admin = post("/api/auth/activate", json=payload).json()
        self.assertEqual(admin["id"], uid)
        self.assertTrue(admin["is_admin"])
        self.assertEqual(admin["email"], ADMIN["email"])
        self.assertEqual(self.client.get("/api/auth/me").json(), admin)
        self.accounts.initialize()
        self.assertFalse(self.file.exists())
        self.assertEqual(post("/api/auth/activate", json=payload).status_code, 403)

    def test_session_lifecycle(self):
        client = self.client
        self.assertEqual(client.get("/api/auth/me").status_code, 401)
        response = client.post("/api/auth/register", json={**USER, "is_admin": True})
        user = response.json()
        self.assertRegex(user["id"], r"^[0-9a-f]{32}$")
        self.assertEqual(user, {"email": USER["email"].lower(), "id": user["id"], "is_admin": False})
        for flag in ("HttpOnly", "Secure", "SameSite=strict", "Path=/"):
            self.assertIn(flag, response.headers["set-cookie"])
        cookie = response.headers["set-cookie"].split(";")[0]
        self.assertEqual(client.post("/api/auth/register", json=USER).status_code, 409)
        self.assertEqual(client.post("/api/auth/logout").status_code, 200)
        self.assertEqual(client.get("/api/auth/me", headers={"cookie": cookie}).status_code, 401)
        self.assertEqual(client.post("/api/auth/login", json={**USER, "password": "another password"}).status_code, 401)
        login = client.post("/api/auth/login", json=USER)
        self.assertEqual(login.json(), user)
        replay = login.headers["set-cookie"].split(";")[0]
        with patch.object(self.accounts.time, "time", return_value=10**10):
            self.assertEqual(client.get("/api/auth/me", headers={"cookie": replay}).status_code, 401)

    def test_origin_password_limits_and_throttle(self):
        post = self.client.post
        for origin in ("https://evil.example", "http://testserver", "null", ""):
            self.assertEqual(post("/api/auth/register", json=USER, headers={"origin": origin}).status_code, 403)
        for password in ("123", "X" * 257, None):
            self.assertEqual(post("/api/auth/register", json={**USER, "password": password}).status_code, 422)
        for _ in range(10):
            self.assertEqual(post("/api/auth/activate", json=ADMIN).status_code, 403)
        self.assertEqual(post("/api/auth/activate", json=ADMIN).status_code, 429)

    def test_billing_access_history_and_costs(self):
        client = self.client
        users = "/api/admin/users"
        self.assertEqual(client.get(users).status_code, 401)
        user = client.post("/api/auth/register", json=USER).json()
        uid = user["id"]
        path = f"{users}/{uid}/billing"
        bill = dict(price_grosz=2500, period_start="2026-01-01", period_end="2026-01-31", paid_grosz=500)
        self.assertEqual(client.get(users).status_code, 403)
        self.assertEqual(client.put(path, json=bill).status_code, 403)
        folder = self.data / "users" / uid
        folder.mkdir(parents=True)
        entry = dict(agent="private", model="test", timestamp="today", input_tokens=7, output_tokens=4, cost_usd=0.003)
        (folder / "costs.json").write_text(json.dumps([entry, entry]))
        admin = client.post("/api/auth/activate", json={**ADMIN, "code": self.file.read_text().strip()}).json()
        self.assertEqual(client.put(path, json=bill, headers={"origin": "https://evil.org"}).status_code, 403)
        for invalid in ({"paid_grosz": True}, {"price_grosz": -1}, {"paid_grosz": 1.5},
                        {"period_start": "2026-02-01"}, {"period_end": "2026-02-30"}, {"period_end": "20260131"}):
            self.assertEqual(client.put(path, json={**bill, **invalid}).status_code, 422)
        self.assertEqual(client.put(path.replace(uid, "0" * 32), json=bill).status_code, 404)
        self.assertEqual(client.put(path, json=bill).json(), {**bill, "balance_grosz": 2000})
        second = {**bill, "period_start": "2026-02-01", "period_end": "2026-02-28"}
        client.put(path, json=second)
        second["paid_grosz"] = 2600
        client.put(path, json=second)
        self.accounts.initialize()
        rows = {r["id"]: r for r in client.get(users).json()}
        self.assertEqual(set(rows), {uid, admin["id"]})
        self.assertEqual(rows[admin["id"]]["costs"]["total_calls"], 0)
        self.assertEqual(rows[uid], {**user, "billing": {**second, "balance_grosz": -100},
                                     "costs": dict(total_cost_usd=0.006, total_calls=2,
                                                   total_input_tokens=14, total_output_tokens=8)})
        db = sqlite3.connect(self.data / "accounts.sqlite3")
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT paid_grosz FROM billing ORDER BY period_start").fetchall(), [(500,), (2600,)])
