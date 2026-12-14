"""Versioned broker wire formats. Native proposal strings retain their exact bytes."""

import hashlib
import json
from datetime import datetime, timezone
from graphlib import CycleError, TopologicalSorter
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from gamcp.approval import validate_proposal
from gamcp.changes import build_request

TENANT = "darulghufran.org"
WORKFLOW = {
    "id": "google-workspace.directory",
    "version": "1",
    "label": "Workspace directory",
    "description": "Google Workspace directory changes",
    "icon": "users",
}
POLICY = "gamcp.directory.v1"
AUDIENCE = "ghufran-gamcp-executor"
ISSUER = "ghufran-approval-service"
BFF = "san-workday:appgprj_6b179211c9988191bedc476234d95af8"
PREFIX = "/api/approvals/v1"
DECISIONS = PREFIX + "/human-decisions"
MAX_BYTES = 512 * 1024


def now():
    return datetime.now(timezone.utc)


def canonical(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BatchTarget(Model):
    request_id: UUID
    manifest_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    selected_item_ids: list[str] = Field(min_length=1, max_length=30)

    @field_validator("selected_item_ids")
    @classmethod
    def exact_ids(cls, ids):
        if len(set(ids)) != len(ids) or any(str(UUID(k)) != k for k in ids):
            raise ValueError("Expected unique canonical proposal UUIDs")
        return ids


class BatchClaim(BatchTarget):
    completed_attempt_ids: list[UUID] = Field(max_length=29)


def execution_order(dependencies, selected):
    """Topological order with native manifest order as the tie breaker."""
    pending = [key for key in dependencies if key in selected]
    ordered = []
    while pending:
        ready = next(
            (key for key in pending if set(dependencies[key]) <= set(ordered)), None
        )
        if ready is None:
            raise ValueError("Invalid selection or dependencies")
        ordered.append(ready)
        pending.remove(ready)
    if set(ordered) != set(selected):
        raise ValueError("Unknown selected item")
    return ordered


class Artifact(Model):
    approval_json: str = Field(min_length=1, max_length=32768)
    depends_on: list[str] = Field(default_factory=list, max_length=30)


class Submission(Model):
    id: UUID
    workflow: Literal["google-workspace.directory"] = "google-workspace.directory"
    workflow_version: Literal["1"] = "1"
    reason: str = Field(min_length=1, max_length=500)
    items: list[Artifact] = Field(min_length=1, max_length=30)


class Decision(Model):
    id: str
    expected_revision: StrictInt
    manifest_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    decision: Literal["approved", "rejected"]
    selected_item_ids: list[str] = Field(max_length=30)
    reason: str | None = Field(default=None, max_length=2000)
    idempotency_key: UUID


def inspect_submission(submission):
    proposals = [
        validate_proposal(item.approval_json.encode()) for item in submission.items
    ]
    ids = [str(p.proposal_id) for p in proposals]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate native proposal")
    dependencies = dict(zip(ids, [item.depends_on for item in submission.items]))
    creates = {
        p.change.values["primaryEmail"].casefold(): str(p.proposal_id)
        for p in proposals
        if (p.change.resource, p.change.operation) == ("user", "create")
    }
    if len(creates) != sum(
        (p.change.resource, p.change.operation) == ("user", "create") for p in proposals
    ):
        raise ValueError("Duplicate user creation")
    items = []
    for p, key in zip(proposals, ids):
        deps = dependencies[key]
        if len(set(deps)) != len(deps) or not set(deps) <= set(ids):
            raise ValueError("Invalid dependencies")
        change = p.change
        if (change.resource, change.operation) == ("member", "create"):
            required = creates.get(change.values["email"].casefold())
            if required and required not in deps:
                raise ValueError("A new member account must precede its membership")
        request = build_request(change)
        fields = {
            "tenant": p.tenant,
            "proposal_id": key,
            "requested_by": p.requested_by,
            "created_at": p.created_at.isoformat(),
            "expires_at": p.expires_at.isoformat(),
            "method": request.method,
            "path": "/admin/" + request.path,
            **change.values,
        }
        if change.parent is not None:
            fields["parent"] = change.parent
        if change.target is not None:
            fields["target"] = change.target
        if change.resource == "user" and change.operation == "create":
            fields.update(
                changePasswordAtNextLogin=True,
                password_delivery="One-time administrator pickup followed by verified recipient handoff",
            )
        target = (
            change.target
            or change.parent
            or next(
                (
                    change.values[k]
                    for k in (
                        "primaryEmail",
                        "email",
                        "domainName",
                        "domainAliasName",
                        "name",
                    )
                    if k in change.values
                ),
                TENANT,
            )
        )
        if (
            len(target.encode("utf-16-le")) > 1000
            or len(p.requested_by.encode("utf-16-le")) > 320
        ):
            raise ValueError("Review target or requester exceeds display limit")
        items.append(
            {
                "id": key,
                "action": change.resource + "." + change.operation,
                "title": f"{change.operation.capitalize()} {change.resource}",
                "target": target,
                "depends_on": deps,
                "fields": [
                    {
                        "id": name,
                        "label": name,
                        "kind": "boolean" if isinstance(value, bool) else "text",
                        "value": value,
                    }
                    for name, value in fields.items()
                ],
                "warnings": [],
                "execution": {"status": "not_started"},
            }
        )
    try:
        tuple(TopologicalSorter(dependencies).static_order())
    except CycleError as exc:
        raise ValueError("Cyclic dependencies") from exc
    return items, min(p.expires_at for p in proposals)
