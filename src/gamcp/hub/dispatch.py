"""One durable grant per request. Deliver once after commit, never retry ambiguous sends."""

import json
import time
from datetime import datetime
from uuid import UUID, uuid4

import httpx
import jwt
from pydantic import StrictInt

from . import store
from .protocol import ISSUER, BatchClaim, BatchTarget, Model, canonical, digest, now
from .registrations import Hash
from .security import public_key

PREFIX = "/api/approvals/v2"
DISPATCH = PREFIX + "/dispatch"
GRANT = "workday-authorization+jwt"
RECEIPT = "workday-execution-v2+jwt"


class Claim(BatchClaim):
    authorization_id: UUID


class Start(Model):
    authorization_id: UUID


class Grant(BatchTarget):
    authorization_id: UUID
    registration_sha256: Hash
    iss: str
    sub: str
    aud: str
    tenant: str
    workflow: str
    workflow_version: str
    policy_version: str
    integration_id: str
    executor: str
    revision: StrictInt
    iat: StrictInt
    exp: StrictInt


class Receipt(Grant):
    item_id: UUID
    attempt_id: UUID


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS hub_outbox(
        id TEXT PRIMARY KEY, request_id TEXT UNIQUE NOT NULL, registration TEXT NOT NULL,
        created_at TEXT NOT NULL, authorization BLOB NOT NULL, status TEXT NOT NULL)""")


def fields(entry, state, authorization_id, issued):
    r = entry.policy
    decision = state["decision"]
    return {
        "iss": ISSUER,
        "sub": decision["by"]["id"],
        "aud": r.audience,
        "tenant": r.tenant,
        "workflow": r.workflow,
        "workflow_version": r.workflow_version,
        "policy_version": r.policy_version,
        "integration_id": r.integration_id,
        "registration_sha256": entry.sha,
        "executor": r.executor,
        "authorization_id": authorization_id,
        "revision": state["revision"],
        "request_id": state["id"],
        "manifest_sha256": state["manifest_sha256"],
        "selected_item_ids": decision["selected_item_ids"],
        "iat": issued,
        "exp": int(datetime.fromisoformat(state["expires_at"]).timestamp()),
    }


def enqueue(db, entry, state, subject):
    key = str(uuid4())
    created = now()
    grant = fields(entry, state, key, int(created.timestamp()))
    if not 0 < grant["exp"] - grant["iat"] <= 1800:
        raise store.Problem("approval_expired")
    db.execute(
        "INSERT INTO hub_outbox VALUES(?,?,?,?,?,'queued')",
        (key, state["id"], entry.sha, created.isoformat(), canonical(grant)),
    )
    store.event(db, state["id"], "execution", subject, f"Execution authorized ({key})")
    return key


def summary(db, state):
    row = db.execute(
        "SELECT * FROM hub_outbox WHERE request_id=?", (state["id"],)
    ).fetchone()
    if not row:
        return None
    status = row["status"]
    if state["execution_status"] == "uncertain":
        status = "uncertain"
    elif state["execution_status"] in (
        "succeeded",
        "failed",
        "partially_succeeded",
        "skipped",
    ):
        status = "completed"
    return {
        "id": row["id"],
        "status": status,
        "by": json.loads(row["authorization"])["sub"],
        "at": row["created_at"],
        "expires_at": state["expires_at"],
    }


def load(db, entry, state, key, *, queued=False):
    row = db.execute(
        "SELECT * FROM hub_outbox WHERE request_id=? AND id=?", (state["id"], str(key))
    ).fetchone()
    expected = "queued" if queued else "dispatched"
    if not row or row["status"] != expected or row["registration"] != entry.sha:
        raise store.Problem("authorization_unavailable")
    grant = json.loads(row["authorization"])
    if (
        state["decision"]["status"] != "approved"
        or canonical(fields(entry, state, str(key), grant["iat"]))
        != row["authorization"]
        or int(time.time()) >= grant["exp"]
    ):
        raise store.Problem("invalid_authorization")
    return grant


def sign(config, signing, claims, typ):
    return jwt.encode(
        claims, signing, algorithm="EdDSA", headers={"typ": typ, "kid": config["kid"]}
    )


def verify(token, config, typ):
    """Worker-side verification also requires administrator-pinned grant context."""
    header = jwt.get_unverified_header(token)
    kid = header.get("kid")
    if (
        not isinstance(kid, str)
        or kid not in config["trusted_keys"]
        or header != {"typ": typ, "alg": "EdDSA", "kid": kid}
    ):
        raise ValueError("Untrusted authorization")
    pins = config["dispatch"]
    claims = jwt.decode(
        token,
        public_key(config["trusted_keys"][kid]),
        algorithms=["EdDSA"],
        issuer=ISSUER,
        audience=pins["audience"],
        options={"strict_aud": True},
    )
    model = Grant if typ == GRANT else Receipt
    parsed = model.model_validate(claims)
    if (
        canonical(claims) != canonical(parsed.model_dump(mode="json"))
        or parsed.sub != config["owner_subject"]
        or parsed.sub != pins["execution_subject"]
        or parsed.revision != 1
        or not 0 < parsed.exp - parsed.iat <= 1800
        or any(
            claims[k] != pins[k]
            for k in (
                "registration_sha256",
                "tenant",
                "workflow",
                "workflow_version",
                "policy_version",
                "integration_id",
                "executor",
            )
        )
    ):
        raise ValueError("Invalid authorization scope")
    if typ == RECEIPT:
        grant = {k: claims[k] for k in Grant.model_fields}
        if (
            grant != config["active_grant"]
            or claims["item_id"] not in grant["selected_item_ids"]
        ):
            raise ValueError("Unexpected grant")
    return claims


async def push(principal, token, key):
    async with (
        httpx.AsyncClient(
            timeout=httpx.Timeout(300, connect=5),
            trust_env=False,
            follow_redirects=False,
        ) as client,
        client.stream(
            "POST",
            principal.dispatch_origin + DISPATCH,
            json={"authorization": token},
            headers={"Authorization": "Bearer " + principal.dispatch_token},
        ) as response,
    ):
        raw = bytearray()
        async for chunk in response.aiter_bytes():
            if len(raw) + len(chunk) > 1024:
                raise ValueError("Oversized dispatch response")
            raw.extend(chunk)
        if response.status_code != 200 or json.loads(raw) != {
            "authorization_id": key,
            "status": "completed",
        }:
            raise ValueError("Dispatch unconfirmed")


async def deliver(hub, key):
    with store.transaction(hub.path) as db:
        row = db.execute(
            "SELECT registration FROM hub_outbox WHERE id=? AND status='queued'", (key,)
        ).fetchone()
        if not row or row[0] not in hub.catalog.entries:
            return
        executor = hub.catalog.entries[row[0]].policy.executor
    # Leave subsequent events durably queued until this executor is free.
    async with hub.queues[executor]:
        await _deliver(hub, key)


async def _deliver(hub, key):
    try:
        with store.transaction(hub.path) as db:
            row = db.execute(
                "SELECT * FROM hub_outbox WHERE id=? AND status='queued'", (key,)
            ).fetchone()
            if not row:
                return
            entry = hub.catalog.entries[row["registration"]]
            state = store.read(db, row["request_id"])
            hub.require_execution(db, entry, state)
            grant = load(db, entry, state, key, queued=True)
            token = sign(hub.config, hub.signing, grant, GRANT)
            db.execute("UPDATE hub_outbox SET status='dispatched' WHERE id=?", (key,))
            store.event(
                db, state["id"], "execution", "broker", f"Dispatch reserved ({key})"
            )
        # Never hold a broker transaction across the executor callback.
        await hub.push(hub.catalog.principals[entry.policy.executor], token, key)
        with store.transaction(hub.path) as db:
            if store.read(db, state["id"])["execution_status"] != "succeeded":
                raise ValueError("Missing outcomes")
            db.execute("UPDATE hub_outbox SET status='completed' WHERE id=?", (key,))
            store.event(
                db, state["id"], "execution", "broker", f"Dispatch completed ({key})"
            )
    except Exception:  # noqa: BLE001 - Lost replies and interrupted batches require manual investigation.
        with store.transaction(hub.path) as db:
            row = db.execute("SELECT * FROM hub_outbox WHERE id=?", (key,)).fetchone()
            if row and row["status"] == "dispatched":
                db.execute(
                    "UPDATE hub_outbox SET status='uncertain' WHERE id=?", (key,)
                )
                store.event(
                    db,
                    row["request_id"],
                    "execution",
                    "broker",
                    f"Dispatch unconfirmed ({key})",
                )


def claim(hub, db, entry, state, target):
    hub.require_execution(db, entry, state)
    grant = load(db, entry, state, target.authorization_id)
    if target.selected_item_ids != grant["selected_item_ids"]:
        raise store.Problem("selection_conflict")
    key = store.next_batch_item(state, target)
    if (
        not key
        or db.execute(
            "SELECT 1 FROM attempts WHERE request_id=? AND item=?", (state["id"], key)
        ).fetchone()
    ):
        return {"claim": None}
    item = next(i for i in state["items"] if i["id"] == key)
    _, _, attempt, manifest = store.reserve(
        db, state, item, "hub:" + entry.policy.executor
    )
    if digest(manifest) != grant["manifest_sha256"]:
        raise store.Problem("invalid_manifest")
    receipt = sign(
        hub.config,
        hub.signing,
        {**grant, "item_id": key, "attempt_id": attempt},
        RECEIPT,
    )
    return {"claim": {"manifest": json.loads(manifest), "receipt": receipt}}
