"""Offline initialization in a one-shot container with read-only broker trust."""

import hashlib
import json
import os
import sqlite3
from pathlib import Path

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from gamcp.hub.security import actor_id, private_key
from gamcp.hub.worker import journal

GROUP = 48063
os.umask(0o077)
source = json.loads(Path("/broker/config.json").read_bytes())
key = private_key(source["receipt_private_key"]).public_key()
der = key.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
if hashlib.sha256(der).hexdigest() != os.environ["EXPECTED_SPKI_SHA256"]:
    raise SystemExit("Broker key differs from the operator pin")
config = {
    "origin": "https://gamcp-approvals.darulghufran.org",
    "executor_token": source["executor_token"],
    "owner_subject": actor_id(source["owner_subject"]),
    "trusted_keys": {
        source["kid"]: key.public_bytes(
            Encoding.PEM, PublicFormat.SubjectPublicKeyInfo
        ).decode()
    },
}
for name in ("trust", "state", "backup", "oauth"):
    if any(Path("/" + name).iterdir()):
        raise SystemExit("Only initialize fresh volumes")
os.chown("/trust", 0, GROUP)
os.chmod("/trust", 0o750)
with Path("/trust/workday.json").open("x") as out:
    json.dump(config, out)
    os.fchown(out.fileno(), 0, GROUP)
    os.fchmod(out.fileno(), 0o440)
os.chown("/oauth", 0, GROUP)
os.chmod("/oauth", 0o750)
os.chown("/state", GROUP, GROUP)
os.chmod("/state", 0o700)
Path("/state/gam").mkdir()
os.chown("/state/gam", GROUP, GROUP)
os.chmod("/backup", 0o700)
ledger = Path("/state/approvals.sqlite3")
journal(ledger)
with (
    sqlite3.connect(ledger) as db,
    sqlite3.connect("/backup/initial.sqlite3") as backup,
):
    db.backup(backup)
    if backup.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise SystemExit("Initial backup failed")
os.chown(ledger, GROUP, GROUP)
print("Trust pinned, empty journal initialized and backup checked")
