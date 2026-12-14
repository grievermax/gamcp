"""Network-disabled custody process. Only an encrypted display frame leaves it."""

import base64
import json
import os
import socketserver
from pathlib import Path
from uuid import UUID

from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import load_der_public_key

from gamcp.approval import STATE_DIR
from gamcp.hub.security import protected_config
from gamcp.hub.worker import _consume_pickup, wrap_display


def reveal(frame, ledger, config):
    request = json.loads(frame)
    proposal = str(UUID(request["id"]))
    if request["id"] != proposal or set(request) != {"id", "key"}:
        raise ValueError("Invalid request")
    key = load_der_public_key(base64.b64decode(request["key"], validate=True))
    if (
        not isinstance(key, rsa.RSAPublicKey)
        or key.key_size != 2048
        or key.public_numbers().e != 65537
    ):
        raise ValueError("Invalid key")
    if proposal == str(UUID(int=0)):
        return wrap_display(b"Browser pickup works", key, proposal)
    return _consume_pickup(ledger, proposal, config, browser_key=key)


class Handler(socketserver.StreamRequestHandler):
    timeout = 5

    def handle(self):
        try:
            frame = self.rfile.readline(2049)
            if not frame.endswith(b"\n") or len(frame) > 2048:
                return
            result = reveal(frame, self.server.ledger, self.server.config)
            self.wfile.write(result)
        except Exception:  # noqa: BLE001
            # Never log request data, credential errors or failed sends.
            return


if __name__ == "__main__":
    os.umask(0o007)
    path = Path("/ipc/pickup.sock")
    path.unlink(missing_ok=True)
    with socketserver.UnixStreamServer(str(path), Handler) as server:
        server.config = protected_config("/etc/gamcp-pickup/key.json", root=True)
        server.ledger = STATE_DIR / "approvals.sqlite3"
        server.serve_forever()
