import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID, uuid4

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, StrictStr

from gamcp.access import actor
from gamcp.google_api import AUDIT, segment


Resource = Literal["user", "group", "member", "user_alias", "group_alias", "organizational_unit", "domain", "domain_alias"]
Operation = Literal["create", "update", "delete", "restore"]
FieldValue = StrictStr | StrictBool
LIFETIME = timedelta(minutes=30)
DIRECTORY = "directory/v1"
CUSTOMER = DIRECTORY + "/customer/my_customer"
EMAIL = re.compile(r"[^@\s/]+@(?:[a-zA-Z0-9-]+\.)+[a-zA-Z0-9-]+")
DOMAIN = re.compile(r"(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?\.)+[a-zA-Z0-9]+")
ID = re.compile(r"[A-Za-z0-9_-]{1,120}")
FIELDS = {
    ("user", "create"): ("primaryEmail givenName familyName orgUnitPath", "suspended"),
    ("user", "update"): ("", "primaryEmail givenName familyName orgUnitPath suspended"),
    ("user", "delete"): ("", ""),
    ("user", "restore"): ("orgUnitPath", ""),
    ("group", "create"): ("email name", "description"),
    ("group", "update"): ("", "email name description"),
    ("group", "delete"): ("", ""),
    ("member", "create"): ("email role", "delivery_settings"),
    ("member", "update"): ("", "role delivery_settings"),
    ("member", "delete"): ("", ""),
    ("user_alias", "create"): ("alias", ""),
    ("user_alias", "delete"): ("alias", ""),
    ("group_alias", "create"): ("alias", ""),
    ("group_alias", "delete"): ("alias", ""),
    ("organizational_unit", "create"): ("name parentOrgUnitPath", "description"),
    ("organizational_unit", "update"): ("", "name parentOrgUnitPath description"),
    ("organizational_unit", "delete"): ("", ""),
    ("domain", "create"): ("domainName", ""),
    ("domain", "delete"): ("", ""),
    ("domain_alias", "create"): ("domainAliasName parentDomainName", ""),
    ("domain_alias", "delete"): ("", ""),
}


class DirectoryChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource: Resource
    operation: Operation
    target: str | None = Field(default=None, max_length=320, description="Existing Google resource ID or domain name")
    parent: str | None = Field(default=None, max_length=120, description="User/group ID for aliases or group ID for members")
    values: dict[str, FieldValue] = Field(default_factory=dict, max_length=12)


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    proposal_id: UUID
    tenant: Literal["darulghufran.org"] = "darulghufran.org"
    requested_by: str
    created_at: AwareDatetime
    expires_at: AwareDatetime
    change: DirectoryChange

    def signed_bytes(self) -> bytes:
        return (json.dumps(self.model_dump(mode="json"), sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


@dataclass(frozen=True)
class WriteRequest:
    method: str
    path: str
    body: dict[str, FieldValue | dict[str, str]]


def _identifier(value: str | None, *, domain: bool = False, ou: bool = False) -> str:
    if not value:
        raise ToolError("Supply an existing directory resource identifier")
    if not (DOMAIN if domain else ID).fullmatch(value.removeprefix("id:") if ou else value):
        raise ToolError("Use a stable Google ID for directory entries and a DNS name for domains")
    return segment(value)


def _values(change: DirectoryChange) -> dict[str, FieldValue]:
    if (change.resource, change.operation) not in FIELDS:
        raise ToolError("That directory operation is unavailable")
    required_text, optional_text = FIELDS[change.resource, change.operation]
    required, optional = set(required_text.split()), set(optional_text.split())
    values = change.values.copy()
    if not required <= values.keys() <= required | optional or change.operation == "update" and not values:
        raise ToolError(f"Required fields: {', '.join(sorted(required)) or 'none'}. Optional fields: {', '.join(sorted(optional)) or 'none'}.")
    for name, value in values.items():
        if name == "suspended":
            if not isinstance(value, bool):
                raise ToolError("suspended must be a boolean")
            continue
        if not isinstance(value, str) or len(value) > 2000 or any(ord(char) < 32 for char in value):
            raise ToolError(f"Invalid value for {name}")
        if name != "description" and (not value.strip() or value != value.strip()):
            raise ToolError(f"{name} requires a nonblank value without surrounding spaces")
        if name in {"primaryEmail", "email", "alias"} and (len(value) > 254 or not EMAIL.fullmatch(value)):
            raise ToolError(f"Invalid email address for {name}")
        if name in {"domainName", "domainAliasName", "parentDomainName"} and (len(value) > 253 or not DOMAIN.fullmatch(value)):
            raise ToolError(f"Invalid domain name for {name}")
        if name in {"orgUnitPath", "parentOrgUnitPath"} and not value.startswith("/"):
            raise ToolError(f"{name} must be an absolute organizational-unit path")
        if name == "role" and value not in {"MEMBER", "MANAGER", "OWNER"}:
            raise ToolError("Membership role must be MEMBER, MANAGER, or OWNER")
        if name == "delivery_settings" and value not in {"ALL_MAIL", "DAILY", "DIGEST", "DISABLED", "NONE"}:
            raise ToolError("Invalid group delivery setting")
    return values


def build_request(change: DirectoryChange) -> WriteRequest:
    values = _values(change)
    body: dict[str, FieldValue | dict[str, str]] = values.copy()
    resource, operation = change.resource, change.operation
    collection = {
        "user": DIRECTORY + "/users",
        "group": DIRECTORY + "/groups",
        "organizational_unit": CUSTOMER + "/orgunits",
        "domain": CUSTOMER + "/domains",
        "domain_alias": CUSTOMER + "/domainaliases",
    }.get(resource)
    dependent = resource in {"member", "user_alias", "group_alias"}
    if dependent != (change.parent is not None):
        raise ToolError("Memberships and email aliases require a parent Google ID")
    if dependent:
        parent = _identifier(change.parent)
        container = "users" if resource == "user_alias" else "groups"
        suffix = "members" if resource == "member" else "aliases"
        collection = f"{DIRECTORY}/{container}/{parent}/{suffix}"
    if operation == "create":
        if change.target is not None:
            raise ToolError("Supply the new identifier in the creation fields")
        method, path = "POST", collection
    elif resource in {"user_alias", "group_alias"}:
        if change.target is not None:
            raise ToolError("Supply the alias address in the alias field")
        method, path = "DELETE", f"{collection}/{segment(str(values['alias']))}"
        body.clear()
    else:
        target = _identifier(change.target, domain=resource in {"domain", "domain_alias"}, ou=resource == "organizational_unit")
        method = {"update": "PATCH", "delete": "DELETE", "restore": "POST"}[operation]
        path = f"{collection}/{target}" + ("/undelete" if operation == "restore" else "")
    if resource == "user":
        name = {key: str(body.pop(key)) for key in ("givenName", "familyName") if key in body}
        if name:
            body["name"] = name
        if operation == "create":
            body["changePasswordAtNextLogin"] = True
    return WriteRequest(method, path, body)


def register(server: FastMCP) -> None:
    @server.tool(
        annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    )
    def prepare_directory_change(change: DirectoryChange) -> dict[str, str]:
        """Prepare an approval request for one directory change. No Google write is performed.

        Resources: user, group, member, user_alias, group_alias, organizational_unit,
        domain, domain_alias. Use create, update, delete, or user restore. For existing
        users, groups, memberships and units use their stable Google ID. Use parent
        with group membership and user/group email aliases. User name fields are
        givenName and familyName. Suspension is a user update with suspended true
        or false. Submit the exact returned JSON for Workday review when connected,
        or have the configured administrator review and sign it with SSHSIG.
        """
        request = build_request(change)
        now = datetime.now(timezone.utc)
        proposal = Proposal(proposal_id=uuid4(), requested_by=actor.get(), created_at=now, expires_at=now + LIFETIME, change=change)
        AUDIT.info("actor=%s operation=prepare_%s_%s proposal=%s", actor.get(), change.operation, change.resource, proposal.proposal_id)
        return {
            "proposal_id": str(proposal.proposal_id),
            "approval_json": proposal.signed_bytes().decode(),
            "preview": f"{request.method} /admin/{request.path} {json.dumps(request.body, ensure_ascii=False)}",
            "expires_at": proposal.expires_at.isoformat(),
        }
