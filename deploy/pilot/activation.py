"""Dedicated operator MCP. Never register this tool on the producer."""

import argparse
import os
import sqlite3
import time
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
from gamcp.hub.protocol import TENANT, BatchTarget, execution_order, now
from gamcp.hub.security import protected_config
from gamcp.hub.worker import CONFIG, execute_claim, inspect_claim

from .membership import CheckFailed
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
    validate_memberships,
    validate_onboarding,
)

PROPAGATION_SECONDS = 10

# Never store exception text, caller inputs, Google responses or credentials.
CHECK_CODES = frozenset(
    {
        "unsupported_batch",
        "missing_profile",
        "duplicate_proposal",
        "tenant_mismatch",
        "user_exists",
        "user_not_found",
        "user_identity_mismatch",
        "user_inactive_or_privileged",
        "user_read_failed",
        "missing_created_user_id",
        "membership_exists",
        "membership_inconclusive",
        "membership_read_failed",
        "proposal_expired",
    }
)
STAGE_CODES = {
    "configuration": "configuration_invalid",
    "ledger": "ledger_unavailable",
    "claim": "claim_failed",
    "verification": "verification_failed",
    "capability_check": "capability_check_failed",
    "propagation": "propagation_interrupted",
    "preflight": "preflight_failed",
    "execution_or_reporting": "execution_or_reporting_unconfirmed",
}


def initial_result(target):
    return {
        "request_id": str(target.request_id),
        "status": "stopped",
        "stage": "configuration",
        "items": [],
        "completed": [],
        "remaining": list(target.selected_item_ids),
    }


def stopped(result, ledger, reason, item=None):
    result["reason_code"] = reason
    if item:
        item["reason_code"] = reason
    if result["stage"] == "ledger":
        result["diagnostic_recorded"] = False
        return result
    try:
        if result["stage"] == "configuration":
            check_ledger(ledger)
        # Never create a new ledger during diagnostics or recreate a lost one.
        with sqlite3.connect(f"file:{ledger}?mode=rw", uri=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS batch_failures (
                at TEXT NOT NULL, request_id TEXT NOT NULL, attempt_id TEXT,
                proposal_id TEXT, status TEXT NOT NULL, stage TEXT NOT NULL,
                reason_code TEXT NOT NULL)""")
            db.execute(
                "INSERT INTO batch_failures VALUES(?,?,?,?,?,?,?)",
                (
                    now().isoformat(),
                    result["request_id"],
                    item and item["attempt_id"],
                    item and item["proposal_id"],
                    result["status"],
                    result["stage"],
                    reason,
                ),
            )
    except (OSError, sqlite3.Error, ValueError):
        result["diagnostic_recorded"] = False
    else:
        result["diagnostic_recorded"] = True
    return result


def wait_for_creation(change, created, waited, expires_at, sleep):
    if (change.resource, change.operation) != ("member", "create"):
        return
    email = change.values["email"].casefold()
    if email not in created or email in waited:
        return
    if now().timestamp() + PROPAGATION_SECONDS >= expires_at:
        raise CheckFailed("proposal_expired")
    sleep(PROPAGATION_SECONDS)
    if now().timestamp() >= expires_at:
        raise CheckFailed("proposal_expired")
    waited.add(email)


def verified_user(api, email, user_id=None, *, existing=False, internal_only=True):
    try:
        return check_user(
            api, email, user_id, existing=existing, internal_only=internal_only
        )
    except ToolError:
        raise CheckFailed("user_read_failed") from None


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
    return attempt, order, [items[key] for key in order], signed["exp"]


def check_capabilities(plan, ledger, users, members, full):
    proposals, items = zip(*plan)
    recovery_email = None
    if full is None:
        first = proposals[0].change
        if first.resource == "member":
            recovery_email = first.values.get("email", "")
            validate_memberships(items, proposals, recovery_email, [])
        else:
            try:
                validate_onboarding(
                    items, proposals, first.values.get("primaryEmail", "")
                )
            except ValueError:
                raise CheckFailed("unsupported_batch") from None
        if users is None or ((recovery_email or len(plan) > 1) and members is None):
            raise CheckFailed("missing_profile")
    with sqlite3.connect(f"file:{ledger}?mode=ro", uri=True) as db:
        for proposal in proposals:
            if db.execute(
                "SELECT 1 FROM approvals WHERE id=?", (str(proposal.proposal_id),)
            ).fetchone():
                raise CheckFailed("duplicate_proposal")
    for api in (
        [full]
        if full is not None
        else [users] + ([members] if recovery_email or len(plan) > 1 else [])
    ):
        if (
            api.request("GET", "directory/v1/customers/my_customer").get(
                "customerDomain"
            )
            != TENANT
        ):
            raise CheckFailed("tenant_mismatch")
    if recovery_email:
        return verified_user(users, recovery_email, existing=True)


def preflight_step(change, created, users, members, full, recovery_id):
    api = (
        full if full is not None else (users if change.resource == "user" else members)
    )
    if (change.resource, change.operation) == ("user", "create"):
        verified_user(api, change.values["primaryEmail"], internal_only=full is None)
    if (change.resource, change.operation) == ("member", "create"):
        email = change.values["email"]
        if recovery_id:
            verified_user(users, email, recovery_id)
        elif email.casefold() in created:
            user_id = created[email.casefold()]
            if not isinstance(user_id, str) or not ID.fullmatch(user_id):
                raise CheckFailed("missing_created_user_id")
            verified_user(
                full if full is not None else users,
                email,
                user_id,
                internal_only=full is None,
            )
        # A pre-existing direct or inherited grant must stop a new addition.
        try:
            preflight(api, change.parent, email, internal_only=full is None)
        except ToolError:
            raise CheckFailed("membership_read_failed") from None
    return api


def activate(
    target,
    client,
    config,
    ledger,
    *,
    users=None,
    members=None,
    full=None,
    sleep=time.sleep,
):
    result = initial_result(target)
    result["stage"] = "ledger"
    attempts = []
    created = {}
    waited = set()
    item = None
    try:
        check_ledger(ledger)
        # One reservation per selected item. No follow-up claim on failure,
        # duplicate activation, lease conflict or unconfirmed result.
        for index in range(len(target.selected_item_ids)):
            item = None
            result["stage"] = "claim"
            claim = client.post(
                "/claims/batch",
                {
                    **target.model_dump(mode="json"),
                    **(
                        {"authorization_id": config["active_grant"]["authorization_id"]}
                        if "active_grant" in config
                        else {}
                    ),
                    "completed_attempt_ids": attempts,
                },
            )["claim"]
            if claim is None:
                result["status"] = "not_claimed" if index == 0 else "stopped"
                return stopped(result, ledger, "claim_unavailable")
            result["stage"] = "verification"
            attempt, order, plan, expires_at = verify_step(claim, target, config, index)
            result["remaining"] = order[index:]
            item = {
                "proposal_id": order[index],
                "attempt_id": attempt,
                "status": "not_started",
            }
            result["items"].append(item)
            if not index:
                result["stage"] = "capability_check"
                recovery_id = check_capabilities(plan, ledger, users, members, full)
            result["stage"] = "preflight"
            api = preflight_step(
                plan[index][0].change, created, users, members, full, recovery_id
            )
            result["stage"] = "execution_or_reporting"
            item["status"] = "uncertain"
            outcome = execute_claim(
                claim, config, client, api, ledger, created_user_ids=created
            )
            item["status"] = outcome["status"]
            if item["status"] != "succeeded":
                result["status"] = item["status"]
                reason = (
                    "write_failed"
                    if item["status"] == "failed"
                    else "provider_unconfirmed"
                )
                return stopped(result, ledger, reason, item)
            result["completed"].append(order[index])
            result["remaining"] = order[index + 1 :]
            attempts.append(attempt)
            if result["remaining"]:
                item = None
                result["stage"] = "propagation"
                wait_for_creation(
                    plan[index + 1][0].change, created, waited, expires_at, sleep
                )
    except CheckFailed as exc:
        reason = str(exc)
        return stopped(
            result,
            ledger,
            reason if reason in CHECK_CODES else STAGE_CODES[result["stage"]],
            item,
        )
    except Exception:  # noqa: BLE001 - preserve safe progress, suppress provider and credential errors
        if result["items"] and result["items"][-1]["status"] == "uncertain":
            result["status"] = "uncertain"
        return stopped(result, ledger, STAGE_CODES[result["stage"]], item)
    result["stage"] = "complete"
    result["status"] = "succeeded"
    return result


def run_on_host(target):
    try:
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
        client = Client(config["origin"], config["executor_token"])
    except Exception:  # noqa: BLE001 - suppress credential errors
        return stopped(initial_result(target), LEDGER, "configuration_invalid")
    return activate(
        target,
        client,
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
