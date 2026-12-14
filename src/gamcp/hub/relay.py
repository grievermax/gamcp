"""Opt-in delegation from the authenticated HTTP connector to its private executor."""

from typing import Any

import httpx
from mcp.server.fastmcp import Context
from mcp.server.fastmcp.exceptions import ToolError

from gamcp.access import actor

from .protocol import BatchTarget


def register(server, host, operator):
    if not host or "@" not in operator:
        raise ValueError("Batch delegation requires an HTTP host and operator")

    @server.tool(
        annotations={
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": True,
        }
    )
    async def execute_directory_batch(
        target: BatchTarget, ctx: Context
    ) -> dict[str, Any]:
        """Execute the exact approved selection of ONE Workday request on the host.
        Obtain explicit operator confirmation of the whole batch separately from Workday.
        Use the original request_id, manifest_sha256 and all approved selected_item_ids.
        Host permissions limit supported actions. Verify results. Never poll or retry.
        On interruption reconcile the original request and attempt IDs.
        """
        if actor.get() != operator.casefold():
            raise ToolError("The connected identity is not an enrolled operator.")
        try:
            # The executor independently authenticates the original assertion.
            # Never forward cookies, producer credentials or caller-selected URLs.
            assertion = ctx.request_context.request.headers["cf-access-jwt-assertion"]
            async with httpx.AsyncClient(
                trust_env=False,
                follow_redirects=False,
                timeout=httpx.Timeout(300, connect=5),
            ) as client:
                response = await client.post(
                    "http://directory-executor:8768/mcp",
                    headers={
                        "host": host,
                        "cf-access-jwt-assertion": assertion,
                        "accept": "application/json, text/event-stream",
                    },
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {
                            "name": "execute_directory_batch",
                            "arguments": {"target": target.model_dump(mode="json")},
                        },
                    },
                )
                response.raise_for_status()
                result = response.json()["result"]
                batch = result["structuredContent"]
                if result.get("isError") or batch["request_id"] != str(
                    target.request_id
                ):
                    raise ValueError("Unconfirmed execution response")
                return batch
        except Exception:  # noqa: BLE001 - never surface privileged transport errors
            raise ToolError(
                "Batch result unconfirmed. Check the original request and host journal. "
                "Do not repeat the operation."
            ) from None
