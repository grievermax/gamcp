import argparse
import hmac
import json
import os
import re
from uuid import UUID

import uvicorn
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import store
from .protocol import (
    DECISIONS,
    MAX_BYTES,
    PREFIX,
    BatchClaim,
    Decision,
    canonical,
)
from .registry import Registry
from .security import actor_id, human, private_key, protected_config, sign_receipt


def listing(db, query, workflows, *, project=None):
    view = query.get("view", "review")
    if view not in {"review", "history", "in_progress"} or set(query) - {
        "view",
        "workflow",
        "query",
        "cursor",
    }:
        raise store.Problem("invalid_query", 400)
    cursor = int(query.get("cursor", 0))
    if cursor < 0:
        raise store.Problem("invalid_cursor", 400)
    counts = {"review": 0, "in_progress": 0, "history": 0}
    page = []
    more = None
    for row in db.execute("SELECT rowid,id FROM requests ORDER BY rowid DESC"):
        registration = store.registration_for(db, row["id"])
        if project:
            state = project(row["id"], registration)
            if state is None:
                continue
        elif registration:
            continue
        else:
            state = store.read(db, row["id"])
        if query.get("workflow") and query["workflow"] != state["workflow"]["id"]:
            continue
        search = query.get("query", "").casefold()
        if (
            search
            and search
            not in canonical([state[k] for k in ("title", "reason", "items", "id")])
            .decode()
            .casefold()
        ):
            continue
        status = state["decision"]["status"]
        section = "history"
        if status == "pending":
            section = "review"
        elif status == "approved" and state["execution_status"] in {
            "waiting",
            "running",
            "uncertain",
            "not_started",
        }:
            section = "in_progress"
        counts[section] += 1
        if section == view and (not cursor or row["rowid"] <= cursor) and more is None:
            if (
                len(page) == 50
                or len(canonical(page)) + len(canonical(state)) > MAX_BYTES - 4096
            ):
                more = str(row["rowid"])
            else:
                page.append(state)
    return {
        "requests": page,
        "counts": counts,
        "workflows": workflows,
        "next_cursor": more,
    }


def application(config, registry=None, *, isolated=False, adapters=None, push=None):
    registry = registry or Registry()
    db_path = config["database"]
    pickup_origin = config.get("pickup_origin")
    if pickup_origin is not None and (
        not isinstance(pickup_origin, str)
        or not re.fullmatch(
            r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){2}ts\.net",
            pickup_origin,
        )
    ):
        raise ValueError("Expected pickup_origin https://machine.tailnet.ts.net")
    if isolated and set(config) != {
        "database",
        "owner_subject",
        "bff_token",
        "bff_signing_key",
    }:
        raise ValueError("Unexpected isolated broker configuration")
    roles = ("bff",) if isolated else ("producer", "bff", "executor")
    secrets = [config[r + "_token"] for r in roles] + [config["bff_signing_key"]]
    if len(set(secrets)) != len(secrets) or any(
        len(v) < 32 or not v.isascii() for v in secrets
    ):
        raise ValueError(
            "Each principal and the BFF attestation require independent secrets"
        )
    subject = (
        None
        if isolated and config["owner_subject"] is None
        else actor_id(config["owner_subject"])
    )
    signing = None if isolated else private_key(config["receipt_private_key"])
    store.initialize(db_path)

    def authorize(req, role):
        if not hmac.compare_digest(
            req.headers.get("authorization", "").encode(),
            ("Bearer " + config[role + "_token"]).encode(),
        ):
            raise store.Problem("unauthorized", 401)

    async def endpoint(req: Request):
        path = req.url.path
        if path.startswith(PREFIX + "/submissions"):
            role = "producer"
        elif path.startswith(PREFIX + "/attempts/"):
            role = "executor"
        elif path == DECISIONS or req.method == "GET":
            role = "bff"
        else:
            role = "executor"
        authorize(req, role)
        raw = bytearray()
        if req.method == "POST":
            if req.headers.get("content-type", "").split(";")[0] != "application/json":
                raise store.Problem("invalid_content_type", 415)
            async for part in req.stream():
                if len(raw) + len(part) > MAX_BYTES:
                    raise store.Problem("request_too_large", 413)
                raw.extend(part)
        with store.transaction(db_path) as db:
            if path == DECISIONS:
                if subject is None:
                    raise store.Problem("owner_enrollment_pending", 403)
                jti = human(
                    req.headers.get("x-workday-human-attestation", ""),
                    config["bff_signing_key"],
                    subject,
                    bytes(raw),
                )
                decision = Decision.model_validate_json(raw)
                if store.registration_for(db, decision.id):
                    raise store.Problem("not_found", 404)
                if req.headers.get("idempotency-key") != str(decision.idempotency_key):
                    raise store.Problem("invalid_idempotency_key", 400)
                result = {
                    "request": store.decide(
                        db, decision, role, subject, jti, bytes(raw)
                    )
                }
            elif path == PREFIX + "/submissions" and req.method == "POST":
                registration, submission = registry.resolve(json.loads(raw), role)
                result = {
                    "request": store.submit(
                        db, submission, role, registration, pickup_origin=pickup_origin
                    )
                }
            elif req.method == "GET" and role == "executor":
                result = store.attempt_state(
                    db, str(UUID(req.path_params["attempt"])), role
                )
            elif req.method == "GET":
                rid = req.path_params.get("rid")
                if rid and store.registration_for(db, rid):
                    raise store.Problem("not_found", 404)
                result = (
                    {"request": store.read(db, rid)}
                    if rid
                    else listing(
                        db,
                        req.query_params,
                        [w.definition for w in registry.entries.values()],
                    )
                )
                if (
                    role == "producer"
                    and result["request"]["requested_by"]["id"] != role
                ):
                    raise store.Problem("not_found", 404)
            elif path in (PREFIX + "/claims", PREFIX + "/claims/batch"):
                target = None
                if path.endswith("/batch"):
                    target = BatchClaim.model_validate_json(raw)
                elif json.loads(raw) != {}:
                    raise store.Problem("invalid_claim", 400)
                claim = store.claim(db, role, registry, target=target)
                result = {"claim": None}
                if claim:
                    state, item, attempt, manifest = claim
                    result = {
                        "claim": {
                            "manifest": json.loads(manifest),
                            "receipt": sign_receipt(
                                config, signing, state, item, attempt
                            ),
                        }
                    }
            else:
                data = json.loads(raw)
                attempt = str(UUID(req.path_params["attempt"]))
                if req.path_params["operation"] == "custody":
                    return JSONResponse(
                        store.record_custody(db, attempt, role, data),
                        headers={"Cache-Control": "no-store"},
                    )
                if req.path_params["operation"] == "reconcile":
                    result = store.reconcile(db, attempt, role, data)
                    return JSONResponse(result, headers={"Cache-Control": "no-store"})
                if req.path_params["operation"] == "start" and data == {}:
                    outcome = "started"
                elif (
                    req.path_params["operation"] == "result"
                    and isinstance(data, dict)
                    and set(data) == {"status"}
                    and data["status"] in ("succeeded", "failed", "uncertain")
                ):
                    outcome = data["status"]
                else:
                    raise store.Problem("invalid_transition", 400)
                store.transition(db, attempt, role, outcome)
                result = {"attempt_id": attempt, "status": outcome}
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    async def handle(req):
        try:
            return await endpoint(req)
        except (
            ValueError,
            ValidationError,
            ToolError,
            TypeError,
            KeyError,
            AttributeError,
        ):
            error = store.Problem("invalid_request", 422)
        except store.Problem as exc:
            error = exc
        return JSONResponse(
            {"error": {"code": error.code, "message": error.code.replace("_", " ")}},
            status_code=error.status,
            headers={"Cache-Control": "no-store"},
        )

    routes = [
        (PREFIX + "/requests", "GET"),
        (PREFIX + "/requests/{rid}", "GET"),
        (DECISIONS, "POST"),
    ]
    if not isolated:
        routes += [
            (PREFIX + "/submissions", "POST"),
            (PREFIX + "/submissions/{rid}", "GET"),
            (PREFIX + "/claims", "POST"),
            (PREFIX + "/claims/batch", "POST"),
            (PREFIX + "/attempts/{attempt}/{operation}", "POST"),
            (PREFIX + "/attempts/{attempt}", "GET"),
        ]
    endpoints = [Route(path, handle, methods=[method]) for path, method in routes]
    lifespan = None
    if not isolated and "approval_hub" in config:
        from .hub_v2 import Hub

        hub = Hub(config, signing, secrets, adapters, push)
        endpoints.extend(hub.routes())
        lifespan = hub.lifespan
    return Starlette(routes=endpoints, lifespan=lifespan)


def main():
    parser = argparse.ArgumentParser(
        description="Serve the Workday approval broker on loopback"
    )
    parser.add_argument("--config", required=True)
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    os.umask(0o077)
    uvicorn.run(
        application(protected_config(args.config)),
        host="127.0.0.1",
        port=args.port,
        access_log=False,
    )
