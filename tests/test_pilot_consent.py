"""Synthetic loopback OAuth tests with no external requests or real credentials."""

import io
import json
import logging
import os
import socket
import stat
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
import requests
from google.oauth2.credentials import Credentials

from deploy.pilot import consent
from gamcp.google_api import GOOGLE_TOKEN_ENDPOINT, AdminAPI

EXPECTED = {
    "https://www.googleapis.com/auth/admin.directory.customer.readonly",
    "https://www.googleapis.com/auth/admin.directory.group.member",
}


class ConsentTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.base = Path(root.name) / ".config"
        self.destination = self.base / "gamcp-production/membership-consent"
        self.destination.mkdir(mode=0o700, parents=True)
        self.client = {
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": GOOGLE_TOKEN_ENDPOINT,
            "client_id": "fixture.apps.googleusercontent.com",
            "client_secret": "synthetic-client-secret",
            "redirect_uris": ["http://localhost"],
        }
        self.account = "fixture@darulghufran.org"
        self.subject = "1234"
        self.scope = " ".join(sorted(EXPECTED))
        self.output = self.destination / "oauth2.txt"
        client_file = self.destination / "client_secrets.json"
        client_file.write_text(json.dumps({"installed": self.client}))
        client_file.chmod(0o600)
        for folder in ("gam7-ghufran", "gam7-ghufran-reports"):
            directory = self.base / folder
            directory.mkdir()
            (directory / "client_secrets.json").write_text(
                json.dumps({"installed": {"client_id": "reader"}})
            )
            (directory / "oauth2.txt").write_text(
                json.dumps(
                    {
                        "client_id": "reader",
                        "refresh_token": "never-copy",
                        "decoded_id_token": {
                            "email": self.account,
                            "email_verified": True,
                            "sub": self.subject,
                            "aud": "reader",
                        },
                    }
                )
            )
        self.detail = {
            "aud": self.client["client_id"],
            "scope": self.scope,
            "sub": self.subject,
        }

    def tokeninfo(self, url, **kwargs):
        self.assertEqual(url, "https://oauth2.googleapis.com/tokeninfo")
        self.assertFalse(kwargs["follow_redirects"])
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer fixture-access")
        return httpx.Response(200, request=httpx.Request("POST", url), json=self.detail)

    def test_real_library_with_synthetic_loopback_and_token_exchange(self):
        # Use a real ephemeral loopback listener with no Google network calls.
        terminal = io.StringIO()
        sockets = []

        def browse(message, **kwargs):
            terminal.write(message)
            link = urlsplit(message.splitlines()[-1])
            self.assertEqual(link.hostname, "accounts.google.com")
            fields = parse_qs(link.query)
            self.assertEqual(set(fields["scope"][0].split()), EXPECTED)
            self.assertEqual(fields["access_type"], ["offline"])
            self.assertEqual(fields["prompt"], ["consent"])
            self.assertEqual(fields["include_granted_scopes"], ["false"])
            self.assertEqual(fields["code_challenge_method"], ["S256"])
            self.assertEqual(fields["login_hint"], [self.account])
            redirect = urlsplit(fields["redirect_uri"][0])
            self.assertEqual(redirect.hostname, "127.0.0.1")
            self.assertEqual(redirect.scheme, "http")
            self.assertGreater(redirect.port, 1023)
            # A speculative connection, unrelated request, then the true callback.
            for state in (None, "wrong", fields["state"][0]):
                sock = socket.create_connection(("127.0.0.1", redirect.port), timeout=5)
                self.addCleanup(sock.close)
                sockets.append(sock)
                if state:
                    sock.sendall(
                        (
                            f"GET /?code=fake&state={state} HTTP/1.0\r\n"
                            f"Host: {redirect.netloc}\r\n\r\n"
                        ).encode()
                    )

        def exchange(request, **kwargs):
            self.assertEqual(request.url, GOOGLE_TOKEN_ENDPOINT)
            self.assertIn("code_verifier", parse_qs(request.body))
            reply = requests.Response()
            reply.status_code = 200
            reply.request = request
            reply._content = json.dumps(
                {
                    "access_token": "fixture-access",
                    "refresh_token": "fixture-refresh",
                    "token_type": "Bearer",
                    "scope": self.scope,
                    "expires_in": 3600,
                }
            ).encode()
            return reply

        directory, client, sub = consent.prepare(self.base, self.account)
        with (
            redirect_stdout(terminal),
            patch("builtins.print", side_effect=browse),
            patch("requests.adapters.HTTPAdapter.send", side_effect=exchange),
            patch("httpx.post", side_effect=self.tokeninfo),
        ):
            consent.authorize(directory, client, self.account, sub, port=0)
        self.assertEqual(sockets[0].recv(1), b"")
        self.assertIn(b"400", sockets[1].recv(128))
        self.assertIn(b"200", sockets[2].recv(128))
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o600)
        data = json.loads(self.output.read_bytes())
        self.assertNotIn("never-copy", self.output.read_text())
        for value in ("fixture-refresh", "fixture-access", client["client_secret"]):
            self.assertNotIn(value, terminal.getvalue())
        self.assertEqual(set(data["scopes"]), EXPECTED)
        self.assertIsNone(data["id_token"])
        datetime.strptime(data["token_expiry"], "%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual(
            Credentials.from_authorized_user_info(data).refresh_token, "fixture-refresh"
        )
        consent.validate(data, self.account, client)

        def refresh(credentials, request):
            self.assertEqual(set(credentials.scopes), EXPECTED)
            credentials.token = "mock-refreshed"

        with patch.object(Credentials, "refresh", refresh):
            self.assertEqual(
                AdminAPI(directory, consent.SCOPES)._token(), "mock-refreshed"
            )
        with self.assertRaises(ValueError):
            consent.prepare(self.base, self.account)
        with self.assertRaises(FileExistsError):
            consent.save(directory, {})
        self.assertEqual(json.loads(self.output.read_bytes()), data)

    def test_rejects_bad_grants_before_saving(self):
        for changes in (
            {"granted_scopes": None},
            {"granted_scopes": sorted(EXPECTED)[:1]},
            {"granted_scopes": [*EXPECTED, "openid"]},
            {"refresh_token": None},
            {
                "granted_scopes": [
                    *EXPECTED,
                    "https://www.googleapis.com/auth/admin.directory.group",
                ]
            },
            {"client_id": "different"},
        ):
            with self.subTest(changes=changes), patch("httpx.post") as metadata:
                with self.assertRaises(consent.ConsentError):
                    consent.make_profile(
                        self.credentials(**changes),
                        self.client,
                        self.account,
                        self.subject,
                    )
                metadata.assert_not_called()
        self.assertFalse(self.output.exists())

    def credentials(self, **changes):
        kwargs = {
            "token": "fixture-access",
            "refresh_token": "fixture-refresh",
            "expiry": datetime.now(timezone.utc).replace(tzinfo=None)
            + timedelta(hours=1),
            "granted_scopes": sorted(EXPECTED),
            "scopes": sorted(EXPECTED),
            "token_uri": GOOGLE_TOKEN_ENDPOINT,
            "client_id": self.client["client_id"],
            "client_secret": self.client["client_secret"],
        }
        return Credentials(**{**kwargs, **changes})

    def test_token_metadata_must_match(self):
        for changes in (
            {"aud": "different"},
            {"sub": "wrong"},
            {"sub": None},
            {"email": "other@example.invalid"},
            {"scope": self.scope + " email"},
        ):
            with (
                self.subTest(changes=changes),
                patch.dict(self.detail, changes),
                patch("httpx.post", side_effect=self.tokeninfo),
                self.assertRaises(consent.ConsentError),
            ):
                consent.make_profile(
                    self.credentials(), self.client, self.account, self.subject
                )
        self.assertFalse(self.output.exists())

    def test_invalid_port_rejected_before_consent(self):
        for port in ("0", "1023", "65536"):
            with (
                self.subTest(port=port),
                patch("sys.argv", ["consent", "--authorize", "--port", port]),
                patch.object(consent, "prepare") as prepare,
                redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as result,
            ):
                consent.main()
            self.assertEqual(result.exception.code, 2)
            prepare.assert_not_called()

    def test_offline_default_and_sanitized_failure(self):
        self.addCleanup(logging.disable, logging.root.manager.disable)
        self.addCleanup(os.umask, os.umask(0o077))
        with (
            patch("sys.argv", ["consent"]) as args,
            patch.dict(os.environ, PILOT_ACCOUNT=self.account),
            patch.object(Path, "home", return_value=self.base.parent),
            patch.object(
                consent, "authorize", side_effect=RuntimeError("private-code")
            ) as run,
            redirect_stdout(io.StringIO()) as terminal,
            patch("sys.stdin.isatty", return_value=True),
            patch("sys.stdout.isatty", return_value=True),
        ):
            consent.main()
            run.assert_not_called()
            args.extend(["--authorize", "--port", "18769"])
            with self.assertRaises(SystemExit) as stop:
                consent.main()
            run.assert_called_once()
            self.assertEqual(run.call_args.args[-1], 18769)
            self.assertNotIn("private-code", str(stop.exception) + terminal.getvalue())
        self.assertFalse(self.output.exists())
        with self.assertRaises(consent.ConsentError):
            consent.prepare(self.base, "other@darulghufran.org")
