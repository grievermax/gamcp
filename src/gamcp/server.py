import argparse
import logging
import os
import sys
from pathlib import Path

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from gamcp.access import CloudflareAccess
from gamcp.changes import register as register_changes
from gamcp.gam_runner import GAM_CFG_DIR
from gamcp.google_api import DIRECTORY_SCOPES, REPORT_SCOPES, AdminAPI
from gamcp.tools.directory import register
from gamcp.tools.troubleshooting import register_directory, register_reports


def build_server(public_host: str | None = None) -> FastMCP:
    transport_security = None
    if public_host:
        transport_security = TransportSecuritySettings(
            allowed_hosts=[public_host],
            allowed_origins=[f"https://{public_host}", "https://chatgpt.com"],
        )
    server = FastMCP(
        "Ghufran Workspace",
        instructions="Google Workspace directory and troubleshooting tools for Masjid Darul Ghufran. Directory change proposals require a separate signed administrator approval before execution.",
        stateless_http=True,
        json_response=True,
        transport_security=transport_security,
    )
    register(server)
    if GAM_CFG_DIR:
        register_directory(server, AdminAPI(GAM_CFG_DIR, DIRECTORY_SCOPES))
    report_profile = os.environ.get("GAMCP_REPORTS_CONFIG_DIR")
    if report_profile and (Path(report_profile) / "oauth2.txt").is_file():
        register_reports(server, AdminAPI(report_profile, REPORT_SCOPES))
    register_changes(server)
    producer_config = os.environ.get("GAMCP_APPROVAL_PRODUCER_CONFIG")
    if producer_config:
        from gamcp.hub.client import register as register_producer
        register_producer(server, producer_config)
    operator = os.environ.get("GAMCP_BATCH_OPERATOR_EMAIL")
    if public_host and operator:
        from gamcp.hub.relay import register as register_relay

        register_relay(server, public_host, operator)
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="Ghufran’s Workspace GAMCP server")
    parser.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    logging.getLogger("gamcp.audit").setLevel(logging.INFO)
    os.umask(0o077)

    if args.transport == "stdio":
        build_server().run(transport="stdio")
        return

    server = build_server(os.environ["GAMCP_PUBLIC_HOST"])
    app = CloudflareAccess(
        server.streamable_http_app(),
        issuer=os.environ["GAMCP_ACCESS_ISSUER"],
        audience=os.environ["GAMCP_ACCESS_AUDIENCE"],
        email=os.environ["GAMCP_ACCESS_EMAIL"],
    )
    uvicorn.run(
        app,
        host=os.environ.get("GAMCP_BIND_HOST", "127.0.0.1"),
        port=int(os.environ.get("GAMCP_PORT", "8765")),
        access_log=False,
        proxy_headers=False,
        lifespan="on",
        limit_concurrency=32,
    )


if __name__ == "__main__":
    main()
