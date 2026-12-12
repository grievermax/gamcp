"""Local, operator-only OAuth enrollment for the single-membership pilot."""

import argparse
import hmac
import json
import logging
import os
import stat
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import parse_qs, urlsplit

import httpx
from google_auth_oauthlib.flow import InstalledAppFlow

from gamcp.google_api import GOOGLE_TOKEN_ENDPOINT, REPORT_SCOPES, AdminAPI
from gamcp.hub.protocol import TENANT

from .import_profile import USER_SCOPES, check_client, desktop_client, validate
from .membership import SCOPES


class ConsentError(Exception):
    """Only fixed, non-sensitive messages may reach the terminal."""


def check_private_directory(directory):
    info = directory.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
        or (directory / "oauth2.txt").is_symlink()
    ):
        raise ConsentError("Use a private consent directory with no existing profile.")


def prepare(base, account, *, user_creation=False, reuse_membership_client=False):
    if reuse_membership_client and not user_creation:
        raise ConsentError("Client reuse is only available for the user profile.")
    membership = base / "gamcp-production/membership-consent"
    directory = base / "gamcp-production/user-consent" if user_creation else membership
    for folder in {directory, membership}:
        check_private_directory(folder)
    readers = [base / "gam7-ghufran", base / "gam7-ghufran-reports"]
    previous = None
    if reuse_membership_client:
        if (directory / "oauth2.txt").exists():
            raise ConsentError("User profile already exists. Refusing to replace it.")
        client = desktop_client(membership)
        saved = membership / "oauth2.txt"
        metadata = saved.lstat()
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_uid != os.geteuid()
            or metadata.st_mode & 0o077
        ):
            raise ConsentError("Expected a private membership profile.")
        previous = json.loads(saved.read_bytes())
        validate(previous, account, client)
        if set(previous["scopes"]) != SCOPES:
            raise ConsentError(
                "Membership profile does not have the exact pilot scopes."
            )
        for reader in readers:
            existing = json.loads((reader / "client_secrets.json").read_bytes())
            if client["client_id"] == existing["installed"]["client_id"]:
                raise ConsentError("Cannot reuse a directory or reports reader client.")
    else:
        check_client(directory, readers + ([membership] if user_creation else []))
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
        or (
            previous is not None
            and previous["decoded_id_token"].get("sub") != identity["sub"]
        )
    ):
        raise ConsentError(
            "Administrator does not match the existing directory identity."
        )
    return directory, client, identity["sub"]


def audit_match(
    reports, start, end, client_id, tenant_id, account, subject, *, scopes=SCOPES
):
    """Require one unambiguous grant across all actors for this dedicated client."""
    query = {
        "startTime": start.isoformat().replace("+00:00", "Z"),
        "maxResults": 100,
        "fields": "nextPageToken,items(id(time,customerId),actor(email,profileId),events(name,parameters(name,value,multiValue)))",
    }
    found = False
    for _ in range(10):
        page = reports.request(
            "GET", "reports/v1/activity/users/all/applications/token", query=query
        )
        for item in page.get("items", []):
            for event in item["events"]:
                params = {p["name"]: p for p in event.get("parameters", [])}
                if params.get("client_id", {}).get("value") != client_id:
                    continue
                if event["name"] == "activity":
                    continue
                stamp = datetime.fromisoformat(
                    item["id"]["time"].replace("Z", "+00:00")
                )
                if (
                    found
                    or event["name"] != "authorize"
                    or not start <= stamp <= end
                    or item["id"].get("customerId") != tenant_id
                    or item["actor"].get("email") != account
                    or item["actor"].get("profileId") != subject
                    or set(params.get("scope", {}).get("multiValue", [])) != scopes
                ):
                    raise ConsentError(
                        "Conflicting or ambiguous Google authorization history."
                    )
                found = True
        if not page.get("nextPageToken"):
            return found
        query["pageToken"] = page["nextPageToken"]
    raise ConsentError("Could not verify the complete Google authorization window.")


def verify_audit(credentials, account, subject, window, *, scopes=SCOPES):
    # The new token only makes a tenant GET. The separate Reports reader sees
    # no pilot token material. An audit event correlates a grant, not a token ID.
    response = httpx.get(
        "https://admin.googleapis.com/admin/directory/v1/customers/my_customer",
        params={"fields": "id,customerDomain"},
        headers={"Authorization": "Bearer " + credentials.token},
        follow_redirects=False,
        timeout=20,
    )
    response.raise_for_status()
    tenant = response.json()
    if tenant.get("customerDomain") != TENANT or not tenant.get("id"):
        raise ConsentError("Google did not confirm the enrolled Workspace tenant.")
    reports = AdminAPI(Path.home() / ".config/gam7-ghufran-reports", REPORT_SCOPES)
    print(
        "No subject in token metadata. Checking the fresh Google authorization event."
    )
    deadline = monotonic() + 300
    while True:
        if audit_match(
            reports,
            *window,
            credentials.client_id,
            tenant["id"],
            account,
            subject,
            scopes=scopes,
        ):
            print(
                "Administrator verified by matching the tenant and Google authorization event."
            )
            return
        if monotonic() >= deadline:
            raise ConsentError(
                "No matching fresh Google grant appeared. Review the audit log before retrying."
            )
        sleep(10)


def make_profile(
    credentials, client, account, subject, *, audit_window=None, user_creation=False
):
    scopes = USER_SCOPES if user_creation else SCOPES
    granted = credentials.granted_scopes
    if isinstance(granted, str):
        granted = granted.split()
    if set(granted or ()) != scopes:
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
        or set(detail.get("scope", "").split()) != scopes
    ):
        raise ConsentError(
            "Google token metadata differs from the approved client or scopes."
        )
    if (
        not subject
        or detail.get("email", account) != account
        or detail.get("email_verified", True) not in (True, "true")
        or any(detail[key] != subject for key in ("sub", "user_id") if key in detail)
    ):
        raise ConsentError(
            "Google token identity conflicts with the enrolled administrator."
        )
    if "sub" not in detail:
        if audit_window is None:
            raise ConsentError(
                "Google omitted the administrator subject. No profile saved."
            )
        verify_audit(credentials, account, subject, audit_window, scopes=scopes)

    # GAM's account metadata comes from the matched local mapping. No ID token
    # is requested, synthesized or copied from another OAuth client.
    profile = {
        "client_id": credentials.client_id,
        "client_secret": credentials.client_secret,
        "refresh_token": credentials.refresh_token,
        "token": credentials.token,
        "token_uri": GOOGLE_TOKEN_ENDPOINT,
        "token_expiry": credentials.expiry.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "scopes": sorted(scopes),
        "id_token": None,
        "decoded_id_token": {"email": account, "sub": subject},
    }
    validate(profile, account, client, user_creation=user_creation)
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


def authorize(
    directory,
    client,
    account,
    subject,
    port=8769,
    *,
    verify_via_audit=False,
    user_creation=False,
):
    scopes = USER_SCOPES if user_creation else SCOPES
    flow = InstalledAppFlow.from_client_config(
        {"installed": client}, scopes=sorted(scopes), autogenerate_code_verifier=True
    )
    started = datetime.now(timezone.utc)
    callback = receive_callback(flow, account, port)
    received = datetime.now(timezone.utc)
    flow.fetch_token(authorization_response=callback, timeout=30)
    credentials = flow.credentials
    try:
        window = None
        if verify_via_audit:
            window = (
                max(started, received - timedelta(seconds=60)),
                datetime.now(timezone.utc) + timedelta(seconds=5),
            )
        profile = make_profile(
            credentials,
            client,
            account,
            subject,
            audit_window=window,
            user_creation=user_creation,
        )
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
    parser.add_argument(
        "--verify-via-audit",
        action="store_true",
        help="If Google omits the token subject, allow tenant and fresh grant correlation via the separate Reports reader.",
    )
    parser.add_argument(
        "--user-creation",
        action="store_true",
        help="Create a separate profile for user provisioning.",
    )
    parser.add_argument(
        "--reuse-membership-client",
        action="store_true",
        help="Use the enrolled membership desktop client for a separate user grant.",
    )
    args = parser.parse_args()
    scopes = USER_SCOPES if args.user_creation else SCOPES
    if not 1024 <= args.port <= 65535:
        parser.error("Choose a port between 1024 and 65535.")
    os.umask(0o077)
    # OAuth library logs and exception strings can contain callback URLs or tokens.
    logging.disable(logging.CRITICAL)
    try:
        account = os.environ.get("PILOT_ACCOUNT", "")
        directory, client, subject = prepare(
            Path.home() / ".config",
            account,
            user_creation=args.user_creation,
            reuse_membership_client=args.reuse_membership_client,
        )
        print("Dedicated client and enrolled administrator match. Requested scopes:")
        print(*sorted(scopes), sep="\n")
        if not args.authorize:
            print("Offline check only. No Google connection or profile created.")
            return
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise ConsentError("Run consent in a private interactive terminal.")
        authorize(
            directory,
            client,
            account,
            subject,
            args.port,
            verify_via_audit=args.verify_via_audit,
            user_creation=args.user_creation,
        )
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
