"""Install an operator-authorized GAM profile from a read-only mount, once."""

import argparse
import json
import os
import stat
from pathlib import Path

from gamcp.google_api import AUTH, IDENTITY_SCOPES

if __package__:
    from .membership import SCOPES
else:
    from membership import SCOPES


USER_SCOPES = frozenset(
    {AUTH + "admin.directory.user", AUTH + "admin.directory.customer.readonly"}
)


def desktop_client(directory):
    path = directory / "client_secrets.json"
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
        raise ValueError("Desktop client needs a private, regular file")
    client = json.loads(path.read_bytes())["installed"]
    if (
        not client["client_id"].endswith(".apps.googleusercontent.com")
        or not client["client_secret"]
        or client["token_uri"] != "https://oauth2.googleapis.com/token"
        or client["auth_uri"] != "https://accounts.google.com/o/oauth2/auth"
    ):
        raise ValueError("Unexpected desktop client")
    return client


def check_client(directory, read_dirs):
    client = desktop_client(directory)
    if (directory / "oauth2.txt").exists():
        raise ValueError("Consent directory already contains an OAuth profile")
    for folder in read_dirs:
        existing = json.loads((folder / "client_secrets.json").read_bytes())
        if client["client_id"] == existing["installed"]["client_id"]:
            raise ValueError("Use a dedicated desktop client")


def validate(info, account, client, *, user_creation=False):
    if not account or info.get("decoded_id_token", {}).get("email") != account:
        raise ValueError("Unexpected Google account in GAM profile")
    if user_creation:
        if set(info["scopes"]) != USER_SCOPES:
            raise ValueError("Unexpected user provisioning scopes")
    elif not SCOPES <= set(info["scopes"]) <= SCOPES | IDENTITY_SCOPES:
        raise ValueError("Unexpected GAM scopes")
    if any(info[k] != client[k] for k in ("client_id", "client_secret")):
        raise ValueError("GAM profile differs from the selected desktop client")
    if not all(
        info.get(key) for key in ("refresh_token", "client_id", "client_secret")
    ):
        raise ValueError("Incomplete GAM profile")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["check-client", "install", "install-user"])
    args = parser.parse_args()
    os.umask(0o077)
    if args.action == "check-client":
        base = Path.home() / ".config"
        check_client(
            base / "gamcp-production/membership-consent",
            [base / "gam7-ghufran", base / "gam7-ghufran-reports"],
        )
        print("Distinct desktop client verified offline")
        return
    profile = json.loads(Path("/consent/oauth2.txt").read_bytes())
    validate(
        profile,
        os.environ["PILOT_ACCOUNT"],
        desktop_client(Path("/consent")),
        user_creation=args.action == "install-user",
    )
    destination = Path("/oauth/oauth2.txt")
    pending = destination.with_suffix(".pending")
    with pending.open("x") as stream:
        json.dump(profile, stream)
        stream.flush()
        os.fsync(stream.fileno())
        os.fchown(stream.fileno(), 0, 48063)
        os.fchmod(stream.fileno(), 0o440)
    try:
        os.link(pending, destination)
    finally:
        pending.unlink()


if __name__ == "__main__":
    main()
