"""Dedicated operator MCP. Never register this tool on the producer."""

import argparse
import os
import sqlite3
from pathlib import Path
from threading import Lock
from typing import Any

import anyio
import uvicorn
from cryptography.fernet import Fernet
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from gamcp.access import CloudflareAccess
from gamcp.approval import validate_proposal
from gamcp.changes import ID
from gamcp.google_api import WRITE_SCOPES
from gamcp.hub.client import Client
from gamcp.hub.protocol import TENANT, BatchTarget, execution_order
from gamcp.hub.security import protected_config
from gamcp.hub.worker import CONFIG, execute_claim, inspect_claim

from .onboarding import (
    KEY,
    LEDGER,
    MEMBERS,
    SCOPES,
    USER_SCOPES,
    USERS,
    check_ledger,
    check_user,
    preflight,
    profile,
    validate_onboarding,
)


def verify_step(claim, target, config, index):
    proposal, attempt, signed = inspect_claim(claim, config)
    if (
        signed["request_id"] != str(target.request_id)
        or signed["manifest_sha256"] != target.manifest_sha256
        or set(signed["selected_item_ids"]) != set(target.selected_item_ids)
    ):
        raise ValueError("Unexpected approved batch")
    manifest = claim["manifest"]["items"]
    proposals = [validate_proposal(i["approval_json"].encode()) for i in manifest]
    items = {str(p.proposal_id): (p, item) for p, item in zip(proposals, manifest)}
    order = execution_order(
        {key: pair[1]["depends_on"] for key, pair in items.items()},
        target.selected_item_ids,
    )
    if str(proposal.proposal_id) != order[index]:
        raise ValueError("Unexpected batch order")
    return attempt, order, [items[key] for key in order]


def check_capabilities(plan, ledger, users, members, full):
    proposals, items = zip(*plan)
    if full is None:
        validate_onboarding(
            items, proposals, proposals[0].change.values.get("primaryEmail", "")
        )
        if users is None or (len(plan) > 1 and members is None):
            raise ValueError("Missing profile")
    with sqlite3.connect(f"file:{ledger}?mode=ro", uri=True) as db:
        for proposal in proposals:
            if db.execute(
                "SELECT 1 FROM approvals WHERE id=?", (str(proposal.proposal_id),)
            ).fetchone():
                raise ValueError("Previously reserved proposal")
    for api in (
        [full] if full is not None else [users] + ([members] if len(plan) > 1 else [])
    ):
        if (
            api.request("GET", "directory/v1/customers/my_customer").get(
                "customerDomain"
            )
            != TENANT
        ):
            raise ValueError("Wrong tenant")


def preflight_step(change, created, users, members, full):
    api = (
        full if full is not None else (users if change.resource == "user" else members)
    )
    if (change.resource, change.operation) == ("user", "create"):
        check_user(api, change.values["primaryEmail"], internal_only=full is None)
    if (change.resource, change.operation) == ("member", "create"):
        email = change.values["email"]
        if email.casefold() in created:
            user_id = created[email.casefold()]
            if not isinstance(user_id, str) or not ID.fullmatch(user_id):
                raise ValueError("Missing stable user ID")
            check_user(
                full if full is not None else users,
                email,
                user_id,
                internal_only=full is None,
            )
        # A pre-existing direct or inherited grant must stop a new addition.
        preflight(api, change.parent, email, internal_only=full is None)
    return api


def activate(target, client, config, ledger, *, users=None, members=None, full=None):
    result = {
        "request_id": str(target.request_id),
        "status": "stopped",
        "stage": "ledger",
        "items": [],
        "completed": [],
        "remaining": list(target.selected_item_ids),
    }
    attempts = []
    created = {}
    try:
        check_ledger(ledger)
        # One reservation per selected item. No follow-up claim on failure,
        # duplicate activation, lease conflict or unconfirmed result.
        for index in range(len(target.selected_item_ids)):
            result["stage"] = "claim"
            claim = client.post(
                "/claims/batch",
                {
                    **target.model_dump(mode="json"),
                    "completed_attempt_ids": attempts,
                },
            )["claim"]
            if claim is None:
                result["status"] = "not_claimed" if index == 0 else "stopped"
                return result
            result["stage"] = "verification"
            attempt, order, plan = verify_step(claim, target, config, index)
            result["remaining"] = order[index:]
            item = {
                "proposal_id": order[index],
                "attempt_id": attempt,
                "status": "not_started",
            }
            result["items"].append(item)
            if not index:
                result["stage"] = "capability_check"
                check_capabilities(plan, ledger, users, members, full)
            result["stage"] = "preflight"
            api = preflight_step(plan[index][0].change, created, users, members, full)
            result["stage"] = "execution_or_reporting"
            item["status"] = "uncertain"
            outcome = execute_claim(
                claim, config, client, api, ledger, created_user_ids=created
            )
            item["status"] = outcome["status"]
            if item["status"] != "succeeded":
                result["status"] = item["status"]
                return result
            result["completed"].append(order[index])
            result["remaining"] = order[index + 1 :]
            attempts.append(attempt)
    except Exception:  # noqa: BLE001 - preserve safe progress, suppress provider and credential errors
        if result["items"] and result["items"][-1]["status"] == "uncertain":
            result["status"] = "uncertain"
        return result
    result["stage"] = "complete"
    result["status"] = "succeeded"
    return result


def run_on_host(target):
    config = protected_config(CONFIG, root=True)
    config["pickup_key"] = protected_config(KEY, root=True)["pickup_key"]
    Fernet(config["pickup_key"])
    mode = os.environ.get("ACTIVATION_PROFILE", "onboarding")
    if mode == "full":
        profiles = {"full": profile(Path("/profiles/full"), WRITE_SCOPES)}
    elif mode == "onboarding":
        profiles = {
            "users": profile(USERS, USER_SCOPES),
            "members": profile(MEMBERS, SCOPES),
        }
    else:
        raise ValueError("Unrecognized profile mode")
    return activate(
        target,
        Client(config["origin"], config["executor_token"]),
        config,
        LEDGER,
        **profiles,
    )


def build_server(run=run_on_host, *, public_host=None):
    security = None
    if public_host is not None:
        if not public_host or "*" in public_host:
            raise ValueError("An exact activation hostname is required")
        security = TransportSecuritySettings(
            allowed_hosts=[public_host],
            allowed_origins=[f"https://{public_host}", "https://chatgpt.com"],
        )
    server = FastMCP(
        "Ghufran directory executor",
        stateless_http=True,
        json_response=True,
        transport_security=security,
        log_level="WARNING",
    )
    busy = Lock()

    @server.tool(
        annotations={
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": True,
        }
    )
    async def execute_directory_batch(target: BatchTarget) -> dict[str, Any]:
        """Execute the exact approved subset of ONE Workday directory request.
        Obtain separate operator consent for the entire batch, including deletions.
        Pin request_id, manifest_sha256 and the full approved selected_item_ids.
        Verify results independently. Never poll or retry automatically. Reconcile
        any interruption by the original request and attempt IDs.
        """
        if not busy.acquire(blocking=False):
            raise ToolError(
                "Executor busy. Check the original request before proceeding."
            )
        try:
            return await anyio.to_thread.run_sync(run, target)
        except Exception:  # noqa: BLE001 - keep privileged exceptions out of MCP responses
            # Even a lost result acknowledgement can follow a successful write.
            raise ToolError(
                "Stopped. Check the original request, attempt and host journal. "
                "Do not repeat the operation."
            ) from None
        finally:
            busy.release()

    return server


def http_app():
    server = build_server(public_host=os.environ["ACTIVATION_HOST"])
    return CloudflareAccess(
        server.streamable_http_app(),
        issuer=os.environ["ACTIVATION_ISSUER"],
        audience=os.environ["ACTIVATION_AUDIENCE"],
        email=os.environ["ACTIVATION_OPERATOR_EMAIL"],
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--transport", choices=["stdio", "streamable-http"], required=True
    )
    args = parser.parse_args()
    os.umask(0o077)
    if args.transport == "stdio":
        build_server().run(transport="stdio")
        return
    uvicorn.run(
        http_app(),
        host="0.0.0.0",
        port=8768,
        proxy_headers=False,
        access_log=False,
        lifespan="on",
        limit_concurrency=8,
    )


if __name__ == "__main__":
    main()
