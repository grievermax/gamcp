import base64
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from starlette.testclient import TestClient

from deploy.pickup.custody import reveal
from deploy.pickup.gateway import application
from gamcp.hub import worker
from gamcp.hub.store import transaction


class BrowserPickup(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "test.db"
        worker.journal(self.path)
        self.id = str(uuid4())
        self.config = {"pickup_key": Fernet.generate_key()}
        self.secret = b"synthetic-browser-test"
        with transaction(self.path) as db:
            db.execute(
                "INSERT INTO password_pickup VALUES(?,?,?,?)",
                (
                    self.id,
                    Fernet(self.config["pickup_key"]).encrypt(self.secret),
                    "ready",
                    "2099-01-01T00:00:00+00:00",
                ),
            )
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        spki = self.private.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        self.frame = {"id": self.id, "key": base64.b64encode(spki).decode()}
        self.headers = {
            "Origin": "https://host.example.ts.net",
            "Tailscale-User-Login": "owner@example.invalid",
            "X-GAMCP-Pickup": "reveal",
        }

        def send(raw):
            try:
                return reveal(raw, self.path, self.config)
            except ValueError:
                return b""

        self.http = TestClient(
            application(
                self.headers["Origin"], self.headers["Tailscale-User-Login"], send
            )
        )
        self.addCleanup(self.http.close)

    def post(self, **kwargs):
        return self.http.post(
            "/reveal", headers=self.headers, json={**self.frame, **kwargs}
        )

    def test_only_explicit_authorized_reveal_consumes(self):
        page = self.http.get("/")
        self.assertEqual(page.headers["cache-control"], "no-store")
        self.assertNotIn(self.secret, page.content)
        self.assertEqual(self.http.get("/reveal").status_code, 405)
        for name in self.headers:
            for value in ("other", ""):
                headers = {**self.headers, name: value}
                self.assertEqual(
                    self.http.post(
                        "/reveal", headers=headers, json=self.frame
                    ).status_code,
                    403,
                )
        for invalid in (
            {"key": "bad"},
            {"id": str(uuid4())},
            {"id": self.id.upper()},
            {"extra": True},
        ):
            self.assertEqual(self.post(**invalid).status_code, 409)
        response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn(self.secret, response.content)
        self.assertEqual(
            self.private.decrypt(
                response.content,
                padding.OAEP(
                    mgf=padding.MGF1(hashes.SHA256()),
                    algorithm=hashes.SHA256(),
                    label=self.id.encode(),
                ),
            ),
            self.secret,
        )
        self.assertEqual(self.post().status_code, 409)
        with self.assertRaises(ValueError):
            worker._consume_pickup(self.path, self.id, self.config)
        with transaction(self.path) as db:
            self.assertEqual(
                tuple(
                    db.execute(
                        "SELECT status,ciphertext FROM password_pickup"
                    ).fetchone()
                ),
                ("retrieved", None),
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM custody_outbox WHERE status='retrieved' AND reported=0"
                ).fetchone()[0],
                1,
            )

    def test_demo_never_opens_ledger(self):
        frame = {**self.frame, "id": "00000000-0000-0000-0000-000000000000"}
        self.assertEqual(len(reveal(json.dumps(frame), None, None)), 256)

    def test_held_and_expired_are_unavailable(self):
        for status, expiry in (
            ("reserved", "2099"),
            ("failed", "2099"),
            ("ready", "2001"),
        ):
            with transaction(self.path) as db:
                db.execute(
                    "UPDATE password_pickup SET status=?,expires_at=?",
                    (status, expiry + "-01-01T00:00:00+00:00"),
                )
            self.assertEqual(self.post().status_code, 409)

    def test_two_tabs_only_one_wins(self):
        def attempt(_):
            try:
                return len(reveal(json.dumps(self.frame), self.path, self.config))
            except ValueError:
                return 0

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(attempt, range(2))), [0, 256])
