import argparse
import getpass
import json
import os
import sqlite3
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from mcp.server.fastmcp.exceptions import ToolError

from gamcp.changes import EMAIL, LIFETIME, Proposal, build_request
from gamcp.google_api import WRITE_SCOPES, AdminAPI

TRUST_FILE = Path("/etc/gamcp-admin/allowed_signers")
APPROVER = "mohammad.ihsan@darulghufran.org"
STATE_DIR = Path("/var/lib/gamcp-admin")
NAMESPACE = "ghufran-gamcp-directory"


def read_proposal(path: Path) -> Proposal:
    with path.open("rb") as source:
        raw = source.read(32_769)
    return validate_proposal(raw)


def validate_proposal(raw: bytes) -> Proposal:
    if len(raw) > 32_768:
        raise ToolError("Approval proposal exceeds the size limit")
    proposal = Proposal.model_validate_json(raw)
    if raw != proposal.signed_bytes():
        raise ToolError("The proposal JSON differs from its canonical format")
    now = datetime.now(timezone.utc)
    if not proposal.created_at <= now < proposal.expires_at or proposal.expires_at - proposal.created_at > LIFETIME:
        raise ToolError("The proposal has expired or has an invalid validity window")
    build_request(proposal.change)
    return proposal


def verify_signature(proposal: Proposal, signature: Path, trust_file: Path = TRUST_FILE) -> None:
    config = trust_file.lstat()
    directory = trust_file.parent.lstat()
    if (
        config.st_uid != 0 or not stat.S_ISREG(config.st_mode) or config.st_mode & 0o022
        or directory.st_uid != 0 or not stat.S_ISDIR(directory.st_mode) or directory.st_mode & 0o022
    ):
        raise ToolError("The approval trust file and its directory must be root-owned and protected")
    result = subprocess.run(
        ["/usr/bin/ssh-keygen", "-Y", "verify", "-f", str(trust_file), "-I", APPROVER, "-n", NAMESPACE, "-s", str(signature)],
        input=proposal.signed_bytes(), capture_output=True, timeout=10, check=False,
    )
    if result.returncode:
        raise ToolError("The proposal signature did not match the configured approver")


def check_google_policy(proposal: Proposal, api: AdminAPI) -> None:
    build_request(proposal.change)
    tenant = api.request("GET", "directory/v1/customers/my_customer").get("customerDomain")
    if tenant != proposal.tenant:
        raise ToolError("The write OAuth profile is authorized for another Workspace tenant")
    change = proposal.change
    if change.resource == "user_alias" or change.resource == "user" and change.operation in {"update", "delete"}:
        target_id = change.parent if change.resource == "user_alias" else change.target
        target = api.request("GET", f"directory/v1/users/{target_id}", query={"fields": "id,primaryEmail,isAdmin,isDelegatedAdmin"})
        email = target.get("primaryEmail")
        if (
            target.get("id") != target_id
            or target.get("isAdmin") is not False
            or target.get("isDelegatedAdmin") is not False
            or not isinstance(email, str)
            or not EMAIL.fullmatch(email)
            or email.casefold() == APPROVER
        ):
            raise ToolError("Protected administrator accounts require the Google Admin console")


def execute(proposal: Proposal, signature: Path, api: AdminAPI, ledger: Path) -> None:
    verify_signature(proposal, signature)
    check_google_policy(proposal, api)
    change = proposal.change
    request = build_request(change)
    body = request.body.copy()
    with sqlite3.connect(ledger) as connection:
        connection.execute("""CREATE TABLE IF NOT EXISTS approvals (
            id TEXT PRIMARY KEY, requested_by TEXT NOT NULL, approved_by TEXT NOT NULL,
            proposal TEXT NOT NULL, approved_at TEXT NOT NULL, outcome TEXT NOT NULL
        )""")
        proposal_id = str(proposal.proposal_id)
        if connection.execute("SELECT 1 FROM approvals WHERE id = ?", (proposal_id,)).fetchone():
            raise ToolError("This proposal was already consumed. Check its previous outcome before retrying.")
        if change.resource == "user" and change.operation == "create":
            if not sys.stdin.isatty():
                raise ToolError("User creation requires an interactive terminal for the temporary password")
            password = getpass.getpass("Initial password for the new user: ")
            if len(password) < 12 or getpass.getpass("Repeat initial password: ") != password:
                raise ToolError("The temporary password must match and have at least 12 characters")
            body["password"] = password
        now = datetime.now(timezone.utc)
        if now >= proposal.expires_at:
            raise ToolError("The proposal expired before execution")
        try:
            connection.execute(
                "INSERT INTO approvals VALUES (?, ?, ?, ?, ?, ?)",
                (proposal_id, proposal.requested_by, APPROVER, proposal.signed_bytes().decode(), now.isoformat(), "started"),
            )
            connection.commit()
        except sqlite3.IntegrityError as error:
            raise ToolError("This proposal was already consumed") from error
        try:
            api.request(request.method, request.path, body=body or None)
        except ToolError:
            connection.execute("UPDATE approvals SET outcome = 'check_google' WHERE id = ?", (proposal_id,))
            connection.commit()
            raise
        connection.execute("UPDATE approvals SET outcome = 'succeeded' WHERE id = ?", (proposal_id,))
        connection.commit()
        print(f"Approved directory operation completed. Proposal {proposal_id}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Review or execute a signed Ghufran GAMCP directory proposal")
    parser.add_argument("proposal", type=Path)
    parser.add_argument("--signature", type=Path, help="Execute using an SSHSIG approval. Omit to review.")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        proposal = read_proposal(args.proposal)
        request = build_request(proposal.change)
        if args.signature is None:
            print(json.dumps(proposal.model_dump(mode="json"), indent=2, ensure_ascii=False))
            print(f"{request.method} /admin/{request.path}")
            print(json.dumps(request.body, indent=2, ensure_ascii=False))
            return
        execute(proposal, args.signature, AdminAPI(STATE_DIR / "gam", WRITE_SCOPES), STATE_DIR / "approvals.sqlite3")
    except (OSError, ValueError, ToolError, sqlite3.Error, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
