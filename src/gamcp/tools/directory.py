import csv
import io
import logging
import os
import subprocess
from typing import Literal

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from gamcp.access import actor
from gamcp.gam_runner import GAM_CFG_DIR, GAM_EXECUTABLE_PATH


audit = logging.getLogger("gamcp.audit")
Inventory = Literal["domains", "users", "groups", "orgs"]
LIMIT = 100
RUN_LIMITER = anyio.CapacityLimiter(2)
INVENTORY_ARGS: dict[Inventory, tuple[str, ...]] = {
    "domains": (),
    "users": ("fields", "primaryEmail,orgUnitPath,suspended"),
    "groups": ("fields", "email,name"),
    "orgs": ("fields", "orgUnitPath,name"),
}
READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)


class DirectoryInventory(BaseModel):
    items: list[dict[str, str]]
    truncated: bool


def _read_inventory(inventory: Inventory) -> DirectoryInventory:
    args = INVENTORY_ARGS[inventory]
    identity = actor.get()
    audit.info("actor=%s operation=print_%s status=started", identity, inventory)
    environment = os.environ.copy()
    if GAM_CFG_DIR:
        environment["GAMCFGDIR"] = GAM_CFG_DIR
    try:
        result = subprocess.run(
            [
                GAM_EXECUTABLE_PATH,
                "config", "oauth2_txt_lock_mode", "600",
                "csv_output_row_limit", str(LIMIT + 1), "no_browser", "true",
                "print", inventory, *args,
            ],
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        if result.returncode:
            audit.warning("actor=%s operation=print_%s status=failed exit=%s", identity, inventory, result.returncode)
            raise ToolError(f"GAM could not read {inventory} (exit {result.returncode})")
        rows = list(csv.DictReader(io.StringIO(result.stdout)))
    except subprocess.TimeoutExpired:
        audit.warning("actor=%s operation=print_%s status=timeout", identity, inventory)
        raise ToolError(f"GAM timed out while reading {inventory}") from None
    except (OSError, UnicodeError, csv.Error):
        audit.warning("actor=%s operation=print_%s status=error", identity, inventory)
        raise ToolError(f"GAM could not read {inventory}") from None
    audit.info("actor=%s operation=print_%s status=success rows=%d", identity, inventory, min(len(rows), LIMIT))
    return DirectoryInventory(items=rows[:LIMIT], truncated=len(rows) > LIMIT)


def register(server: FastMCP) -> None:
    @server.tool(annotations=READ_ONLY)
    async def list_domains() -> DirectoryInventory:
        """List up to 100 Workspace domains and aliases, including verification status."""
        return await anyio.to_thread.run_sync(_read_inventory, "domains", limiter=RUN_LIMITER)

    @server.tool(annotations=READ_ONLY)
    async def list_users() -> DirectoryInventory:
        """List up to 100 Workspace users with email, organizational unit and suspension status."""
        return await anyio.to_thread.run_sync(_read_inventory, "users", limiter=RUN_LIMITER)

    @server.tool(annotations=READ_ONLY)
    async def list_groups() -> DirectoryInventory:
        """List up to 100 Workspace groups with their name and email address."""
        return await anyio.to_thread.run_sync(_read_inventory, "groups", limiter=RUN_LIMITER)

    @server.tool(annotations=READ_ONLY)
    async def list_org_units() -> DirectoryInventory:
        """List up to 100 Workspace organizational units with their name and path."""
        return await anyio.to_thread.run_sync(_read_inventory, "orgs", limiter=RUN_LIMITER)
