"""Single-attempt poller. Provider writes have no automatic retry path."""

import argparse
import json
import os
import secrets
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from uuid import UUID

import httpx
import jwt
from cryptography.fernet import Fernet, InvalidToken
from mcp.server.fastmcp.exceptions import ToolError

from gamcp.approval import STATE_DIR, check_google_policy, validate_proposal
from gamcp.changes import build_request
from gamcp.google_api import WRITE_SCOPES, AdminAPI, GoogleRejected

from .client import Client
from .protocol import Submission, canonical, digest, inspect_submission, now
from .security import protected_config, verify_receipt
from .store import transaction

CONFIG = "/etc/gamcp-admin/workday.json"


def inspect_claim(claim, config):
    if "active_grant" in config:
        from .dispatch import RECEIPT, verify

        signed = verify(claim["receipt"], config, RECEIPT)
    else:
        signed = verify_receipt(claim["receipt"], config)
    manifest = claim["manifest"]
    sub = Submission.model_validate(manifest)
    if (
        digest(canonical(manifest)) != signed["manifest_sha256"]
        or str(sub.id) != signed["request_id"]
    ):
        raise ValueError("Receipt does not match immutable manifest")
    projection, expiry = inspect_submission(sub)
    deps = {i["id"]: set(i["depends_on"]) for i in projection}
    selected = signed["selected_item_ids"]
    if (
        not isinstance(selected, list)
        or len(selected) != len(set(selected))
        or not set(selected) <= deps.keys()
        or any(not deps[k] <= set(selected) for k in selected)
        or signed["item_id"] not in selected
        or signed["exp"] > int(expiry.timestamp())
    ):
        raise ValueError("Invalid receipt selection or expiry")
    attempt = str(UUID(signed["attempt_id"]))
    index = next(i for i, it in enumerate(projection) if it["id"] == signed["item_id"])
    return validate_proposal(sub.items[index].approval_json.encode()), attempt, signed


def journal(path):
    with transaction(path) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS approvals (
            id TEXT PRIMARY KEY, requested_by TEXT NOT NULL, approved_by TEXT NOT NULL,
            proposal TEXT NOT NULL, approved_at TEXT NOT NULL, outcome TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS workday_attempts(
            id TEXT PRIMARY KEY, proposal_id TEXT NOT NULL, outcome TEXT NOT NULL, reported INTEGER DEFAULT 0)""")
        db.execute("""CREATE TABLE IF NOT EXISTS password_pickup(
            proposal_id TEXT PRIMARY KEY, ciphertext BLOB, status TEXT NOT NULL, expires_at TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS custody_outbox (
            proposal_id TEXT, status TEXT, reported INTEGER NOT NULL DEFAULT 0,
            UNIQUE(proposal_id,status))""")
        for operation in ("INSERT", "UPDATE OF status"):
            trigger = "custody_" + operation.split()[0].lower()
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS {trigger} AFTER {operation} ON password_pickup
                BEGIN INSERT OR IGNORE INTO custody_outbox(proposal_id,status) VALUES(NEW.proposal_id,NEW.status); END""")
        db.execute(
            "UPDATE password_pickup SET ciphertext=NULL,status='expired' WHERE ciphertext IS NOT NULL AND expires_at<=?",
            (now().isoformat(),),
        )


def report(client, attempt, outcome):
    confirmation = client.post("/attempts/" + attempt + "/result", {"status": outcome})
    if confirmation != {"attempt_id": attempt, "status": outcome}:
        raise ValueError("Unconfirmed result receipt")


def report_scope(db, client):
    # Existing untagged attempts belong to v1. Keep one UUID ledger for all paths.
    db.execute("""CREATE TABLE IF NOT EXISTS workday_routes(
        attempt TEXT PRIMARY KEY, registration TEXT NOT NULL)""")
    return getattr(client, "registration", "")


def tag_attempt(db, client, attempt):
    registration = report_scope(db, client)
    if registration:
        db.execute("INSERT INTO workday_routes VALUES(?,?)", (attempt, registration))


def flush(path, client):
    with transaction(path) as db:
        scope = report_scope(db, client)
        rows = db.execute(
            """SELECT id,outcome FROM workday_attempts LEFT JOIN workday_routes ON attempt=id
            WHERE reported=0 AND outcome!='started' AND COALESCE(registration,'')=?""",
            (scope,),
        ).fetchall()
    for row in rows:
        report(client, row["id"], row["outcome"])
        with transaction(path) as db:
            db.execute(
                "UPDATE workday_attempts SET reported=1 WHERE id=?", (row["id"],)
            )

    # Preserve pickup-before-handoff order across disconnected polls and lost acknowledgments.
    with transaction(path) as db:
        rows = db.execute(
            """WITH pending AS (SELECT o.rowid AS seq, o.status, (
            SELECT a.id FROM workday_attempts a WHERE a.proposal_id=o.proposal_id ORDER BY a.rowid LIMIT 1
        ) AS attempt FROM custody_outbox o WHERE o.reported=0)
        SELECT seq AS rowid,status,attempt FROM pending LEFT JOIN workday_routes USING(attempt)
        WHERE COALESCE(registration,'')=? ORDER BY seq""",
            (scope,),
        ).fetchall()
    for row in rows:
        receipt = client.post(
            "/attempts/" + row["attempt"] + "/custody", {"status": row["status"]}
        )
        if receipt != {"attempt_id": row["attempt"], "status": row["status"]}:
            raise ValueError("Unconfirmed custody receipt")
        with transaction(path) as db:
            db.execute(
                "UPDATE custody_outbox SET reported=1 WHERE rowid=?", (row["rowid"],)
            )


def confirm_handoff(path, proposal_id):
    with transaction(path) as db:
        row = db.execute(
            "SELECT status FROM password_pickup WHERE proposal_id=?", (proposal_id,)
        ).fetchone()
        if not row or row["status"] not in {"retrieved", "handed_off"}:
            raise ValueError(
                "Administrator pickup must precede verified recipient handoff"
            )
        if row["status"] == "retrieved":
            # Older journals may predate the outbox. Preserve the known pickup before its confirmation.
            db.execute(
                "INSERT OR IGNORE INTO custody_outbox(proposal_id,status) VALUES(?,'retrieved')",
                (proposal_id,),
            )
            db.execute(
                "UPDATE password_pickup SET status='handed_off' WHERE proposal_id=?",
                (proposal_id,),
            )


def execute_claim(claim, config, client, api, path, *, created_user_ids=None):
    proposal, attempt, signed = inspect_claim(claim, config)
    key = str(proposal.proposal_id)
    authorization = {}
    if "active_grant" in config:
        if getattr(client, "registration", None) != signed["registration_sha256"]:
            raise ValueError("Incorrect reporting scope")
        authorization = {"authorization_id": signed["authorization_id"]}
    start = client.post("/attempts/" + attempt + "/start", authorization)
    if start != {"attempt_id": attempt, "status": "started"}:
        raise ValueError("Unconfirmed start")
    # Once the start has been consumed, only this invocation can call the provider.
    outcome = "failed"
    reserved = False
    try:
        body = build_request(proposal.change)
        check_google_policy(proposal, api)
        with transaction(path) as db:
            db.execute(
                "INSERT INTO approvals VALUES(?,?,?,?,?,?)",
                (
                    key,
                    proposal.requested_by,
                    "workday:" + signed["sub"],
                    proposal.signed_bytes().decode(),
                    now().isoformat(),
                    "started",
                ),
            )
            db.execute(
                "INSERT INTO workday_attempts(id,proposal_id,outcome) VALUES(?,?,'started')",
                (attempt, key),
            )
            tag_attempt(db, client, attempt)
            if (proposal.change.resource, proposal.change.operation) == (
                "user",
                "create",
            ):
                password = secrets.token_urlsafe(24)
                encrypted = Fernet(config["pickup_key"]).encrypt(password.encode())
                db.execute(
                    "INSERT INTO password_pickup VALUES(?,?,?,?)",
                    (
                        key,
                        encrypted,
                        "reserved",
                        (now() + timedelta(hours=24)).isoformat(),
                    ),
                )
                body.body["password"] = password
        reserved = True
        if now() >= proposal.expires_at or int(time.time()) >= signed["exp"]:
            raise ValueError("Proposal expired before provider call")
        outcome = "uncertain"
        response = api.request(body.method, body.path, body=body.body or None)
        outcome = "succeeded"
        if created_user_ids is not None and (
            proposal.change.resource,
            proposal.change.operation,
        ) == ("user", "create"):
            # Never return a provider response or password to MCP. Dependent
            # memberships need the stable ID for an independent directory read.
            created_user_ids[proposal.change.values["primaryEmail"].casefold()] = (
                response.get("id") if isinstance(response, dict) else None
            )
    except GoogleRejected:
        outcome = "failed"
    except (ValueError, ToolError, sqlite3.Error, KeyError):
        pass
    with transaction(path) as db:
        if reserved:
            db.execute("UPDATE approvals SET outcome=? WHERE id=?", (outcome, key))
            db.execute(
                "UPDATE workday_attempts SET outcome=? WHERE id=?", (outcome, attempt)
            )
            if outcome == "succeeded":
                db.execute(
                    "UPDATE password_pickup SET status='ready' WHERE proposal_id=?",
                    (key,),
                )
            elif outcome == "failed":
                db.execute(
                    "UPDATE password_pickup SET status='failed',ciphertext=NULL WHERE proposal_id=?",
                    (key,),
                )
        else:
            db.execute(
                "INSERT INTO workday_attempts(id,proposal_id,outcome) VALUES(?,?,?)",
                (attempt, key, outcome),
            )
            tag_attempt(db, client, attempt)
    flush(path, client)
    return {"attempt_id": attempt, "proposal_id": key, "status": outcome}


def wrap_display(secret, browser_key, proposal_id):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    return browser_key.encrypt(
        secret,
        padding.OAEP(
            mgf=padding.MGF1(hashes.SHA256()),
            algorithm=hashes.SHA256(),
            label=proposal_id.encode(),
        ),
    )


def _consume_pickup(path, proposal_id, config, *, browser_key=None):
    """Commit once before display. Browser output is wrapped inside custody."""
    with transaction(path) as db:
        row = db.execute(
            "SELECT ciphertext,expires_at FROM password_pickup WHERE proposal_id=? AND status='ready'",
            (proposal_id,),
        ).fetchone()
        if not row or datetime.fromisoformat(row["expires_at"]) <= now():
            raise ValueError("No retrievable password")
        secret = Fernet(config["pickup_key"]).decrypt(row["ciphertext"])
        if browser_key is not None:
            secret = wrap_display(secret, browser_key, proposal_id)
        db.execute(
            "UPDATE password_pickup SET ciphertext=NULL,status='retrieved' WHERE proposal_id=?",
            (proposal_id,),
        )
    return secret


def pickup(path, proposal_id, config):
    # Opening the controlling terminal avoids stdout/logging and excludes unattended pipes.
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("Pickup requires a private interactive terminal")
    with open("/dev/tty", "w", encoding="utf-8") as terminal:
        secret = _consume_pickup(path, proposal_id, config)
        terminal.write(secret.decode() + "\n")
        terminal.flush()


def reconcile(path, client, attempt, outcome, evidence):
    record = client.request("GET", "/attempts/" + attempt)
    if record["attempt_id"] != attempt or record["status"] not in {
        "uncertain",
        outcome,
    }:
        raise ValueError("Attempt is not eligible for reconciliation")
    with transaction(path) as db:
        local = db.execute(
            "SELECT proposal_id,outcome FROM workday_attempts WHERE id=?", (attempt,)
        ).fetchone()
        scope = report_scope(db, client)
        route = db.execute(
            "SELECT registration FROM workday_routes WHERE attempt=?", (attempt,)
        ).fetchone()
        if local and (
            (route[0] if route else "") != scope
            or local["proposal_id"] != record["proposal_id"]
            or local["outcome"] not in ("uncertain", "started", outcome)
        ):
            raise ValueError("Local journal conflicts with reconciliation")
        confirmation = client.post(
            "/attempts/" + attempt + "/reconcile",
            {"status": outcome, "evidence_id": evidence},
        )
        if confirmation != {"attempt_id": attempt, "status": outcome}:
            raise ValueError("Unconfirmed reconciliation")
        if local:
            db.execute(
                "UPDATE workday_attempts SET outcome=?,reported=1 WHERE id=?",
                (outcome, attempt),
            )
            db.execute(
                "UPDATE approvals SET outcome=? WHERE id=? AND approved_by LIKE 'workday:%'",
                (outcome, record["proposal_id"]),
            )
            if outcome == "succeeded":
                db.execute(
                    "UPDATE password_pickup SET status='ready' WHERE proposal_id=? AND status='reserved' AND expires_at>?",
                    (record["proposal_id"], now().isoformat()),
                )
            else:
                db.execute(
                    "UPDATE password_pickup SET status='failed',ciphertext=NULL WHERE proposal_id=? AND status='reserved'",
                    (record["proposal_id"],),
                )
    return confirmation


def main():
    parser = argparse.ArgumentParser(
        description="Run one Workday directory approval attempt or retrieve a temporary password"
    )
    commands = parser.add_subparsers(dest="operation", required=True)
    commands.add_parser("poll")
    commands.add_parser("pickup").add_argument("proposal_id", type=UUID)
    commands.add_parser(
        "confirm-handoff", help="Record completed handoff after verifying the recipient"
    ).add_argument("proposal_id", type=UUID)
    recovery = commands.add_parser("reconcile")
    recovery.add_argument("attempt_id", type=UUID)
    recovery.add_argument("outcome", choices=("succeeded", "failed"))
    recovery.add_argument("evidence_id")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        config = protected_config(CONFIG, root=True)
        path = STATE_DIR / "approvals.sqlite3"
        journal(path)
        if args.operation == "confirm-handoff":
            confirm_handoff(path, str(args.proposal_id))
            return
        if args.operation == "pickup":
            pickup(path, str(args.proposal_id), config)
            return
        client = Client(config["origin"], config["executor_token"])
        if args.operation == "reconcile":
            print(
                json.dumps(
                    reconcile(
                        path,
                        client,
                        str(args.attempt_id),
                        args.outcome,
                        args.evidence_id,
                    )
                )
            )
            return
        flush(path, client)
        claim = client.post("/claims", {})["claim"]
        result = {"status": "idle"}
        if claim:
            result = execute_claim(
                claim, config, client, AdminAPI(STATE_DIR / "gam", WRITE_SCOPES), path
            )
        print(json.dumps(result))
    except (
        ValueError,
        TypeError,
        KeyError,
        OSError,
        sqlite3.Error,
        ToolError,
        httpx.HTTPError,
        jwt.PyJWTError,
        InvalidToken,
    ):
        parser.exit(
            1,
            "Workday executor stopped. Inspect the original attempt and local journal before retrying.\n",
        )
