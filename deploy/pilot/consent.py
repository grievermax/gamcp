"""Local, operator-only OAuth enrollment for the single-membership pilot."""

import argparse
import hmac
import json
import logging
import os
import stat
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from time import monotonic
from urllib.parse import parse_qs, urlsplit

import httpx
from google_auth_oauthlib.flow import InstalledAppFlow

from gamcp.google_api import GOOGLE_TOKEN_ENDPOINT
from gamcp.hub.protocol import TENANT

from .import_profile import check_client, desktop_client, validate
from .membership import SCOPES


class ConsentError(Exception):
    """Only fixed, non-sensitive messages may reach the terminal."""


def prepare(base, account):
    directory = base / "gamcp-production/membership-consent"
    info = directory.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
        or (directory / "oauth2.txt").is_symlink()
    ):
        raise ConsentError("Use a private consent directory with no existing profile.")
    readers = [base / "gam7-ghufran", base / "gam7-ghufran-reports"]
    check_client(directory, readers)
    client = desktop_client(directory)
    # The existing directory profile supplies the enrolled email-to-subject mapping.
    # Never send its tokens to Google or copy its credentials to the new profile.
    reference = json.loads((readers[0] / "oauth2.txt").read_bytes())
    identity = reference["decoded_id_token"]
    if (
        not account.endswith("@" + TENANT)
        or identity.get("email") != account
        or identity.get("email_verified") is not True
        or not identity.get("sub")
        or identity.get("aud") != reference["client_id"]
        or client["client_id"] == reference["client_id"]
    ):
        raise ConsentError(
            "Administrator does not match the existing directory identity."
        )
    return directory, client, identity["sub"]


def make_profile(credentials, client, account, subject):
    granted = credentials.granted_scopes
    if isinstance(granted, str):
        granted = granted.split()
    if set(granted or ()) != SCOPES:
        raise ConsentError("Google did not confirm exactly the two pilot scopes.")
    if (
        not credentials.refresh_token
        or credentials.expiry is None
        or not credentials.valid
        or credentials.token_uri != GOOGLE_TOKEN_ENDPOINT
        or credentials.client_id != client["client_id"]
        or credentials.client_secret != client["client_secret"]
    ):
        raise ConsentError("Missing offline credentials or unexpected desktop client.")

    # Use Google's bearer-header tokeninfo request. Never put tokens in a URL.
    response = httpx.post(
        "https://oauth2.googleapis.com/tokeninfo",
        headers={
            "Authorization": "Bearer " + credentials.token,
            "Content-Type": "application/x-www-form-urlencoded",
        },
        follow_redirects=False,
        timeout=20,
    )
    response.raise_for_status()
    detail = response.json()
    if (
        detail.get("aud") != client["client_id"]
        or detail.get("azp", client["client_id"]) != client["client_id"]
        or set(detail.get("scope", "").split()) != SCOPES
    ):
        raise ConsentError(
            "Google token metadata differs from the approved client or scopes."
        )
    if (
        not subject
        or detail.get("sub") != subject
        or detail.get("email", account) != account
    ):
        raise ConsentError("Google did not confirm the enrolled administrator subject.")

    # GAM's account metadata comes from the matched local mapping. No ID token
    # is requested, synthesized or copied from another OAuth client.
    profile = {
        "client_id": credentials.client_id,
        "client_secret": credentials.client_secret,
        "refresh_token": credentials.refresh_token,
        "token": credentials.token,
        "token_uri": GOOGLE_TOKEN_ENDPOINT,
        "token_expiry": credentials.expiry.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "scopes": sorted(SCOPES),
        "id_token": None,
        "decoded_id_token": {"email": account, "sub": subject},
    }
    validate(profile, account, client)
    return profile


def save(directory, profile):
    # Publish a complete 0600 file without overwriting a concurrent enrollment.
    with tempfile.NamedTemporaryFile(dir=directory, mode="w", delete=False) as stream:
        pending = Path(stream.name)
        try:
            json.dump(profile, stream)
            stream.flush()
            os.fsync(stream.fileno())
            os.link(pending, directory / "oauth2.txt")
        finally:
            pending.unlink()


def receive_callback(flow, account, port):
    """Ignore idle browser preconnections and unrelated requests within one deadline."""
    callback = None

    class Callback(BaseHTTPRequestHandler):
        timeout = 2

        def log_message(self, *args):
            pass  # Never log callback paths or authorization codes.

        def do_GET(self):
            nonlocal callback
            path = urlsplit(self.path)
            params = parse_qs(path.query)
            if (
                self.headers.get("Host") != address
                or path.path != "/"
                or path.netloc
                or path.scheme
                or len(params.get("state", [])) != 1
                or not hmac.compare_digest(params["state"][0].encode(), state.encode())
                or not ("code" in params or "error" in params)
            ):
                self.send_error(400)
                return
            # OAuthlib requires HTTPS when parsing this local redirect. As in
            # InstalledAppFlow.run_local_server, only the parsed URL uses HTTPS.
            callback = "https://" + address + "/?" + path.query
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(
                b"Google responded. Check the private terminal for verification."
            )

    with HTTPServer(("127.0.0.1", port), Callback) as server:
        address = f"127.0.0.1:{server.server_port}"
        flow.redirect_uri = f"http://{address}/"
        link, state = flow.authorization_url(
            access_type="offline",
            prompt="consent",
            login_hint=account,
            include_granted_scopes="false",
        )
        print("Open this link in your private browser only:\n" + link, flush=True)
        deadline = monotonic() + 300
        while callback is None:
            server.timeout = deadline - monotonic()
            if server.timeout <= 0:
                raise ConsentError("Timed out waiting for the Google callback.")
            server.handle_request()
    return callback


def authorize(directory, client, account, subject, port=8769):
    flow = InstalledAppFlow.from_client_config(
        {"installed": client}, scopes=sorted(SCOPES), autogenerate_code_verifier=True
    )
    callback = receive_callback(flow, account, port)
    flow.fetch_token(authorization_response=callback, timeout=30)
    credentials = flow.credentials
    try:
        profile = make_profile(credentials, client, account, subject)
    except httpx.HTTPError:
        raise ConsentError(
            "Google token verification failed. Check the grant before retrying."
        ) from None
    save(directory, profile)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--authorize",
        action="store_true",
        help="Start interactive Google consent. Default is offline validation only.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8769,
        help="Loopback callback port matching both ends of the SSH forward.",
    )
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Choose a port between 1024 and 65535.")
    os.umask(0o077)
    # OAuth library logs and exception strings can contain callback URLs or tokens.
    logging.disable(logging.CRITICAL)
    try:
        account = os.environ.get("PILOT_ACCOUNT", "")
        directory, client, subject = prepare(Path.home() / ".config", account)
        print("Dedicated client and enrolled administrator match. Requested scopes:")
        print(*sorted(SCOPES), sep="\n")
        if not args.authorize:
            print("Offline check only. No Google connection or profile created.")
            return
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise ConsentError("Run consent in a private interactive terminal.")
        authorize(directory, client, account, subject, args.port)
        print("Verified and saved oauth2.txt locally. Import is a separate step.")
    except ConsentError as exc:
        raise SystemExit(str(exc)) from None
    except FileExistsError:
        raise SystemExit("Profile already exists. Refusing to replace it.") from None
    except Exception:  # noqa: BLE001 - never expose OAuth library errors or raw callbacks
        raise SystemExit(
            "Consent stopped. Check private files, Google consent and loopback access. No automatic retry."
        ) from None


if __name__ == "__main__":
    main()
