"""Pin the Workday-verified subject in the isolated broker configuration on this host."""

import json
import os
import tempfile
from pathlib import Path

from gamcp.hub.security import actor_id, protected_config

path = Path.home() / ".config/gamcp-isolated/broker/config.json"
config = protected_config(path)
if set(config) != {"owner_subject", "database", "bff_token", "bff_signing_key"}:
    raise SystemExit("Expected the isolated BFF configuration")
subject = actor_id(input("Verified Workday owner subject: "))
if config["owner_subject"] not in (None, subject):
    raise SystemExit("A different owner is already enrolled")
config["owner_subject"] = subject
with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as pending:
    json.dump(config, pending)
    pending.flush()
    os.fsync(pending.fileno())
os.replace(pending.name, path)
print("Isolated enrollment saved. Restart the isolated broker to load it.")
