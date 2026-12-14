"""Opt-in v2 approval routes. Decisions and host grants are distinct ledger entries."""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Literal
from uuid import UUID

from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field, StrictInt
from starlette.background import BackgroundTask
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import dispatch, store
from .broker import listing
from .dispatch import PREFIX
from .protocol import (
    MAX_BYTES,
    Decision,
    Model,
    canonical,
    digest,
    execution_order,
    now,
)
from .registrations import GAMCP, Catalog, Hash, Transition
from .security import human

DECIDE = PREFIX + "/human-decisions"
AUTHORIZE = PREFIX + "/execution-authorizations"


class HumanDecision(Decision):
    execution_intent: Literal["approve_only", "execute_now"]


class Selection(Model):
    selected_item_ids: list[str] = Field(max_length=30)


class Execute(Selection):
    id: str
    expected_revision: StrictInt
    manifest_sha256: Hash
    idempotency_key: UUID


def response(payload, *, status=200, background=None):
    return JSONResponse(
        payload,
        status_code=status,
        headers={"Cache-Control": "no-store"},
        background=background,
    )


async def body(req):
    if req.method != "POST":
        return b""
    if req.headers.get("content-type", "").split(";")[0] != "application/json":
        raise store.Problem("invalid_content_type", 415)
    raw = bytearray()
    async for part in req.stream():
        if len(raw) + len(part) > MAX_BYTES:
            raise store.Problem("request_too_large", 413)
        raw.extend(part)
    return bytes(raw)


def discovery(db, entries):
    workflows = []
    integrations = {}
    for entry in entries.values():
        if entry.status(db) != "enabled":
            continue
        r = entry.policy
        work = dict(
            entry.definition,
            tenant=r.tenant,
            integration_id=r.integration_id,
            integration_name=r.integration_name,
            actions=r.actions,
            executable_actions=r.executable_actions,
            status="enabled",
        )
        workflows.append(work)
        integration = integrations.setdefault(
            (r.tenant, r.integration_id),
            {
                "id": r.integration_id,
                "name": r.integration_name,
                "tenant": r.tenant,
                "workflows": [],
            },
        )
        integration["workflows"].append(work)
    return {"workflows": workflows, "integrations": list(integrations.values())}


def get_entry(entries, sha):
    if sha not in entries:
        raise store.Problem("not_found", 404)
    return entries[sha]


def projection(db, entry, state):
    raw = db.execute(
        "SELECT manifest FROM requests WHERE id=?", (state["id"],)
    ).fetchone()[0]
    sub = entry.adapter.workflow.parse(json.loads(raw))
    items, expiry = entry.inspect(sub)
    if (
        digest(raw) != state["manifest_sha256"]
        or str(sub.id) != state["id"]
        or canonical(sub.model_dump(mode="json")) != raw
        or expiry.isoformat() != state["expires_at"]
        or state["workflow"] != entry.definition
        or sub.reason != state["reason"]
        or len(items) != len(state["items"])
    ):
        raise store.Problem("invalid_manifest")
    for derived, item in zip(items, state["items"]):
        review = dict(item, execution={"status": "not_started"})
        # The broker alone appends this pinned, display-only custody link.
        if entry.adapter == GAMCP:
            review["fields"] = [
                f for f in review["fields"] if f["id"] != "password_pickup"
            ]
        if canonical(derived) != canonical(review):
            raise store.Problem("review_changed")
    return sub, items


def eligible(entry, sub, items, selected):
    actions = {i["id"]: i["action"] for i in items}
    if (
        not selected
        or len(set(selected)) != len(selected)
        or any(actions.get(k) not in entry.policy.executable_actions for k in selected)
    ):
        return False
    try:
        execution_order({i["id"]: i["depends_on"] for i in items}, selected)
        if entry.adapter.check_selection(sub, items, selected) is not None:
            return False
    except (ValueError, ToolError):
        return False
    return True


def capabilities(db, entry, state, authorization, selection=None):
    pending = state["decision"]["status"] == "pending"
    approved = state["decision"]["status"] == "approved"
    active = (
        entry.status(db) == "enabled"
        and not authorization
        and (pending or approved)
        and int(datetime.fromisoformat(state["expires_at"]).timestamp())
        > int(now().timestamp())
    )
    result = {
        "approve": active and pending,
        "reject": active and pending,
        "approve_and_execute": False,
        "execute": False,
        "executable_item_ids": [],
    }
    if not active:
        return result
    sub, items = projection(db, entry, state)
    dependencies = {i["id"]: i["depends_on"] for i in items}
    approved_ids = state["decision"]["selected_item_ids"]
    if selection is not None:
        valid = bool(selection) and len(set(selection)) == len(selection)
        try:
            execution_order(dependencies, selection)
        except ValueError:
            valid = False
        result["approve"] &= valid
    if not entry.policy.executable_actions:
        return result
    if approved:
        if (selection is None or selection == approved_ids) and eligible(
            entry, sub, items, approved_ids
        ):
            result.update(execute=True, executable_item_ids=approved_ids)
    else:
        # A button may be offered for an executable subset even in a mixed batch.
        order = execution_order(dependencies, list(dependencies))
        for key in dependencies:
            closure = {key}
            for candidate in reversed(order):
                if candidate in closure:
                    closure.update(dependencies[candidate])
            if eligible(entry, sub, items, [k for k in dependencies if k in closure]):
                result["executable_item_ids"].append(key)
        result["approve_and_execute"] = (
            bool(result["executable_item_ids"])
            if selection is None
            else eligible(entry, sub, items, selection)
        )
    return result


def view(db, entry, state):
    auth = dispatch.summary(db, state)
    r = entry.policy
    return dict(
        state,
        tenant=r.tenant,
        integration_id=r.integration_id,
        integration_name=r.integration_name,
        execution_authorization=auth,
        capabilities=capabilities(db, entry, state, auth),
    )


class Hub:
    def __init__(self, config, signing, secrets, adapters, push):
        self.catalog = Catalog(
            config, secrets, (GAMCP,) if adapters is None else adapters
        )
        self.config = config
        self.signing = signing
        self.path = config["database"]
        self.push = push or dispatch.push
        self.queues = {
            e.policy.executor: asyncio.Lock() for e in self.catalog.entries.values()
        }
        with store.transaction(self.path) as db:
            dispatch.initialize(db)

    @asynccontextmanager
    async def lifespan(self, app):
        # A single broker owns the local SQLite primary. Recovery examines it once.
        with store.transaction(self.path) as db:
            for row in db.execute(
                "SELECT * FROM hub_outbox WHERE status='dispatched'"
            ).fetchall():
                db.execute(
                    "UPDATE hub_outbox SET status='uncertain' WHERE id=?", (row["id"],)
                )
                store.event(
                    db,
                    row["request_id"],
                    "execution",
                    "broker",
                    f"Dispatch interrupted ({row['id']})",
                )
            queued = [
                row[0]
                for row in db.execute("SELECT id FROM hub_outbox WHERE status='queued'")
            ]

        async def recover():
            for key in queued:
                await dispatch.deliver(self, key)

        task = asyncio.create_task(recover())
        try:
            yield
        finally:
            await task

    def routes(self):
        routes = [
            ("GET", "/workflows", ("producer", "bff", "executor", "admin")),
            ("GET", "/integrations", ("producer", "bff", "executor", "admin")),
            ("GET", "/admin/registrations", ("admin",)),
            ("POST", "/admin/registrations", ("admin",)),
            ("GET", "/admin/registrations/{sha}/events", ("admin",)),
            ("POST", "/admin/dispatches/{key}/deliver", ("admin",)),
            ("GET", "/requests", ("bff",)),
            ("GET", "/requests/{rid}", ("bff",)),
            ("POST", "/requests/{rid}/capabilities", ("bff",)),
            ("POST", "/human-decisions", ("bff",)),
            ("POST", "/execution-authorizations", ("bff",)),
            ("POST", "/submissions", ("producer",)),
            ("GET", "/submissions/{rid}", ("producer",)),
            ("POST", "/claims/batch", ("executor",)),
            ("GET", "/attempts/{attempt}", ("executor",)),
            ("POST", "/attempts/{attempt}/{operation}", ("executor",)),
        ]
        return [
            Route(PREFIX + path, self.handler(roles), methods=[method])
            for method, path, roles in routes
        ]

    def handler(self, roles):
        async def handle(req):
            try:
                name, user = self.catalog.authenticate(req, *roles)
                raw = await body(req)
                entries = self.catalog.scoped(name, user.role)
                with store.transaction(self.path) as db:
                    return self.endpoint(db, req, raw, name, user, entries)
            except store.Problem as exc:
                error = exc
            except (
                ValueError,
                TypeError,
                KeyError,
                ToolError,
                AttributeError,
                RecursionError,
            ):
                error = store.Problem("invalid_request", 422)
            return response(
                {
                    "error": {
                        "code": error.code,
                        "message": error.code.replace("_", " "),
                    }
                },
                status=error.status,
            )

        return handle

    def require_execution(self, db, entry, state):
        entry.require_enabled(db)
        if datetime.fromisoformat(state["expires_at"]) <= now():
            raise store.Problem("approval_expired")
        decision = state["decision"]
        if (
            decision["status"] != "approved"
            or decision["by"]["id"] != self.catalog.subject
        ):
            raise store.Problem("approval_required")
        sub, items = projection(db, entry, state)
        if not eligible(entry, sub, items, decision["selected_item_ids"]):
            raise store.Problem("execution_forbidden", 403)

    def decision(self, db, req, raw, name, user, entries):
        path = req.url.path
        subject = self.catalog.subject
        attestations = req.headers.getlist("x-workday-human-attestation")
        if len(attestations) != 1:
            raise store.Problem("invalid_attestation", 403)
        jti = human(
            attestations[0],
            user.signing_key,
            subject,
            raw,
            path=path,
        )
        data = (HumanDecision if path == DECIDE else Execute).model_validate_json(raw)
        if req.headers.getlist("idempotency-key") != [str(data.idempotency_key)]:
            raise store.Problem("invalid_idempotency_key", 400)
        entry = get_entry(entries, store.registration_for(db, data.id))
        principal = "hub:" + name + ":" + subject
        existing = store.replayed(db, data, principal, jti, raw)
        if existing:
            return response({"request": view(db, entry, existing)})
        entry.require_enabled(db)
        if path == DECIDE:
            execute = data.execution_intent == "execute_now"
            if execute and data.decision != "approved":
                raise store.Problem("invalid_execution_intent", 422)
            state = store.apply_decision(db, data, subject)
        else:
            execute = True
            state = store.read(db, data.id)
            if (
                state["revision"] != data.expected_revision
                or state["manifest_sha256"] != data.manifest_sha256
            ):
                raise store.Problem("revision_conflict")
            if state["decision"]["selected_item_ids"] != data.selected_item_ids:
                raise store.Problem("selection_conflict")
        task = None
        if execute:
            if dispatch.summary(db, state):
                raise store.Problem("execution_already_authorized")
            self.require_execution(db, entry, state)
            key = dispatch.enqueue(db, entry, state, subject)
            task = BackgroundTask(dispatch.deliver, self, key)
        return response(
            {"request": view(db, entry, store.read(db, data.id))}, background=task
        )

    def admin(self, db, req, raw, name, entries):
        if "key" in req.path_params:
            key = str(UUID(req.path_params["key"]))
            row = db.execute("SELECT * FROM hub_outbox WHERE id=?", (key,)).fetchone()
            if not row or row["status"] != "queued" or json.loads(raw) != {}:
                raise store.Problem("dispatch_unavailable")
            entry = get_entry(entries, row["registration"])
            self.require_execution(db, entry, store.read(db, row["request_id"]))
            store.event(
                db,
                row["request_id"],
                "execution",
                name,
                f"Queued dispatch requested ({key})",
            )
            return response(
                {"authorization_id": key},
                background=BackgroundTask(dispatch.deliver, self, key),
            )
        if "sha" in req.path_params:
            entry = get_entry(entries, req.path_params["sha"])
            rows = db.execute(
                "SELECT type,at,actor,label FROM events WHERE request_id=? ORDER BY seq",
                (entry.sha,),
            )
            return response({"events": [dict(row) for row in rows]})
        if req.method == "POST":
            data = Transition.model_validate_json(raw)
            entry = get_entry(entries, data.registration_sha256)
            entry.transition(db, name, data.status)
            return response({"registration": entry.admin_view(db)})
        return response({"registrations": [e.admin_view(db) for e in entries.values()]})

    def attempt(self, db, req, raw, name, entries):
        attempt = str(UUID(req.path_params["attempt"]))
        owner = "hub:" + name
        info = store.attempt_state(db, attempt, owner)
        entry = get_entry(entries, store.registration_for(db, info["request_id"]))
        if req.method != "POST":
            return response(info)
        op = req.path_params["operation"]
        data = json.loads(raw)
        if op == "reconcile":
            return response(store.reconcile(db, attempt, owner, data))
        if op == "custody" and entry.adapter == GAMCP:
            return response(store.record_custody(db, attempt, owner, data))
        if op == "start":
            start = dispatch.Start.model_validate(data)
            state = store.read(db, info["request_id"])
            self.require_execution(db, entry, state)
            grant = dispatch.load(db, entry, state, start.authorization_id)
            if info["proposal_id"] not in grant["selected_item_ids"]:
                raise store.Problem("selection_conflict")
            outcome = "started"
        elif (
            op == "result"
            and isinstance(data, dict)
            and set(data) == {"status"}
            and data["status"] in ("succeeded", "failed", "uncertain")
        ):
            outcome = data["status"]
        else:
            raise store.Problem("invalid_transition", 400)
        store.transition(db, attempt, owner, outcome)
        return response({"attempt_id": attempt, "status": outcome})

    def endpoint(self, db, req, raw, name, user, entries):
        path = req.url.path
        if path in (PREFIX + "/workflows", PREFIX + "/integrations"):
            key = path.split("/")[-1]
            return response({key: discovery(db, entries)[key]})
        if user.role == "admin":
            return self.admin(db, req, raw, name, entries)
        if path in (DECIDE, AUTHORIZE):
            return self.decision(db, req, raw, name, user, entries)
        if "attempt" in req.path_params:
            return self.attempt(db, req, raw, name, entries)
        if user.role == "executor":
            target = dispatch.Claim.model_validate_json(raw)
            rid = str(target.request_id)
            entry = get_entry(entries, store.registration_for(db, rid))
            return response(
                dispatch.claim(self, db, entry, store.read(db, rid), target)
            )
        if path == PREFIX + "/requests":

            def scoped(rid, sha):
                return (
                    view(db, entries[sha], store.read(db, rid))
                    if sha in entries
                    else None
                )

            workflows = list(
                {
                    (e.policy.workflow, e.policy.workflow_version): e.definition
                    for e in entries.values()
                    if e.status(db) == "enabled"
                }.values()
            )
            return response(listing(db, req.query_params, workflows, project=scoped))
        if path == PREFIX + "/submissions":
            wire = json.loads(raw)
            matches = [
                e
                for e in entries.values()
                if (e.policy.workflow, e.policy.workflow_version)
                == (wire["workflow"], wire["workflow_version"])
                and wire.get("tenant", e.policy.tenant) == e.policy.tenant
            ]
            if len(matches) != 1:
                raise store.Problem("workflow_unavailable", 403)
            entry = matches[0]
            entry.require_enabled(db)
            sub = entry.adapter.workflow.parse(wire)
            state = store.submit(
                db,
                sub,
                name,
                entry,
                pickup_origin=self.config.get("pickup_origin"),
                hub_registration=entry.sha,
            )
        else:
            rid = req.path_params["rid"]
            entry = get_entry(entries, store.registration_for(db, rid))
            state = store.read(db, rid)
            if req.method == "POST":
                selection = Selection.model_validate_json(raw)
                caps = capabilities(
                    db,
                    entry,
                    state,
                    dispatch.summary(db, state),
                    selection.selected_item_ids,
                )
                return response({"capabilities": caps})
        return response({"request": view(db, entry, state)})
