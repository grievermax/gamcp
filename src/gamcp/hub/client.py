"""Scoped, fixed-origin client shared by producer and executor."""

import json
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from mcp.server.fastmcp.exceptions import ToolError

from gamcp.access import actor
from gamcp.approval import validate_proposal

from .protocol import MAX_BYTES, PREFIX, Artifact, Submission, canonical, digest
from .security import protected_config


class Client:
    def __init__(self, origin, token, *, version="v1"):
        url = urlsplit(origin)
        if (
            version not in {"v1", "v2"}
            or url.scheme != "https"
            or not url.hostname
            or url.username
            or url.password
            or origin != "https://" + url.netloc
            or len(token) < 32
        ):
            raise ValueError("Expected an HTTPS approval origin and scoped token")
        self.prefix = PREFIX if version == "v1" else "/api/approvals/v2"
        self.origin = origin
        self.token = token

    def post(self, path, data):
        return self.request("POST", path, data)

    def request(self, method, path, data=None):
        with httpx.stream(
            method,
            self.origin + self.prefix + path,
            json=data,
            timeout=20,
            headers={"Authorization": "Bearer " + self.token},
            follow_redirects=False,
            trust_env=False,
        ) as response:
            if response.status_code != 200:
                raise ToolError(
                    f"Approval service returned HTTP {response.status_code}. Check the original request or attempt."
                )
            raw = bytearray()
            for chunk in response.iter_bytes():
                if len(raw) + len(chunk) > MAX_BYTES:
                    raise ToolError("Oversized approval response")
                raw.extend(chunk)
            return json.loads(raw)


def register(server, config_path):
    config = protected_config(config_path)
    client = Client(
        config["origin"],
        config["producer_token"],
        version=config.get("api_version", "v1"),
    )

    @server.tool(
        annotations={
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        }
    )
    def submit_directory_approval(
        request_id: UUID, reason: str, items: list[Artifact]
    ) -> dict:
        """Submit exact prepare_directory_change approval_json strings for Workday review.
        Use proposal UUIDs for depends_on. Preserve request_id and all inputs on retry.
        For a new user's membership, include its create-user proposal UUID as a dependency.
        """
        submission = Submission(id=request_id, reason=reason, items=items)
        for item in items:
            if (
                validate_proposal(item.approval_json.encode()).requested_by
                != actor.get()
            ):
                raise ToolError(
                    "Proposal requester does not match the connected requester"
                )
        wire = submission.model_dump(mode="json")
        if len(canonical(wire)) > 220_000:
            raise ToolError("Submission exceeds the size limit")
        result = client.post("/submissions", wire)["request"]
        if (
            result["id"] != str(request_id)
            or result["revision"] != 1
            or result["manifest_sha256"] != digest(canonical(wire))
        ):
            raise ToolError("Unconfirmed submission response")
        return {
            k: result[k]
            for k in (
                "id",
                "manifest_sha256",
                "revision",
                "expires_at",
                "decision",
                "execution_status",
            )
        }

    @server.tool(
        annotations={
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        }
    )
    def get_directory_approval(request_id: UUID) -> dict:
        """Read the original Workday submission after a timeout or to check its status."""
        return client.request("GET", "/submissions/" + str(request_id))["request"]
