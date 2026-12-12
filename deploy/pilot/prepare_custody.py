"""Offline initializer. No broker, Google profiles or network access required."""

import json
import os
from pathlib import Path

from cryptography.fernet import Fernet

os.umask(0o077)
for path in (Path("/key"), Path("/users")):
    if any(path.iterdir()):
        raise SystemExit("Refusing to replace custody or credential state")
for path in ("/key", "/users"):
    os.chown(path, 0, 48063)
    os.chmod(path, 0o750)
with Path("/key/key.json").open("x") as stream:
    json.dump({"pickup_key": Fernet.generate_key().decode()}, stream)
    stream.flush()
    os.fchown(stream.fileno(), 0, 48063)
    os.fchmod(stream.fileno(), 0o440)
    os.fsync(stream.fileno())
