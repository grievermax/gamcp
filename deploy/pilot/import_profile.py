"""Install an operator-authorized GAM profile from a read-only mount, once."""

import json
import os
from pathlib import Path

from membership import SCOPES

from gamcp.google_api import IDENTITY_SCOPES


def validate(info, account):
    if not account or info.get("decoded_id_token", {}).get("email") != account:
        raise ValueError("Unexpected Google account in GAM profile")
    if not SCOPES <= set(info["scopes"]) <= SCOPES | IDENTITY_SCOPES:
        raise ValueError("Unexpected GAM scopes")
    if not all(
        info.get(key) for key in ("refresh_token", "client_id", "client_secret")
    ):
        raise ValueError("Incomplete GAM profile")


def main():
    os.umask(0o077)
    profile = json.loads(Path("/consent/oauth2.txt").read_bytes())
    validate(profile, os.environ["PILOT_ACCOUNT"])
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
