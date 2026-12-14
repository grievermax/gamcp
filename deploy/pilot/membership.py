"""One explicitly targeted membership addition using the existing Workday verifier and journal."""

import argparse
import json
import os
import sqlite3
from uuid import UUID

import httpx
import jwt
from mcp.server.fastmcp.exceptions import ToolError

from gamcp.approval import STATE_DIR
from gamcp.google_api import AUTH, AdminAPI, segment
from gamcp.hub.client import Client
from gamcp.hub.protocol import TENANT
from gamcp.hub.security import actor_id, protected_config, public_key
from gamcp.hub.worker import CONFIG, execute_claim, inspect_claim

SCOPES = frozenset(
    {
        AUTH + "admin.directory.customer.readonly",
        AUTH + "admin.directory.group.member",
    }
)
LEDGER = STATE_DIR / "approvals.sqlite3"


def validate_target(claim, config, request_id, manifest_hash, group_id, email):
    proposal, _, receipt = inspect_claim(claim, config)
    change = proposal.change
    if (
        receipt["request_id"] != str(request_id)
        or receipt["manifest_sha256"] != manifest_hash
        or len(claim["manifest"]["items"]) != 1
        or receipt["selected_item_ids"] != [str(proposal.proposal_id)]
        or (change.resource, change.operation) != ("member", "create")
        or change.parent != group_id
        or change.values != {"email": email, "role": "MEMBER"}
        or not email.endswith("@" + TENANT)
    ):
        raise ValueError("Claim does not match the authorized pilot")


class CheckFailed(ValueError):
    """Only fixed local reason codes may cross the executor boundary."""


def preflight(api, group_id, email, *, internal_only=True):
    if internal_only and not email.endswith("@" + TENANT):
        raise ValueError("Expected a local member")
    customer = api.request("GET", "directory/v1/customers/my_customer")
    if customer.get("customerDomain") != TENANT:
        raise CheckFailed("tenant_mismatch")
    membership = api.request(
        "GET", f"directory/v1/groups/{segment(group_id)}/hasMember/{segment(email)}"
    )
    if membership.get("isMember") is True:
        raise CheckFailed("membership_exists")
    if membership.get("isMember") is not False:
        raise CheckFailed("membership_inconclusive")


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="operation", required=True)
    commands.add_parser("inspect")
    check = commands.add_parser("preflight")
    execute = commands.add_parser("execute-approved-member")
    for command in (check, execute):
        command.add_argument("group_id")
        command.add_argument("email")
    execute.add_argument("request_id", type=UUID)
    execute.add_argument("manifest_hash")
    args = parser.parse_args()
    os.umask(0o077)
    config = protected_config(CONFIG, root=True)
    actor_id(config["owner_subject"])
    if not config["trusted_keys"]:
        raise ValueError("Missing receipt trust")
    for pem in config["trusted_keys"].values():
        public_key(pem)
    client = Client(config["origin"], config["executor_token"])
    with sqlite3.connect(f"file:{LEDGER}?mode=ro", uri=True) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Journal integrity check failed")
        db.execute("SELECT id, outcome FROM approvals LIMIT 0")
        db.execute("SELECT id, reported FROM workday_attempts LIMIT 0")
    api = AdminAPI(STATE_DIR / "gam", SCOPES)
    if args.operation == "inspect":
        print(
            "Local trust and journal verified. OAuth profile present:",
            api.profile.is_file(),
        )
        return
    preflight(api, args.group_id, args.email)
    print("Tenant verified and membership absent")
    if args.operation == "preflight":
        return
    claim = client.post("/claims", {})["claim"]
    if not claim:
        raise ValueError("No eligible approval")
    validate_target(
        claim, config, args.request_id, args.manifest_hash, args.group_id, args.email
    )
    print(json.dumps(execute_claim(claim, config, client, api, LEDGER)))


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError,
        TypeError,
        KeyError,
        OSError,
        sqlite3.Error,
        ToolError,
        httpx.HTTPError,
        jwt.PyJWTError,
    ):
        raise SystemExit(
            "Pilot stopped. Check the original request and journal before any retry."
        ) from None
