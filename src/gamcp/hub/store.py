"""One SQLite primary serializes decisions, claims, starts and result receipts."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from uuid import uuid4

from .protocol import WORKFLOW, canonical, digest, execution_order, now


class Problem(Exception):
    def __init__(self, code, status=409):
        self.code = code
        self.status = status
        super().__init__(code)


@contextmanager
def transaction(path):
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def initialize(path):
    with transaction(path) as db:
        for sql in (
            "CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY, manifest BLOB NOT NULL, state TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS hub_requests(request_id TEXT PRIMARY KEY, registration TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY, request_id TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS decisions(principal TEXT, key TEXT, fingerprint TEXT, request_id TEXT, PRIMARY KEY(principal,key))",
            "CREATE TABLE IF NOT EXISTS attestations(jti TEXT PRIMARY KEY, principal TEXT, key TEXT, fingerprint TEXT)",
            "CREATE TABLE IF NOT EXISTS attempts(id TEXT PRIMARY KEY, request_id TEXT, item TEXT, owner TEXT, until_at TEXT, status TEXT)",
            "CREATE INDEX IF NOT EXISTS attempts_by_item ON attempts(request_id,item,status)",
            "CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, request_id TEXT, type TEXT, at TEXT, actor TEXT, label TEXT)",
            "CREATE TABLE IF NOT EXISTS custody_reports(attempt TEXT, status TEXT, PRIMARY KEY(attempt,status))",
            "CREATE INDEX IF NOT EXISTS events_by_request ON events(request_id,seq)",
        ):
            db.execute(sql)


def event(db, rid, kind, who, label):
    db.execute(
        "INSERT INTO events(request_id,type,at,actor,label) VALUES(?,?,?,?,?)",
        (rid, kind, now().isoformat(), who, label),
    )


def save(db, state):
    db.execute(
        "UPDATE requests SET state=? WHERE id=?", (canonical(state), state["id"])
    )


def registration_for(db, rid):
    row = db.execute(
        "SELECT registration FROM hub_requests WHERE request_id=?", (rid,)
    ).fetchone()
    return row[0] if row else None


def submit(
    db, sub, producer, registration, *, pickup_origin=None, hub_registration=None
):
    rid = str(sub.id)
    manifest = canonical(sub.model_dump(mode="json"))
    row = db.execute("SELECT manifest FROM requests WHERE id=?", (rid,)).fetchone()
    if row:
        if manifest != row[0] or registration_for(db, rid) != hub_registration:
            raise Problem("idempotency_conflict")
        return read(db, rid)
    items, expiry = registration.inspect(sub)
    # Pin the non-secret launcher in the original review, including on replay
    # after configuration changes. Only the custody journal determines readiness.
    if pickup_origin and registration.definition == WORKFLOW:
        for item in items:
            if item["action"] == "user.create":
                item["fields"].append(
                    {
                        "id": "password_pickup",
                        "label": "Collect temporary password after creation",
                        "kind": "link",
                        "value": f"{pickup_origin}/#{item['id']}",
                    }
                )
    state = {
        "id": rid,
        "workflow": registration.definition,
        "title": "Review " + registration.definition["label"],
        "reason": sub.reason,
        "scope": "work",
        "requested_by": {"id": producer, "label": producer},
        "revision": 1,
        "manifest_sha256": digest(manifest),
        "created_at": now().isoformat(),
        "expires_at": expiry.isoformat(),
        "decision": {"status": "pending", "selected_item_ids": []},
        "execution_status": "not_started",
        "items": items,
    }
    if expiry <= now():
        raise Problem("approval_expired")
    if len(canonical(state)) > 220_000 or len(manifest) > 220_000:
        raise Problem("request_too_large", 413)
    try:
        db.executemany(
            "INSERT INTO artifacts VALUES(?,?)", [(it["id"], rid) for it in items]
        )
    except sqlite3.IntegrityError:
        raise Problem("native_proposal_already_submitted") from None
    db.execute("INSERT INTO requests VALUES(?,?,?)", (rid, manifest, canonical(state)))
    if hub_registration:
        db.execute("INSERT INTO hub_requests VALUES(?,?)", (rid, hub_registration))
    event(db, rid, "submitted", producer, "Request prepared")
    return read(db, rid)


def aggregate(state):
    selected = set(state["decision"]["selected_item_ids"])
    statuses = {i["execution"]["status"] for i in state["items"] if i["id"] in selected}
    if "uncertain" in statuses:
        return "uncertain"
    if statuses == {"succeeded"}:
        return "succeeded"
    if statuses <= {"failed", "skipped", "succeeded"}:
        if "succeeded" in statuses:
            return "partially_succeeded"
        return "failed" if "failed" in statuses else "skipped"
    if statuses == {"not_started"}:
        return "waiting"
    return "running"


def read(db, rid):
    row = db.execute("SELECT state FROM requests WHERE id=?", (rid,)).fetchone()
    if not row:
        raise Problem("not_found", 404)
    state = json.loads(row[0])
    previous = canonical(state)
    expired = datetime.fromisoformat(state["expires_at"]) <= now()
    decision = state["decision"]
    if expired and decision["status"] == "pending":
        decision["status"] = "expired"
        event(db, rid, "expired", "broker", "Proposal expired")
    if decision["status"] == "approved":
        by_id = {i["id"]: i for i in state["items"]}
        for item in state["items"]:
            key = item["id"]
            status = item["execution"]["status"]
            if status in {"claimed", "started"}:
                attempt = db.execute(
                    "SELECT * FROM attempts WHERE request_id=? AND item=? AND status=?",
                    (rid, key, status),
                ).fetchone()
                if datetime.fromisoformat(attempt["until_at"]) <= now() or (
                    expired and status == "claimed"
                ):
                    status = "not_started" if status == "claimed" else "uncertain"
                    db.execute(
                        "UPDATE attempts SET status=? WHERE id=?",
                        (status, attempt["id"]),
                    )
                    item["execution"] = (
                        {"status": status, "reference": attempt["id"]}
                        if status == "uncertain"
                        else {"status": status}
                    )
                    event(
                        db,
                        rid,
                        "execution",
                        "broker",
                        f"{key} {status} (attempt {attempt['id']})",
                    )
        # A chain may appear in any order in the signed manifest.
        for _ in state["items"]:
            changed = False
            for item in state["items"]:
                if (
                    item["execution"]["status"] == "not_started"
                    and item["id"] in decision["selected_item_ids"]
                ):
                    blocked = any(
                        by_id[k]["execution"]["status"] in {"failed", "skipped"}
                        for k in item["depends_on"]
                    )
                    if expired or blocked:
                        item["execution"] = {"status": "skipped"}
                        event(db, rid, "execution", "broker", f"{item['id']} skipped")
                        changed = True
            if not changed:
                break
        state["execution_status"] = aggregate(state)
    if previous != canonical(state):
        save(db, state)
    rows = db.execute(
        "SELECT * FROM events WHERE request_id=? ORDER BY seq DESC LIMIT 250", (rid,)
    ).fetchall()
    state["events"] = [
        {
            "id": str(e["seq"]),
            "type": e["type"],
            "at": e["at"],
            "actor": e["actor"],
            "label": e["label"],
        }
        for e in reversed(rows)
    ]
    return state


def persist(db, state):
    save(db, {k: v for k, v in state.items() if k != "events"})


def replayed(db, decision, principal, jti, raw):
    rid, key = decision.id, str(decision.idempotency_key)
    attested_body = digest(raw)
    fingerprint = digest(canonical(decision.model_dump(mode="json", exclude_none=True)))
    replay = db.execute(
        "SELECT principal,key,fingerprint FROM attestations WHERE jti=?", (jti,)
    ).fetchone()
    if replay and tuple(replay) != (principal, key, attested_body):
        raise Problem("attestation_replay")
    if not replay:
        db.execute(
            "INSERT INTO attestations VALUES(?,?,?,?)",
            (jti, principal, key, attested_body),
        )
    recorded = db.execute(
        "SELECT fingerprint,request_id FROM decisions WHERE principal=? AND key=?",
        (principal, key),
    ).fetchone()
    if recorded:
        if recorded["fingerprint"] != fingerprint:
            raise Problem("idempotency_conflict")
        return read(db, recorded["request_id"])
    db.execute(
        "INSERT INTO decisions VALUES(?,?,?,?)", (principal, key, fingerprint, rid)
    )


def decide(db, decision, principal, subject, jti, raw):
    existing = replayed(db, decision, principal, jti, raw)
    if existing:
        return existing
    return apply_decision(db, decision, subject)


def apply_decision(db, decision, subject):
    rid = decision.id
    state = read(db, rid)
    if (
        state["revision"] != decision.expected_revision
        or state["manifest_sha256"] != decision.manifest_sha256
    ):
        raise Problem("revision_conflict")
    if state["decision"]["status"] == "expired":
        raise Problem("approval_expired")
    if state["decision"]["status"] != "pending":
        raise Problem("approval_not_pending")
    selected = set(decision.selected_item_ids)
    items = {i["id"]: i for i in state["items"]}
    if (
        len(selected) != len(decision.selected_item_ids)
        or (decision.decision == "approved") != bool(selected)
        or not selected <= items.keys()
    ):
        raise Problem("invalid_selection", 422)
    if any(not set(items[k]["depends_on"]) <= selected for k in selected):
        raise Problem("missing_dependency", 422)
    state["decision"] = {
        "status": decision.decision,
        "selected_item_ids": decision.selected_item_ids,
        "by": {"id": subject, "label": "Workday owner"},
        "at": now().isoformat(),
    }
    if decision.reason is not None:
        state["decision"]["reason"] = decision.reason
    if selected:
        state["execution_status"] = "waiting"
        for item in state["items"]:
            if item["id"] not in selected:
                item["execution"] = {"status": "skipped"}
    persist(db, state)
    event(db, rid, decision.decision, subject, "Human decision recorded")
    return read(db, rid)


def next_batch_item(state, target):
    if state["manifest_sha256"] != target.manifest_sha256 or set(
        state["decision"]["selected_item_ids"]
    ) != set(target.selected_item_ids):
        return None
    items = {item["id"]: item for item in state["items"]}
    order = execution_order(
        {key: item["depends_on"] for key, item in items.items()},
        target.selected_item_ids,
    )
    # A new invocation starts empty. It cannot advance a partially executed
    # request after a lost acknowledgement or competing manual execution.
    completed = target.completed_attempt_ids
    if len(completed) >= len(order):
        return None
    for key, attempt in zip(order, completed):
        if items[key]["execution"] != {
            "status": "succeeded",
            "reference": str(attempt),
        }:
            return None
    remaining = order[len(completed) :]
    if any(items[key]["execution"]["status"] != "not_started" for key in remaining):
        return None
    return remaining[0]


def claim(db, executor, registry, *, target=None):
    query = """SELECT id FROM requests WHERE json_extract(state,'$.decision.status')='approved'
        AND NOT EXISTS (SELECT 1 FROM hub_requests WHERE request_id=requests.id)"""
    if target:
        ids = db.execute(query + " AND id=?", (str(target.request_id),))
    else:
        ids = db.execute(query + " ORDER BY rowid")
    for row in ids:
        state = read(db, row["id"])
        next_item = next_batch_item(state, target) if target else None
        if target and not next_item:
            continue
        registration = registry.entries.get(
            (state["workflow"]["id"], state["workflow"]["version"])
        )
        if (
            not registration
            or registration.executor != executor
            or state["workflow"]["id"] != WORKFLOW["id"]
            or state["workflow"]["version"] != WORKFLOW["version"]
        ):
            continue
        succeeded = {
            i["id"] for i in state["items"] if i["execution"]["status"] == "succeeded"
        }
        for item in state["items"]:
            if (
                (not target or item["id"] == next_item)
                and item["id"] in state["decision"]["selected_item_ids"]
                and item["execution"]["status"] == "not_started"
                and set(item["depends_on"]) <= succeeded
            ):
                return reserve(db, state, item, executor)
    return None


def reserve(db, state, item, executor):
    attempt = str(uuid4())
    until = (now() + timedelta(seconds=90)).isoformat()
    db.execute(
        "INSERT INTO attempts VALUES(?,?,?,?,?,?)",
        (attempt, state["id"], item["id"], executor, until, "claimed"),
    )
    item["execution"] = {"status": "claimed", "reference": attempt}
    state["execution_status"] = aggregate(state)
    persist(db, state)
    event(db, state["id"], "claimed", executor, f"{item['id']} claimed")
    manifest = db.execute(
        "SELECT manifest FROM requests WHERE id=?", (state["id"],)
    ).fetchone()[0]
    return state, item["id"], attempt, manifest


def transition(db, attempt_id, executor, outcome):
    attempt = db.execute(
        "SELECT * FROM attempts WHERE id=? AND owner=?", (attempt_id, executor)
    ).fetchone()
    if not attempt:
        raise Problem("unknown_attempt", 404)
    state = read(db, attempt["request_id"])
    current = db.execute(
        "SELECT status FROM attempts WHERE id=?", (attempt_id,)
    ).fetchone()[0]
    item = next(i for i in state["items"] if i["id"] == attempt["item"])
    if outcome == "started":
        if current != "claimed" or item["execution"]["status"] != "claimed":
            raise Problem("start_consumed")
        succeeded = {
            i["id"] for i in state["items"] if i["execution"]["status"] == "succeeded"
        }
        if (
            state["decision"]["status"] != "approved"
            or item["id"] not in state["decision"]["selected_item_ids"]
            or not set(item["depends_on"]) <= succeeded
            or datetime.fromisoformat(state["expires_at"]) <= now()
        ):
            raise Problem("invalid_state")
    elif current == outcome:
        return
    elif current not in {"started", "uncertain"}:
        raise Problem("invalid_state")
    db.execute(
        "UPDATE attempts SET status=?,until_at=? WHERE id=?",
        (outcome, (now() + timedelta(minutes=2)).isoformat(), attempt_id),
    )
    item["execution"] = {"status": outcome, "reference": attempt_id}
    state["execution_status"] = aggregate(state)
    persist(db, state)
    event(db, state["id"], outcome, executor, f"{item['id']} {outcome}")


def attempt_state(db, attempt, owner):
    row = db.execute(
        "SELECT * FROM attempts WHERE id=? AND owner=?", (attempt, owner)
    ).fetchone()
    if not row:
        raise Problem("unknown_attempt", 404)
    read(db, row["request_id"])
    status = db.execute(
        "SELECT status FROM attempts WHERE id=?", (attempt,)
    ).fetchone()[0]
    return {
        "attempt_id": attempt,
        "request_id": row["request_id"],
        "proposal_id": row["item"],
        "status": status,
    }


def reconcile(db, attempt, owner, data):
    import re

    if (
        not isinstance(data, dict)
        or set(data) != {"status", "evidence_id"}
        or data["status"] not in ("succeeded", "failed")
        or not isinstance(data["evidence_id"], str)
        or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", data["evidence_id"])
    ):
        raise Problem("invalid_reconciliation", 422)
    current = attempt_state(db, attempt, owner)
    if current["status"] != data["status"]:
        if current["status"] != "uncertain":
            raise Problem("attempt_not_uncertain")
        transition(db, attempt, owner, data["status"])
        event(
            db,
            current["request_id"],
            "reconciled",
            owner,
            f"Attempt {attempt} reconciled against {data['evidence_id']}",
        )
    return {"attempt_id": attempt, "status": data["status"]}


CUSTODY_LABELS = {
    "reserved": "Administrator pickup reserved",
    "ready": "Ready for one-time administrator pickup",
    "retrieved": "Administrator pickup consumed; verified recipient handoff pending",
    "handed_off": "Administrator confirmed handoff to the verified recipient",
    "expired": "Administrator pickup expired",
    "failed": "Administrator pickup closed after failed creation",
}


def record_custody(db, attempt, owner, data):
    if (
        not isinstance(data, dict)
        or set(data) != {"status"}
        or data["status"] not in CUSTODY_LABELS
    ):
        raise Problem("invalid_custody_event", 422)
    status = data["status"]
    record = attempt_state(db, attempt, owner)
    request = read(db, record["request_id"])
    item = next(i for i in request["items"] if i["id"] == record["proposal_id"])
    if item["action"] != "user.create" or record["status"] not in {
        "started",
        "uncertain",
        "failed",
        "succeeded",
    }:
        raise Problem("invalid_custody_event")
    if (
        status in {"ready", "retrieved", "handed_off"}
        and record["status"] != "succeeded"
    ):
        raise Problem("invalid_custody_event")
    if (
        status == "handed_off"
        and not db.execute(
            "SELECT 1 FROM custody_reports WHERE attempt=? AND status='retrieved'",
            (attempt,),
        ).fetchone()
    ):
        raise Problem("administrator_pickup_required")
    inserted = db.execute(
        "INSERT OR IGNORE INTO custody_reports VALUES(?,?)", (attempt, status)
    )
    if inserted.rowcount:
        event(
            db,
            request["id"],
            "execution",
            owner,
            f"{item['id']} {CUSTODY_LABELS[status]}",
        )
    return {"attempt_id": attempt, "status": status}
