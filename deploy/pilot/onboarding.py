"""Manual single-item execution of a pinned, single-person Workday onboarding request."""

import argparse
import json
import os
import sqlite3
from pathlib import Path
from uuid import UUID

from cryptography.fernet import Fernet

from gamcp.approval import validate_proposal
from gamcp.changes import ID
from gamcp.google_api import AdminAPI, GoogleRejected, segment
from gamcp.hub.client import Client
from gamcp.hub.protocol import TENANT
from gamcp.hub.security import protected_config
from gamcp.hub.worker import (
    CONFIG,
    confirm_handoff,
    execute_claim,
    flush,
    inspect_claim,
    pickup,
    reconcile,
)

from .import_profile import USER_SCOPES
from .membership import LEDGER, SCOPES, CheckFailed, preflight

KEY = "/etc/gamcp-pickup/key.json"
USERS = Path("/profiles/users")
MEMBERS = Path("/profiles/members")


def check_batch(claim, config, request_id, digest, item_id, email):
    selected, _, receipt = inspect_claim(claim, config)
    items = claim["manifest"]["items"]
    if (
        receipt["request_id"] != str(request_id)
        or receipt["manifest_sha256"] != digest
        or str(selected.proposal_id) != str(item_id)
        or not 1 <= len(items) <= 4
        or not email.endswith("@" + TENANT)
    ):
        raise ValueError("Unexpected request, digest or target")
    proposals = [validate_proposal(i["approval_json"].encode()) for i in items]
    if set(receipt["selected_item_ids"]) != {str(p.proposal_id) for p in proposals}:
        raise ValueError("Expected full approval")
    validate_onboarding(items, proposals, email)
    return selected.change


def validate_onboarding(items, proposals, email):
    if not 1 <= len(items) <= 4 or not email.endswith("@" + TENANT):
        raise ValueError("Expected one internal user")
    first = proposals[0]
    creation = first.change
    if (
        (creation.resource, creation.operation) != ("user", "create")
        or creation.values.get("primaryEmail") != email
        or creation.values.get("orgUnitPath") != "/"
        or set(creation.values)
        != {"primaryEmail", "givenName", "familyName", "orgUnitPath"}
        or items[0]["depends_on"]
    ):
        raise ValueError("Expected full approval of one new internal user")
    validate_memberships(items[1:], proposals[1:], email, [str(first.proposal_id)])


def validate_memberships(items, proposals, email, dependencies):
    if len(items) > 3 or not email.endswith("@" + TENANT):
        raise CheckFailed("unsupported_batch")
    seen = set()
    for item, proposal in zip(items, proposals):
        change = proposal.change
        if (
            (change.resource, change.operation) != ("member", "create")
            or change.values != {"email": email, "role": "MEMBER"}
            or change.parent in seen
            or item["depends_on"] != dependencies
        ):
            raise CheckFailed("unsupported_batch")
        seen.add(change.parent)


def check_user(api, email, user_id=None, *, internal_only=True, existing=False):
    if internal_only and not email.endswith("@" + TENANT):
        raise ValueError("Wrong user domain")
    if (
        api.request("GET", "directory/v1/customers/my_customer").get("customerDomain")
        != TENANT
    ):
        raise CheckFailed("tenant_mismatch")
    try:
        user = api.request(
            "GET",
            "directory/v1/users/" + segment(email),
            query={
                "fields": "id,primaryEmail,suspended,archived,isAdmin,isDelegatedAdmin"
            },
        )
    except GoogleRejected as exc:
        if str(exc) == "Google Admin SDK rejected the request with HTTP 404":
            if user_id is None and not existing:
                return
            raise CheckFailed("user_not_found") from None
        raise
    if user_id is None and not existing:
        raise CheckFailed("user_exists")
    current_id = user.get("id")
    if (
        not isinstance(current_id, str)
        or not ID.fullmatch(current_id)
        or (user_id is not None and current_id != user_id)
        or user.get("primaryEmail") != email
    ):
        raise CheckFailed("user_identity_mismatch")
    if any(
        user.get(field) is not False
        for field in ("suspended", "archived", "isAdmin", "isDelegatedAdmin")
    ):
        raise CheckFailed("user_inactive_or_privileged")
    return current_id


def profile(path, scopes):
    data = protected_config(path / "oauth2.txt", root=True)
    if set(data["scopes"]) != scopes:
        raise ValueError("Unexpected scope set")
    return AdminAPI(path, scopes)


def run_one(args, client, config, users, members, ledger):
    if bool(args.user_id) != bool(args.group_id):
        raise ValueError("Specify both IDs for membership")
    check_user(users, args.email, args.user_id)
    if args.group_id:
        preflight(members, args.group_id, args.email)
    if args.operation == "preflight":
        return {"status": "read_only_checks_passed"}
    claim = client.post("/claims", {})["claim"]
    if not claim:
        raise ValueError("No eligible claim")
    change = check_batch(
        claim, config, args.request_id, args.digest, args.proposal_id, args.email
    )
    if change.parent != args.group_id or (change.resource == "member") != bool(
        args.group_id
    ):
        raise ValueError("Unexpected execution step")
    return execute_claim(
        claim, config, client, members if args.group_id else users, ledger
    )


def check_ledger(path):
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Journal integrity failure")
        db.execute("SELECT id,outcome FROM approvals LIMIT 0")
        db.execute("SELECT proposal_id,status FROM password_pickup LIMIT 0")
        db.execute("SELECT id,reported FROM workday_attempts LIMIT 0")


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="operation", required=True)
    commands.add_parser("inspect")
    commands.add_parser("report")
    for action in ("pickup", "confirm-handoff"):
        commands.add_parser(action).add_argument("proposal_id", type=UUID)
    recovery = commands.add_parser("reconcile")
    recovery.add_argument("attempt", type=UUID)
    recovery.add_argument("outcome", choices=["succeeded", "failed"])
    recovery.add_argument("evidence")
    execute = commands.add_parser("execute-one")
    execute.add_argument("request_id", type=UUID)
    execute.add_argument("digest")
    execute.add_argument("proposal_id", type=UUID)
    for command in (execute, commands.add_parser("preflight")):
        command.add_argument("email")
        command.add_argument("--user-id")
        command.add_argument("--group-id")
    args = parser.parse_args()
    os.umask(0o077)
    check_ledger(LEDGER)
    if args.operation == "confirm-handoff":
        confirm_handoff(LEDGER, str(args.proposal_id))
        return
    custody = protected_config(KEY, root=True)
    Fernet(custody["pickup_key"])
    if args.operation == "pickup":
        pickup(LEDGER, str(args.proposal_id), custody)
        return
    config = protected_config(CONFIG, root=True)
    config["pickup_key"] = custody["pickup_key"]
    client = Client(config["origin"], config["executor_token"])
    if args.operation == "inspect":
        print(
            "Journal, pickup key and configuration present. Profiles installed:",
            (USERS / "oauth2.txt").is_file(),
            (MEMBERS / "oauth2.txt").is_file(),
        )
    elif args.operation == "report":
        flush(LEDGER, client)
    elif args.operation == "reconcile":
        print(
            json.dumps(
                reconcile(
                    LEDGER, client, str(args.attempt), args.outcome, args.evidence
                )
            )
        )
    else:
        users = profile(USERS, USER_SCOPES)
        members = profile(MEMBERS, SCOPES) if args.group_id else None
        print(json.dumps(run_one(args, client, config, users, members, LEDGER)))


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001 - keep provider and credential errors out of logs
        raise SystemExit(
            "Stopped. Inspect the original request, attempt and journal before any retry."
        ) from None
