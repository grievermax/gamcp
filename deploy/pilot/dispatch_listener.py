"""Explicitly enrolled v2 executor. Only the restricted onboarding profiles are available."""

import argparse
import hmac
import json
import os
from functools import partial
from threading import Lock
from uuid import UUID

import anyio
import uvicorn
from cryptography.fernet import Fernet
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from gamcp.hub.client import Client
from gamcp.hub.dispatch import DISPATCH, GRANT, verify
from gamcp.hub.protocol import AUDIENCE, POLICY, TENANT, WORKFLOW, BatchTarget, Model
from gamcp.hub.registrations import Hash, Name
from gamcp.hub.security import actor_id, protected_config
from gamcp.hub.worker import flush, reconcile

from .activation import activate
from .onboarding import (
    KEY,
    LEDGER,
    MEMBERS,
    SCOPES,
    USER_SCOPES,
    USERS,
    check_ledger,
    profile,
)

CONFIG = "/etc/gamcp-admin/workday-v2.json"


class Pins(Model):
    audience: str
    registration_sha256: Hash
    executor: Name
    execution_subject: str
    tenant: str
    workflow: str
    workflow_version: str
    policy_version: str
    integration_id: Name
    dispatch_token: str


def client_for(config):
    pins = Pins.model_validate(config["dispatch"])
    if (
        pins.audience != AUDIENCE
        or pins.tenant != TENANT
        or pins.workflow != WORKFLOW["id"]
        or pins.workflow_version != WORKFLOW["version"]
        or pins.policy_version != POLICY
        or actor_id(pins.execution_subject) != config["owner_subject"]
        or len(pins.dispatch_token) < 32
        or not pins.dispatch_token.isascii()
        or pins.dispatch_token == config["executor_token"]
    ):
        raise ValueError("Invalid host delegation")
    client = Client(config["origin"], config["executor_token"], version="v2")
    client.registration = pins.registration_sha256
    return client


def application(
    config, *, ledger=LEDGER, provider_profiles=None, transport=None, sleep=None
):
    client = client_for(config)
    if transport is not None:
        client = transport
        client.registration = config["dispatch"]["registration_sha256"]
    busy = Lock()

    def run(grant):
        target = BatchTarget.model_validate(
            {k: grant[k] for k in BatchTarget.model_fields}
        )
        check_ledger(ledger)
        local = dict(config, active_grant=grant)
        if provider_profiles is None:
            local["pickup_key"] = protected_config(KEY, root=True)["pickup_key"]
            Fernet(local["pickup_key"])
            profiles = {
                "users": profile(USERS, USER_SCOPES),
                "members": profile(MEMBERS, SCOPES),
            }
        else:
            profiles = provider_profiles
        return activate(
            target,
            client,
            local,
            ledger,
            **profiles,
            **({"sleep": sleep} if sleep else {}),
        )

    async def receive(req):
        def reply(code, **payload):
            return JSONResponse(
                payload, status_code=code, headers={"Cache-Control": "no-store"}
            )

        auth = req.headers.getlist("authorization")
        if len(auth) != 1 or not hmac.compare_digest(
            auth[0].encode(),
            ("Bearer " + config["dispatch"]["dispatch_token"]).encode(),
        ):
            return reply(401)
        if req.headers.get("content-type", "").split(";")[0] != "application/json":
            return reply(415)
        try:
            raw = bytearray()
            async for part in req.stream():
                if len(raw) + len(part) > 8192:
                    return reply(413)
                raw.extend(part)
            data = json.loads(raw)
            if set(data) != {"authorization"}:
                return reply(422)
            grant = verify(data["authorization"], config, GRANT)
        except Exception:  # noqa: BLE001 - keep privileged details off the wire and logs
            return reply(403)
        if not busy.acquire(blocking=False):
            return reply(409)
        try:
            result = await anyio.to_thread.run_sync(partial(run, grant))
            if result["status"] != "succeeded":
                return reply(409)
            return reply(
                200, authorization_id=grant["authorization_id"], status="completed"
            )
        except Exception:  # noqa: BLE001 - keep privileged details off the wire and logs
            return reply(503)
        finally:
            busy.release()

    return Starlette(routes=[Route(DISPATCH, receive, methods=["POST"])])


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="operation", required=True)
    commands.add_parser("listen")
    commands.add_parser("report")
    recovery = commands.add_parser("reconcile")
    recovery.add_argument("attempt", type=UUID)
    recovery.add_argument("outcome", choices=["succeeded", "failed"])
    recovery.add_argument("evidence")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        config = protected_config(CONFIG, root=True)
        check_ledger(LEDGER)
        if args.operation == "listen":
            uvicorn.run(
                application(config),
                host="127.0.0.1",
                port=8769,
                proxy_headers=False,
                access_log=False,
                limit_concurrency=8,
            )
        elif args.operation == "report":
            flush(LEDGER, client_for(config))
        else:
            print(
                json.dumps(
                    reconcile(
                        LEDGER,
                        client_for(config),
                        str(args.attempt),
                        args.outcome,
                        args.evidence,
                    )
                )
            )
    except Exception:  # noqa: BLE001 - keep privileged details off the wire and logs
        parser.exit(
            1,
            "Executor stopped. Inspect the request and local journal before recovery.\n",
        )


if __name__ == "__main__":
    main()
