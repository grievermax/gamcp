"""Exercise both terminal boundaries with a synthetic UUID and stub transports."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

LAUNCHER = Path(__file__).resolve().parents[1] / "deploy" / "pickup"


@unittest.skipUnless(hasattr(os, "openpty"), "Needs a POSIX pseudo-terminal")
class PickupLauncherTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.bin = Path(directory.name)
        self.calls = self.bin / "calls"
        self.proposal = str(uuid4())
        self.url = "gamcp-pickup://collect/" + self.proposal
        self.env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "CALLS": str(self.calls),
            "SERVER": str(LAUNCHER / "forced-command"),
            "IMAGE": "sha256:17e07ef3a2aa99f1d3b2354f3c5e3c990af71561ebfd16211b3607ea5225badd",
        }
        self.stub(
            "ssh",
            """
echo "$@" >> "$CALLS"
SSH_ORIGINAL_COMMAND=$3 exec "$SERVER"
""",
        )
        self.stub(
            "docker",
            """
if [ "$1" = image ]; then echo "$IMAGE"; else echo "$@" >> "$CALLS"; fi
""",
        )

    def stub(self, name, script):
        path = self.bin / name
        path.write_text("#!/bin/sh\nset -eu\n" + script)
        path.chmod(0o700)

    def terminal(self, *args, answer=b"y\n\n"):
        master, slave = os.openpty()
        try:
            os.write(master, answer)
            return subprocess.run(
                args,
                check=False,
                env=self.env,
                stdin=slave,
                stdout=slave,
                stderr=slave,
                timeout=5,
            ).returncode
        finally:
            os.close(master)
            os.close(slave)

    def test_only_confirmed_uuid_reaches_offline_pickup(self):
        client = LAUNCHER / "collect"
        self.assertEqual(self.terminal(client, self.url, answer=b"n\n"), 0)
        for url in (self.url + ";id", self.url + "?other", "https://example.invalid"):
            self.assertEqual(self.terminal(client, url), 2)
        self.env["SSH_ORIGINAL_COMMAND"] = self.proposal + " report"
        self.assertEqual(self.terminal(LAUNCHER / "forced-command"), 2)
        self.assertFalse(self.calls.exists())
        self.assertEqual(self.terminal(client, self.url), 0)
        self.assertEqual(
            self.calls.read_text().splitlines(),
            [
                f"-tt gamcp-pickup {self.proposal}",
                "compose -f deploy/pilot/onboarding.yaml run --rm --no-deps custody pickup "
                + self.proposal,
            ],
        )

    def test_unattended_or_changed_image_stops(self):
        client = LAUNCHER / "collect"
        result = subprocess.run(
            [client, self.url],
            check=False,
            env=self.env,
            input=b"y\n\n",
            capture_output=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.calls.exists())
        self.env["IMAGE"] = "wrong"
        self.assertEqual(self.terminal(client, self.url), 1)
        self.assertNotIn("compose", self.calls.read_text())
