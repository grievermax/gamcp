from datetime import date, timedelta
from typing import Annotated, Any, Literal

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import AwareDatetime, Field

from gamcp.access import actor
from gamcp.google_api import AUDIT, AdminAPI, segment
from gamcp.tools.directory import READ_ONLY, RUN_LIMITER


AppName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
Identifier = Annotated[str, Field(min_length=1, max_length=320)]
FilterText = Annotated[str, Field(max_length=2000)]
PageToken = Annotated[str, Field(max_length=4096)]
PageSize = Annotated[int, Field(ge=1, le=100)]
Resource = Literal["user", "group", "organizational_unit", "domain"]
Relationship = Literal["group_members", "user_aliases", "group_aliases", "domain_aliases"]
CUSTOMER_PATH = "directory/v1/customer/my_customer"
RECORD_PATH = {
    "user": "directory/v1/users/{target}",
    "group": "directory/v1/groups/{target}",
    "organizational_unit": CUSTOMER_PATH + "/orgunits/{target}",
    "domain": CUSTOMER_PATH + "/domains/{target}",
}
RELATION_PATH = {
    "group_members": "directory/v1/groups/{target}/members",
    "user_aliases": "directory/v1/users/{target}/aliases",
    "group_aliases": "directory/v1/groups/{target}/aliases",
    "domain_aliases": CUSTOMER_PATH + "/domainaliases",
}


def _ou_path(target: str) -> str:
    parts = target.lstrip("/").split("/")
    return "/".join(segment(part) for part in parts)


async def _read(api: AdminAPI, operation: str, path: str, **query: Any) -> dict[str, Any]:
    def request() -> dict[str, Any]:
        who = actor.get()
        try:
            result = api.request("GET", path, query=query)
        except ToolError:
            AUDIT.warning("actor=%s operation=%s status=failed", who, operation)
            raise
        AUDIT.info("actor=%s operation=%s status=success", who, operation)
        return result

    return await anyio.to_thread.run_sync(request, limiter=RUN_LIMITER)


def register_directory(server: FastMCP, api: AdminAPI) -> None:
    @server.tool(annotations=READ_ONLY)
    async def get_directory_record(resource: Resource, identifier: Identifier) -> dict[str, Any]:
        """Look up a user, group, organizational unit, or domain and its canonical Google ID."""
        target = _ou_path(identifier) if resource == "organizational_unit" else segment(identifier)
        return await _read(api, "get_directory_record", RECORD_PATH[resource].format(target=target))

    @server.tool(annotations=READ_ONLY)
    async def list_directory_relationships(
        relationship: Relationship,
        identifier: Identifier | None = None,
        page_size: PageSize = 50,
        page_token: PageToken | None = None,
    ) -> dict[str, Any]:
        """List group members and roles, or user, group, and domain aliases. Follow nextPageToken for members."""
        if relationship == "domain_aliases":
            if identifier is not None:
                raise ToolError("Domain alias inventory does not take an identifier")
            return await _read(api, "list_directory_relationships", RELATION_PATH[relationship])
        if identifier is None:
            raise ToolError("Supply the user or group email or Google ID")
        path = RELATION_PATH[relationship].format(target=segment(identifier))
        options = {"maxResults": page_size, "pageToken": page_token} if relationship == "group_members" else {}
        return await _read(api, "list_directory_relationships", path, **options)


def register_reports(server: FastMCP, api: AdminAPI) -> None:
    @server.tool(annotations=READ_ONLY)
    async def list_audit_events(
        application: AppName,
        start: AwareDatetime,
        end: AwareDatetime,
        user: Identifier = "all",
        event_name: Identifier | None = None,
        filters: FilterText | None = None,
        ip_address: Identifier | None = None,
        org_unit_id: Identifier | None = None,
        group_id_filter: FilterText | None = None,
        page_size: PageSize = 50,
        page_token: PageToken | None = None,
    ) -> dict[str, Any]:
        """Read Workspace audit events, such as admin changes, login, token, groups, Drive, Gmail or Meet activity. Use timezone-aware timestamps and nextPageToken."""
        if end <= start or end - start > timedelta(days=180):
            raise ToolError("Audit reports require an increasing time window of at most 180 days")
        path = f"reports/v1/activity/users/{segment(user)}/applications/{segment(application)}"
        return await _read(
            api, "list_audit_events", path,
            startTime=start.isoformat(), endTime=end.isoformat(),
            eventName=event_name, filters=filters, actorIpAddress=ip_address,
            orgUnitID=org_unit_id, groupIdFilter=group_id_filter,
            maxResults=page_size, pageToken=page_token,
        )

    @server.tool(annotations=READ_ONLY)
    async def get_workspace_usage(
        report_date: date,
        parameters: FilterText | None = None,
        page_token: PageToken | None = None,
    ) -> dict[str, Any]:
        """Get tenant-wide Workspace usage, storage, and adoption metrics for a date. Check warnings for delayed data."""
        return await _read(
            api, "get_workspace_usage", f"reports/v1/usage/dates/{report_date.isoformat()}",
            parameters=parameters, pageToken=page_token,
        )

    @server.tool(annotations=READ_ONLY)
    async def get_user_usage(
        report_date: date,
        user: Identifier = "all",
        parameters: FilterText | None = None,
        filters: FilterText | None = None,
        org_unit_id: Identifier | None = None,
        group_id_filter: FilterText | None = None,
        page_size: PageSize = 50,
        page_token: PageToken | None = None,
    ) -> dict[str, Any]:
        """Get Workspace usage metrics for one user or all users, by date and optional filter."""
        return await _read(
            api, "get_user_usage", f"reports/v1/usage/users/{segment(user)}/dates/{report_date.isoformat()}",
            parameters=parameters, filters=filters, orgUnitID=org_unit_id, groupIdFilter=group_id_filter,
            maxResults=page_size, pageToken=page_token,
        )

    @server.tool(annotations=READ_ONLY)
    async def get_entity_usage(
        report_date: date,
        entity_type: AppName,
        entity: Identifier = "all",
        parameters: FilterText | None = None,
        filters: FilterText | None = None,
        page_size: PageSize = 50,
        page_token: PageToken | None = None,
    ) -> dict[str, Any]:
        """Get usage for a Google Reports API entity type and date, where supported by the tenant."""
        return await _read(
            api, "get_entity_usage",
            f"reports/v1/usage/{segment(entity_type)}/{segment(entity)}/dates/{report_date.isoformat()}",
            parameters=parameters, filters=filters, maxResults=page_size, pageToken=page_token,
        )
