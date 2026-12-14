"""Pinned, local policy ceilings. No client supplies code, credentials or routing."""

import hmac
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StrictBool, StrictInt, model_validator

from gamcp.approval import validate_proposal
from gamcp.changes import FIELDS

from . import store
from .client import Client
from .protocol import (
    AUDIENCE,
    POLICY,
    TENANT,
    Model,
    canonical,
    digest,
    execution_order,
    now,
)
from .registry import DIRECTORY, Workflow
from .security import actor_id, protected_config

Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")]
Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
ROLES = ("producer", "bff", "executor", "admin")


class Registration(Model):
    schema_version: StrictInt
    integration_id: Name
    integration_name: str = Field(min_length=1, max_length=100)
    tenant: Name
    workflow: Name
    workflow_version: Name = Field(max_length=64)
    policy_version: Name
    producer: Name
    bff: Name
    executor: Name
    admin: Name
    actions: list[Name] = Field(min_length=1, max_length=64)
    executable_actions: list[Name] = Field(max_length=64)
    audience: Name

    @model_validator(mode="after")
    def ceiling(self):
        if (
            self.schema_version != 1
            or len(set(self.actions)) != len(self.actions)
            or len(set(self.executable_actions)) != len(self.executable_actions)
            or not set(self.executable_actions) <= set(self.actions)
        ):
            raise ValueError("Invalid registration policy")
        return self


class Definition(Model):
    id: Name
    version: Name = Field(max_length=64)
    label: str = Field(min_length=1, max_length=160)
    description: str = Field(max_length=1200)
    icon: Literal["users", "message", "document", "code", "generic"]


Text = Annotated[str, Field(max_length=10000)]


class ReviewField(Model):
    id: Name
    label: str = Field(min_length=1, max_length=160)
    # Only the broker can append a custody link. Adapters never supply URLs as controls.
    kind: Literal["text", "email", "code", "multiline", "boolean", "change"]
    value: Text | StrictBool | None
    before: Text | StrictBool | None = None

    @model_validator(mode="after")
    def typed(self):
        if self.kind != "change" and (
            "before" in self.model_fields_set
            or (self.kind == "boolean") != isinstance(self.value, bool)
        ):
            raise ValueError("Invalid field format")
        return self


class ReviewItem(Model):
    id: Name
    action: Name
    title: str = Field(min_length=1, max_length=240)
    target: str = Field(min_length=1, max_length=500)
    depends_on: list[Name] = Field(max_length=30)
    fields: list[ReviewField] = Field(min_length=1, max_length=40)
    warnings: list[Annotated[str, Field(min_length=1, max_length=1200)]] = Field(
        max_length=20
    )
    execution: dict


class Principal(Model):
    role: Literal["producer", "bff", "executor", "admin"]
    token: str
    signing_key: str | None = None
    dispatch_origin: str | None = None
    dispatch_token: str | None = None
    execution_subject: str | None = None


class HubConfig(Model):
    principals: dict[Name, Principal] = Field(min_length=4)
    registrations: list[str] = Field(min_length=1, max_length=64)


class Transition(Model):
    registration_sha256: Hash
    status: Literal["draft", "validated", "enabled", "suspended", "retired"]


@dataclass(frozen=True)
class Adapter:
    workflow: Workflow
    tenant: str
    policy_version: str
    audience: str
    actions: frozenset[str]
    check_selection: Callable
    review_values: Callable


def directory_selection(sub, items, selected):
    order = execution_order({i["id"]: i["depends_on"] for i in items}, selected)
    by_id = {i["id"]: a for i, a in zip(items, sub.items)}
    # This ceiling is independently enforced by deploy.pilot.activation on the host.
    groups = set()
    address = None
    prerequisites = []
    for index, key in enumerate(order):
        artifact = by_id[key]
        change = validate_proposal(artifact.approval_json.encode()).change
        if not index and (change.resource, change.operation) == ("user", "create"):
            address = change.values["primaryEmail"]
            if (
                change.values["orgUnitPath"] != "/"
                or set(change.values)
                != {"primaryEmail", "givenName", "familyName", "orgUnitPath"}
                or artifact.depends_on
            ):
                raise ValueError("Unsupported account creation")
            prerequisites = [key]
        else:
            address = address or change.values.get("email")
            if (
                (change.resource, change.operation) != ("member", "create")
                or change.values != {"email": address, "role": "MEMBER"}
                or artifact.depends_on != prerequisites
                or change.parent in groups
                or len(groups) >= 3
            ):
                raise ValueError("Unsupported membership")
            groups.add(change.parent)
        if not address or not address.endswith("@" + TENANT):
            raise ValueError("External address")


def directory_values(sub):
    result = {}
    for artifact in sub.items:
        proposal = validate_proposal(artifact.approval_json.encode())
        values = proposal.change.values.copy()
        for key in ("parent", "target"):
            if getattr(proposal.change, key) is not None:
                values[key] = getattr(proposal.change, key)
        values["proposal_id"] = str(proposal.proposal_id)
        values["tenant"] = proposal.tenant
        result[str(proposal.proposal_id)] = values
    return result


GAMCP = Adapter(
    DIRECTORY,
    TENANT,
    POLICY,
    AUDIENCE,
    frozenset(".".join(k) for k in FIELDS),
    directory_selection,
    directory_values,
)


@dataclass(frozen=True)
class Entry:
    policy: Registration
    adapter: Adapter
    sha: str

    def inspect(self, submission):
        r = self.policy
        if (
            submission.workflow != r.workflow
            or submission.workflow_version != r.workflow_version
            or getattr(submission, "tenant", r.tenant) != r.tenant
            or not isinstance(submission.id, UUID)
            or not 1 <= len(submission.reason) <= 500
        ):
            raise ValueError("Wrong workflow")
        items, expiry = self.adapter.workflow.inspect(submission)
        if not 1 <= len(items) <= 30 or expiry > now() + timedelta(minutes=30):
            raise ValueError("Invalid review window or item count")
        values = self.adapter.review_values(submission)
        people = set()
        dependencies = {}
        for item in items:
            ReviewItem.model_validate(item)
            key = item["id"]
            fields = {f["id"]: f["value"] for f in item["fields"]}
            if (
                len(fields) != len(item["fields"])
                or not values.get(key)
                or any(
                    k not in fields or canonical(v) != canonical(fields[k])
                    for k, v in values[key].items()
                )
            ):
                raise ValueError("Missing or misleading executable field")
            if self.adapter == GAMCP and item["action"] in (
                "user.create",
                "member.create",
            ):
                name = "primaryEmail" if item["action"] == "user.create" else "email"
                people.add(fields[name].casefold())
            deps = item["depends_on"]
            if (
                key != str(UUID(key))
                or key in dependencies
                or len(deps) != len(set(deps))
                or item["execution"] != {"status": "not_started"}
            ):
                raise ValueError("Invalid projected item")
            if item["action"] not in r.actions:
                raise store.Problem("action_forbidden", 403)
            dependencies[key] = deps
        if len(people) > 1:
            raise store.Problem("one_person_required", 422)
        if dependencies.keys() != values.keys():
            raise ValueError("Incomplete projected items")
        execution_order(dependencies, list(dependencies))
        return items, expiry

    @property
    def definition(self):
        return self.adapter.workflow.definition

    def status(self, db):
        row = db.execute(
            "SELECT status FROM hub_registrations WHERE sha=?", (self.sha,)
        ).fetchone()
        return row[0] if row else "unregistered"

    def require_enabled(self, db):
        if self.status(db) != "enabled":
            raise store.Problem("workflow_unavailable", 403)

    def transition(self, db, principal, status):
        old = self.status(db)
        if old == status:
            return
        allowed = {
            "unregistered": {"draft"},
            "draft": {"validated", "retired"},
            "validated": {"enabled", "retired"},
            "enabled": {"suspended", "retired"},
            "suspended": {"enabled", "retired"},
            "retired": set(),
        }
        if status not in allowed[old]:
            raise store.Problem("invalid_transition")
        r = self.policy
        if old == "unregistered":
            db.execute(
                "INSERT INTO hub_registrations VALUES(?,?,?,?,?,?)",
                (
                    self.sha,
                    r.tenant,
                    r.workflow,
                    r.workflow_version,
                    canonical(r.model_dump()),
                    status,
                ),
            )
        else:
            db.execute(
                "UPDATE hub_registrations SET status=? WHERE sha=?", (status, self.sha)
            )
        store.event(db, self.sha, "registration", principal, f"{old} to {status}")

    def admin_view(self, db):
        return {
            **self.policy.model_dump(),
            "registration_sha256": self.sha,
            "status": self.status(db),
        }


class Catalog:
    def __init__(self, config, existing_secrets, adapters):
        settings = HubConfig.model_validate(config["approval_hub"])
        self.principals = settings.principals
        self.subject = actor_id(config["owner_subject"])
        secrets = list(existing_secrets)
        for p in self.principals.values():
            secrets.append(p.token)
            if p.role == "bff":
                secrets.append(p.signing_key)
            elif p.signing_key is not None:
                raise ValueError("Only BFFs have signing keys")
            if any(
                x is not None
                for x in (p.dispatch_origin, p.dispatch_token, p.execution_subject)
            ):
                if (
                    p.role != "executor"
                    or p.execution_subject != self.subject
                    or not p.dispatch_origin
                    or not p.dispatch_token
                ):
                    raise ValueError("Unexpected executor enrollment")
                Client(p.dispatch_origin, p.dispatch_token)
                secrets.append(p.dispatch_token)
        if len(set(secrets)) != len(secrets) or any(
            not isinstance(v, str)
            or len(v) < 32
            or not v.isascii()
            or not v.isprintable()
            or " " in v
            for v in secrets
        ):
            raise ValueError(
                "All service, push and signing secrets must be independent"
            )
        installed = {
            (a.tenant, a.workflow.definition["id"], a.workflow.definition["version"]): a
            for a in adapters
        }
        if len(installed) != len(adapters):
            raise ValueError("Duplicate installed adapter")
        self.entries = {}
        keys = set()
        integrations = {}
        definitions = {}
        for path in settings.registrations:
            r = Registration.model_validate(protected_config(path))
            key = (r.tenant, r.workflow, r.workflow_version)
            if key in keys or key not in installed:
                raise ValueError("Duplicate or unknown workflow")
            keys.add(key)
            a = installed[key]
            Definition.model_validate(a.workflow.definition)
            if not callable(a.check_selection) or not callable(a.review_values):
                raise TypeError("Missing trusted policy functions")
            if (
                definitions.setdefault(
                    (r.workflow, r.workflow_version), a.workflow.definition
                )
                != a.workflow.definition
            ):
                raise ValueError("Inconsistent workflow definitions across tenants")
            name = integrations.setdefault(
                (r.tenant, r.integration_id), r.integration_name
            )
            if (
                name != r.integration_name
                or a.policy_version != r.policy_version
                or a.audience != r.audience
                or not set(r.actions) <= a.actions
                or (
                    a == GAMCP
                    and not set(r.executable_actions)
                    <= {"user.create", "member.create"}
                )
                or any(
                    getattr(self.principals.get(getattr(r, role)), "role", None) != role
                    for role in ROLES
                )
            ):
                raise ValueError(
                    "Registration outside installed adapter or identity policy"
                )
            executor = self.principals[r.executor]
            if r.executable_actions and not executor.dispatch_origin:
                raise ValueError("Executable workflow requires host delegation")
            sha = digest(
                canonical([r.model_dump(), self.subject, executor.dispatch_origin])
            )
            self.entries[sha] = Entry(r, a, sha)

        with store.transaction(config["database"]) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS hub_registrations(
                sha TEXT PRIMARY KEY, tenant TEXT, workflow TEXT, version TEXT, policy BLOB,
                status TEXT, UNIQUE(tenant,workflow,version))""")
            for e in self.entries.values():
                r = e.policy
                if db.execute(
                    """SELECT 1 FROM hub_registrations WHERE tenant=? AND workflow=?
                             AND version=? AND sha!=?""",
                    (r.tenant, r.workflow, r.workflow_version, e.sha),
                ).fetchone():
                    raise ValueError(
                        "Registration changed. Install a new workflow version"
                    )

    def authenticate(self, request, *roles):
        auth = request.headers.getlist("authorization")
        if len(auth) == 1:
            for name, p in self.principals.items():
                if p.role in roles and hmac.compare_digest(
                    auth[0].encode(), ("Bearer " + p.token).encode()
                ):
                    return name, p
        raise store.Problem("unauthorized", 401)

    def scoped(self, name, role):
        return {
            k: e for k, e in self.entries.items() if getattr(e.policy, role) == name
        }
