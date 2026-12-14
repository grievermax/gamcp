import copy
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import jwt
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from mcp.server.fastmcp.exceptions import ToolError
from starlette.testclient import TestClient

from gamcp import approval
from gamcp.changes import DirectoryChange, Proposal
from gamcp.google_api import GoogleRejected
from gamcp.hub import broker, store, worker
from gamcp.hub.protocol import (
    BFF,
    DECISIONS,
    PREFIX,
    Artifact,
    BatchTarget,
    Submission,
    canonical,
    digest,
    now,
)
from gamcp.hub.registry import DIRECTORY, Registry, Workflow


class LocalClient:
    def __init__(self, http, token):
        self.http = http
        self.token = token
        self.lose_result = False

    def request(self, method, path):
        resp = self.http.request(
            method, PREFIX + path, headers={"Authorization": "Bearer " + self.token}
        )
        resp.raise_for_status()
        return resp.json()

    def post(self, path, data):
        resp = self.http.post(
            PREFIX + path, json=data, headers={"Authorization": "Bearer " + self.token}
        )
        resp.raise_for_status()
        if self.lose_result and path.endswith("/result"):
            self.lose_result = False
            raise ConnectionError("lost response")
        return resp.json()


class Google:
    def __init__(self):
        self.calls = []
        self.failure = None

    def request(self, method, path, **kwargs):
        if method == "GET":
            if "/hasMember/" in path:
                return {"isMember": getattr(self, "is_member", False)}
            return {"customerDomain": "darulghufran.org"}
        self.calls.append((method, path, kwargs.get("body")))
        if self.failure:
            raise self.failure
        return {}


class WorkdayTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        signing = Ed25519PrivateKey.generate()
        self.config = {
            "database": str(self.directory / "broker.db"),
            "kid": "test",
            "owner_subject": "site-user-1",
            "receipt_private_key": signing.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ).decode(),
            "trusted_keys": {
                "test": signing.public_key()
                .public_bytes(
                    serialization.Encoding.PEM,
                    serialization.PublicFormat.SubjectPublicKeyInfo,
                )
                .decode()
            },
            "pickup_key": Fernet.generate_key().decode(),
        }
        for role in ("producer", "executor", "bff"):
            self.config[role + "_token"] = os.urandom(32).hex()
        self.config["bff_signing_key"] = os.urandom(32).hex()
        self.http = TestClient(broker.application(self.config))
        self.addCleanup(self.http.close)
        self.client = LocalClient(self.http, self.config["executor_token"])
        self.api = Google()
        self.ledger = self.directory / "approvals.db"
        worker.journal(self.ledger)
        user = DirectoryChange(
            resource="user",
            operation="create",
            values={
                "givenName": "Sample",
                "familyName": "Person",
                "orgUnitPath": "/",
                "primaryEmail": "synthetic@example.invalid",
            },
        )
        member = DirectoryChange(
            resource="member",
            operation="create",
            parent="GROUP_ID",
            values={"email": "synthetic@example.invalid", "role": "MEMBER"},
        )
        self.user, self.member = [
            Proposal(
                proposal_id=uuid4(),
                requested_by="local-stdio",
                created_at=now() - timedelta(seconds=1),
                expires_at=now() + timedelta(minutes=29),
                change=change,
            )
            for change in [user, member]
        ]
        self.ids = [str(p.proposal_id) for p in (self.user, self.member)]
        self.sub = Submission(
            id=uuid4(),
            reason="Synthetic test",
            items=[
                Artifact(approval_json=self.user.signed_bytes().decode()),
                Artifact(
                    approval_json=self.member.signed_bytes().decode(),
                    depends_on=self.ids[:1],
                ),
            ],
        )
        self.wire = self.sub.model_dump(mode="json")
        self.state = self.submit(self.wire).json()["request"]
        self.decision = {
            "id": str(self.sub.id),
            "expected_revision": 1,
            "manifest_sha256": self.state["manifest_sha256"],
            "decision": "approved",
            "selected_item_ids": self.ids,
            "idempotency_key": str(uuid4()),
            "reason": "Reviewed",
        }
        self.assertNotIn("password", json.dumps(self.wire).lower())

    def headers(self, role):
        return {"Authorization": "Bearer " + self.config[role + "_token"]}

    def submit(self, wire):
        return self.http.post(
            PREFIX + "/submissions", json=wire, headers=self.headers("producer")
        )

    def decide(self, payload=None, **overrides):
        data = self.decision if payload is None else payload
        raw = canonical(data)
        claims = {
            "sub": self.config["owner_subject"],
            "iss": BFF,
            "aud": "workday-approval-service",
            "iat": int(time.time()),
            "exp": int(time.time()) + 60,
            "jti": str(uuid4()),
            "method": "POST",
            "path": DECISIONS,
            "body_sha256": digest(raw),
            **overrides,
        }
        token = jwt.encode(
            claims,
            self.config["bff_signing_key"],
            algorithm="HS256",
            headers={"typ": "workday-human-decision+jwt"},
        )
        return self.http.post(
            DECISIONS,
            content=raw,
            headers={
                **self.headers("bff"),
                "Content-Type": "application/json",
                "Idempotency-Key": data["idempotency_key"],
                "X-Workday-Human-Attestation": token,
            },
        )

    def claim(self):
        return self.client.post("/claims", {})["claim"]

    def run_claim(self, claim):
        return worker.execute_claim(
            claim, self.config, self.client, self.api, self.ledger
        )

    def detail(self):
        return self.http.get(
            PREFIX + "/requests/" + str(self.sub.id), headers=self.headers("bff")
        ).json()["request"]

    def test_attestation_idempotency_and_permissions(self):
        for role in ("producer", "executor"):
            self.assertEqual(
                self.http.post(
                    DECISIONS, json=self.decision, headers=self.headers(role)
                ).status_code,
                401,
            )
        for changes in [
            {"sub": "wrong"},
            {"aud": "wrong"},
            {"exp": int(time.time()) + 3600},
            {"body_sha256": "0" * 64},
        ]:
            self.assertEqual(self.decide(**changes).status_code, 403)
        self.assertEqual(
            self.decide(
                {**self.decision, "selected_item_ids": self.ids[1:]}
            ).status_code,
            422,
        )
        self.assertEqual(
            self.decide({**self.decision, "expected_revision": 2}).status_code, 409
        )
        jti = str(uuid4())
        result = self.decide(jti=jti)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(
            result.json()["request"]["decision"]["by"]["id"], "site-user-1"
        )
        self.assertEqual(self.decide(jti=jti).json(), result.json())
        self.assertEqual(
            self.decide({**self.decision, "reason": "different"}).status_code, 409
        )
        self.assertEqual(
            self.decide(
                {**self.decision, "idempotency_key": str(uuid4())}, jti=jti
            ).status_code,
            409,
        )
        self.assertEqual(
            self.submit(self.wire).json()["request"]["decision"]["status"], "approved"
        )
        self.assertEqual(
            self.submit({**self.wire, "id": str(uuid4())}).status_code, 409
        )
        for route, role in [("/submissions/", "producer"), ("/requests/", "bff")]:
            self.assertEqual(
                self.http.get(
                    PREFIX + route + str(self.sub.id), headers=self.headers(role)
                ).status_code,
                200,
            )

    def test_signed_rejection_is_final_audited_and_never_claimable(self):
        rejection = {**self.decision, "decision": "rejected", "selected_item_ids": []}
        self.assertEqual(self.decide(rejection, sub="wrong").status_code, 403)
        self.assertEqual(
            self.decide({**self.decision, "decision": "rejected"}).status_code, 422
        )
        jti = str(uuid4())
        for _ in range(2):
            self.assertEqual(self.decide(rejection, jti=jti).status_code, 200)
        self.assertEqual(
            self.decide({**self.decision, "idempotency_key": str(uuid4())}).status_code,
            409,
        )
        self.assertIsNone(self.claim())
        row = self.detail()
        self.assertEqual(row["manifest_sha256"], self.state["manifest_sha256"])
        self.assertEqual(row["decision"]["status"], "rejected")
        self.assertEqual(row["decision"]["by"]["id"], self.config["owner_subject"])
        self.assertEqual(row["decision"]["selected_item_ids"], [])
        self.assertEqual(row["execution_status"], "not_started")
        self.assertEqual(
            [event["type"] for event in row["events"]], ["submitted", "rejected"]
        )
        self.assertEqual(row["events"][-1]["actor"], self.config["owner_subject"])
        with store.transaction(self.config["database"]) as db:
            linked = db.execute(
                "SELECT a.jti FROM attestations a JOIN decisions d USING(principal,key) WHERE d.request_id=?",
                (row["id"],),
            ).fetchall()
            self.assertEqual([item["jti"] for item in linked], [jti])
            self.assertEqual(
                db.execute("SELECT count(*) FROM attempts").fetchone()[0], 0
            )
        self.assertEqual(self.api.calls, [])

    def onboarding_case(self, group_count=3, role="MEMBER", partial=False):
        email = "fixture@darulghufran.org"
        user = self.user.model_copy(deep=True, update={"proposal_id": uuid4()})
        user.change.values["primaryEmail"] = email
        items = [Artifact(approval_json=user.signed_bytes().decode())]
        ids = [str(user.proposal_id)]
        for index in range(group_count):
            member = self.member.model_copy(deep=True, update={"proposal_id": uuid4()})
            member.change.parent = f"GROUP_{index}"
            member.change.values = {"email": email, "role": role}
            items.append(
                Artifact(
                    approval_json=member.signed_bytes().decode(), depends_on=ids[:1]
                )
            )
            ids.append(str(member.proposal_id))
        sub = Submission(id=uuid4(), reason="Synthetic onboarding", items=items)
        row = self.submit(sub.model_dump(mode="json")).json()["request"]
        decision = {
            **self.decision,
            "idempotency_key": str(uuid4()),
            "id": row["id"],
            "manifest_sha256": row["manifest_sha256"],
            "selected_item_ids": ids[:1] if partial else ids,
        }
        self.assertEqual(self.decide(decision).status_code, 200)
        return sub.id, row["manifest_sha256"], ids, email

    def synthetic_users(self, email, *, existing=False):
        class Users(Google):
            created_id = "USER_1"

            def request(self, method, path, **kwargs):
                if method == "GET" and "/users/" in path:
                    if not self.calls and not existing:
                        raise GoogleRejected(
                            "Google Admin SDK rejected the request with HTTP 404"
                        )
                    return {
                        "primaryEmail": email,
                        "id": "USER_1",
                        "archived": False,
                        "isAdmin": False,
                        "isDelegatedAdmin": False,
                        "suspended": False,
                    }
                response = super().request(method, path, **kwargs)
                return {"id": self.created_id} if method == "POST" else response

        return Users()

    def activation_case(self, **kwargs):
        rid, sha, ids, email = self.onboarding_case(**kwargs)
        target = BatchTarget(
            request_id=rid,
            manifest_sha256=sha,
            selected_item_ids=ids[:1] if kwargs.get("partial") else ids,
        )
        return target, self.synthetic_users(email)

    def activate(self, target, users=None, full=None, sleep=lambda seconds: None):
        from deploy.pilot import activation

        return activation.activate(
            target,
            self.client,
            self.config,
            self.ledger,
            users=users,
            members=self.api,
            full=full,
            sleep=sleep,
        )

    def test_batch_waits_once_before_first_dependent_claim(self):
        target, users = self.activation_case()
        delays = []

        def wait(seconds):
            delays.append(seconds)
            with store.transaction(self.config["database"]) as db:
                self.assertEqual(
                    [
                        row["status"]
                        for row in db.execute("SELECT status FROM attempts")
                    ],
                    ["succeeded"],
                )

        self.assertEqual(
            self.activate(target, users, sleep=wait)["status"], "succeeded"
        )
        self.assertEqual(delays, [10])
        self.assertEqual(len(self.api.calls), 3)

    def test_batch_wait_respects_expiry(self):
        from deploy.pilot import activation

        target, users = self.activation_case()
        delays = []
        with patch.object(
            activation, "now", return_value=now() + timedelta(minutes=29)
        ):
            result = self.activate(target, users, sleep=delays.append)
        self.assertEqual(result["reason_code"], "proposal_expired")
        self.assertEqual(result["completed"], target.selected_item_ids[:1])
        self.assertFalse(delays)
        self.assertFalse(self.api.calls)
        with store.transaction(self.ledger) as db:
            row = db.execute(
                "SELECT request_id,attempt_id,reason_code FROM batch_failures"
            ).fetchone()
            self.assertEqual(
                tuple(row), (str(target.request_id), None, "proposal_expired")
            )

    def recovery_items(self, count=3):
        return [
            DirectoryChange(
                resource="member",
                operation="create",
                parent=f"G_{i}",
                values={"email": "fixture@darulghufran.org", "role": "MEMBER"},
            )
            for i in range(count)
        ]

    def test_recovery_three_existing_user_memberships_only(self):
        target = self.generic_batch(self.recovery_items(), range(3), {})
        users = self.synthetic_users("fixture@darulghufran.org", existing=True)
        delays = []
        result = self.activate(target, users, sleep=delays.append)
        self.assertEqual(result["completed"], target.selected_item_ids)
        self.assertFalse(delays)
        self.assertFalse(users.calls)
        self.assertEqual(
            [c[1] for c in self.api.calls],
            [f"directory/v1/groups/G_{i}/members" for i in range(3)],
        )
        with store.transaction(self.ledger) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM password_pickup").fetchone()[0], 0
            )

    def test_recovery_rejects_invalid_batches_before_any_write(self):
        users = self.synthetic_users("fixture@darulghufran.org", existing=True)
        for override in [
            {"email": "other@darulghufran.org"},
            {"email": "fixture@example.invalid"},
            {"role": "OWNER"},
            {"delivery_settings": "DAILY"},
        ]:
            changes = self.recovery_items(2)
            changes[1].values.update(override)
            target = self.generic_batch(changes, [0, 1], {})
            self.assertEqual(
                self.activate(target, users)["reason_code"], "unsupported_batch"
            )
        one = self.recovery_items(1)
        for changes, deps in [
            (one * 2, {}),
            (self.recovery_items(4), {}),
            (self.recovery_items(2), {1: [0]}),
        ]:
            target = self.generic_batch(changes, range(len(changes)), deps)
            self.assertEqual(
                self.activate(target, users)["reason_code"], "unsupported_batch"
            )
        self.assertFalse(self.api.calls)

    def test_recovery_pin_and_sanitized_failure_journal(self):
        users = self.synthetic_users("fixture@darulghufran.org", existing=True)
        target = self.generic_batch(self.recovery_items(), range(3), {})
        get = users.request

        def replace_user(*args, **kwargs):
            record = get(*args, **kwargs)
            if self.api.calls and "id" in record:
                record["id"] = "REPLACEMENT"
            return record

        with patch.object(users, "request", side_effect=replace_user):
            result = self.activate(target, users)
        self.assertEqual(result["reason_code"], "user_identity_mismatch")
        self.assertEqual(len(self.api.calls), 1)
        with store.transaction(self.ledger) as db:
            row = db.execute(
                "SELECT * FROM batch_failures WHERE request_id=?",
                (str(target.request_id),),
            ).fetchone()
            self.assertEqual(row["attempt_id"], result["items"][1]["attempt_id"])
            self.assertEqual(row["proposal_id"], target.selected_item_ids[1])
            self.assertEqual(row["reason_code"], "user_identity_mismatch")
            self.assertNotIn("REPLACEMENT", str(tuple(row)))
            self.assertNotIn("@", str(tuple(row)))

    def test_recovery_rejects_unsafe_account_and_inherited_access(self):
        users = self.synthetic_users("fixture@darulghufran.org", existing=True)
        for field in ["isAdmin", "isDelegatedAdmin", "archived", "suspended"]:
            target = self.generic_batch(self.recovery_items(1), [0], {})
            with patch.object(
                users,
                "request",
                side_effect=[
                    {"customerDomain": "darulghufran.org"},
                    {"customerDomain": "darulghufran.org"},
                    {
                        "primaryEmail": "fixture@darulghufran.org",
                        "id": "USER_1",
                        "isAdmin": False,
                        "isDelegatedAdmin": False,
                        "archived": False,
                        "suspended": False,
                        field: True,
                    },
                ],
            ):
                self.assertEqual(
                    self.activate(target, users)["reason_code"],
                    "user_inactive_or_privileged",
                )
        target = self.generic_batch(self.recovery_items(1), [0], {})
        self.api.is_member = True
        self.assertEqual(
            self.activate(target, users)["reason_code"], "membership_exists"
        )
        self.assertFalse(self.api.calls)

    def test_batch_diagnostics_do_not_create_or_repair_a_missing_ledger(self):
        target, users = self.activation_case()
        for empty in (False, True):
            path = self.directory / "uninitialized.db"
            if empty:
                path.touch()
            with patch.object(self, "ledger", path):
                result = self.activate(target, users)
            self.assertFalse(result["diagnostic_recorded"])
            self.assertEqual(result["reason_code"], "ledger_unavailable")
            self.assertEqual(path.exists(), empty)
            if empty:
                self.assertEqual(path.read_bytes(), b"")

    def test_batch_diagnostics_never_copy_provider_error(self):
        target = self.generic_batch(self.recovery_items(1), [0], {})
        users = self.synthetic_users("fixture@darulghufran.org", existing=True)
        with patch.object(users, "request", side_effect=ToolError("sensitive-fixture")):
            result = self.activate(target, users)
        self.assertTrue(result["diagnostic_recorded"])
        self.assertNotIn("sensitive-fixture", str(result))
        self.assertNotIn(b"sensitive-fixture", self.ledger.read_bytes())

    def test_batch_claim_filters_before_reservation(self):
        selection, _ = self.activation_case()
        target = {**selection.model_dump(mode="json"), "completed_attempt_ids": []}
        path = "/claims/batch"
        for role in ("producer", "bff"):
            self.assertEqual(
                self.http.post(
                    PREFIX + path, json=target, headers=self.headers(role)
                ).status_code,
                401,
            )
        for invalid in [
            {},
            {**target, "command": "poll"},
            {**target, "selected_item_ids": []},
            {**target, "selected_item_ids": selection.selected_item_ids * 2},
        ]:
            self.assertEqual(
                self.http.post(
                    PREFIX + path, json=invalid, headers=self.headers("executor")
                ).status_code,
                422,
            )
        for override in [
            {"request_id": str(uuid4())},
            {"manifest_sha256": "0" * 64},
            {"selected_item_ids": selection.selected_item_ids[:1]},
            {"completed_attempt_ids": [str(uuid4())]},
        ]:
            self.assertIsNone(self.client.post(path, {**target, **override})["claim"])
        with store.transaction(self.config["database"]) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM attempts").fetchone()[0], 0
            )
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.client.post(path, target), range(2)))
        self.assertEqual(sum(bool(r["claim"]) for r in results), 1)

    def test_batch_partial_and_expired(self):
        partial, users = self.activation_case(partial=True)
        self.assertEqual(
            self.activate(partial, users)["completed"], partial.selected_item_ids
        )
        self.assertFalse(self.api.calls)
        expired, users = self.activation_case()
        with patch("gamcp.hub.store.now", return_value=now() + timedelta(hours=1)):
            self.assertEqual(self.activate(expired, users)["status"], "not_claimed")
        self.assertFalse(users.calls)

    def test_batch_stops_on_lost_acknowledgement(self):
        target, users = self.activation_case()
        self.client.lose_result = True
        result = self.activate(target, users)
        self.assertEqual(result["status"], "uncertain")
        self.assertEqual(result["items"][0]["proposal_id"], target.selected_item_ids[0])
        self.assertTrue(result["items"][0]["attempt_id"])
        self.assertNotIn("lost response", str(result))
        self.assertEqual(result["reason_code"], "execution_or_reporting_unconfirmed")
        self.assertEqual(self.activate(target, users)["status"], "not_claimed")
        self.assertEqual(len(users.calls), 1)
        self.assertFalse(self.api.calls)

    def test_batch_stops_on_user_id_change_or_inherited_access(self):
        target, users = self.activation_case()
        users.created_id = "different"
        result = self.activate(target, users)
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result["completed"], target.selected_item_ids[:1])
        self.assertEqual(result["remaining"], target.selected_item_ids[1:])
        self.assertFalse(self.api.calls)
        target, users = self.activation_case()
        self.api.is_member = True
        self.assertEqual(self.activate(target, users)["status"], "stopped")
        self.assertFalse(self.api.calls)

    def test_batch_mcp_executes_one_request(self):
        import asyncio

        from mcp.shared.memory import create_connected_server_and_client_session

        from deploy.pilot import activation
        from gamcp.server import build_server

        self.assertEqual(self.decide().status_code, 200)  # Earlier unrelated approval.
        target, users = self.activation_case(group_count=2)

        async def simulate():
            name = "execute_directory_batch"
            self.assertNotIn(
                name, [tool.name for tool in await build_server().list_tools()]
            )
            async with create_connected_server_and_client_session(
                activation.build_server(
                    lambda selection: self.activate(selection, users)
                )
            ) as session:
                tools = (await session.list_tools()).tools
                self.assertEqual([tool.name for tool in tools], [name])
                self.assertTrue(tools[0].annotations.destructiveHint)
                self.assertFalse(tools[0].annotations.readOnlyHint)
                for status in ("succeeded", "not_claimed"):
                    result = await session.call_tool(
                        name, {"target": target.model_dump(mode="json")}
                    )
                    self.assertFalse(result.isError, str(result.content))
                    self.assertEqual(result.structuredContent["status"], status)
                    self.assertNotIn(users.calls[0][2]["password"], str(result))
                    self.assertNotIn("USER_1", str(result))
                self.assertEqual(len(users.calls), 1)
                self.assertEqual(len(self.api.calls), 2)
                self.assertEqual(self.detail()["execution_status"], "waiting")

        asyncio.run(simulate())

    def test_batch_rejects_substituted_receipt(self):
        target, users = self.activation_case()
        claim = self.claim()
        with (
            patch.object(self.client, "post", return_value={"claim": claim}) as post,
            patch.object(users, "request", side_effect=AssertionError),
        ):
            self.assertEqual(
                self.activate(
                    target.model_copy(
                        update={"selected_item_ids": target.selected_item_ids[:1]}
                    ),
                    users,
                )["status"],
                "stopped",
            )
        self.assertEqual(post.call_count, 1)

    def generic_batch(self, changes, selected, deps):
        proposals = [
            self.member.model_copy(update={"proposal_id": uuid4(), "change": change})
            for change in changes
        ]
        ids = [str(p.proposal_id) for p in proposals]
        submission = Submission(
            id=uuid4(),
            reason="Synthetic batch",
            items=[
                Artifact(
                    approval_json=p.signed_bytes().decode(),
                    depends_on=[ids[j] for j in deps.get(i, [])],
                )
                for i, p in enumerate(proposals)
            ],
        )
        row = self.submit(submission.model_dump(mode="json")).json()["request"]
        target = BatchTarget(
            request_id=submission.id,
            manifest_sha256=row["manifest_sha256"],
            selected_item_ids=[ids[i] for i in selected],
        )
        self.assertEqual(
            self.decide(
                {
                    **self.decision,
                    "idempotency_key": str(uuid4()),
                    "id": row["id"],
                    "manifest_sha256": target.manifest_sha256,
                    "selected_item_ids": target.selected_item_ids,
                }
            ).status_code,
            200,
        )
        return target

    def test_batch_generic_dependency_order_and_omission(self):
        changes = [
            DirectoryChange(
                resource="group_alias",
                operation="create",
                parent="GROUP_1",
                values={"alias": "fixture@example.invalid"},
            ),
            DirectoryChange(
                resource="group", operation="delete", target="GROUP_2", values={}
            ),
            DirectoryChange(
                resource="group",
                operation="update",
                target="GROUP_1",
                values={"name": "New group name"},
            ),
        ]
        target = self.generic_batch(changes, [0, 2], {0: [2]})
        result = self.activate(target, full=self.api)
        self.assertEqual(result["completed"], target.selected_item_ids[::-1])
        self.assertEqual([c[0] for c in self.api.calls], ["PATCH", "POST"])
        self.assertEqual(result["remaining"], [])

    def test_batch_does_not_partially_run_unsupported_scope(self):
        changes = [
            self.user.change.model_copy(
                update={
                    "values": {
                        **self.user.change.values,
                        "primaryEmail": "fixture@darulghufran.org",
                    }
                }
            ),
            DirectoryChange(
                resource="domain",
                operation="delete",
                target="example.invalid",
                values={},
            ),
        ]
        target = self.generic_batch(changes, [0, 1], {})
        users = self.synthetic_users("fixture@darulghufran.org")
        self.assertEqual(self.activate(target, users)["status"], "stopped")
        self.assertFalse(users.calls)

    def test_full_profile_dispatches_every_supported_action(self):
        from gamcp.changes import FIELDS, build_request

        values = {
            **self.user.change.values,
            "name": "Fixture",
            "email": "member@example.invalid",
            "role": "MEMBER",
            "alias": "alias@example.invalid",
            "parentOrgUnitPath": "/",
            "domainName": "example.invalid",
            "domainAliasName": "alias.invalid",
            "parentDomainName": "example.invalid",
        }
        updates = {
            "user": "givenName",
            "member": "role",
            "group": "name",
            "organizational_unit": "name",
        }
        changes = []
        for (resource, operation), (required, _) in FIELDS.items():
            parent = {
                "user_alias": "USER_1",
                "member": "GROUP_1",
                "group_alias": "GROUP_1",
            }.get(resource)
            target = None
            if operation != "create" and resource not in {"user_alias", "group_alias"}:
                target = (
                    "example.invalid" if resource.startswith("domain") else "USER_1"
                )
            fields = [updates[resource]] if operation == "update" else required.split()
            changes.append(
                DirectoryChange(
                    resource=resource,
                    operation=operation,
                    target=target,
                    parent=parent,
                    values={key: values[key] for key in fields},
                )
            )
        target = self.generic_batch(changes, range(len(changes)), {})
        api = self.synthetic_users(values["primaryEmail"])
        result = self.activate(target, full=api)
        self.assertEqual(result["completed"], target.selected_item_ids)
        self.assertEqual(
            [call[:2] for call in api.calls],
            [(request.method, request.path) for request in map(build_request, changes)],
        )

    def test_batch_full_profile_secondary_address(self):
        email = self.user.change.values["primaryEmail"]
        target = self.generic_batch(
            [self.user.change, self.member.change], [0, 1], {1: [0]}
        )
        api = self.synthetic_users(email)
        result = self.activate(target, full=api)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(len(api.calls), 2)

    def test_batch_rejects_consumed_sibling_before_first_write(self):
        target, users = self.activation_case()
        with store.transaction(self.ledger) as db:
            db.execute(
                "INSERT INTO approvals VALUES(?,?,?,?,?,?)",
                (
                    target.selected_item_ids[-1],
                    "test",
                    "test",
                    "test",
                    now().isoformat(),
                    "succeeded",
                ),
            )
        result = self.activate(target, users)
        self.assertEqual(result["stage"], "capability_check")
        self.assertFalse(users.calls)
        self.assertFalse(self.api.calls)

    def test_batch_provider_failure_stops_siblings(self):
        target, users = self.activation_case()
        self.api.failure = GoogleRejected("Rejected")
        result = self.activate(target, users)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["completed"], target.selected_item_ids[:1])
        self.assertEqual(len(self.api.calls), 1)

    def test_user_policy_requires_complete_non_admin_record(self):
        from unittest.mock import Mock

        account = {
            "id": "USER_1",
            "primaryEmail": "test@example.invalid",
            "isAdmin": False,
            "isDelegatedAdmin": False,
        }
        for change in [
            DirectoryChange(
                resource="user", operation="delete", target="USER_1", values={}
            ),
            DirectoryChange(
                resource="user_alias",
                operation="create",
                parent="USER_1",
                values={"alias": "fixture@example.invalid"},
            ),
        ]:
            proposal = self.user.model_copy(update={"change": change})
            for record in [
                account,
                {},
                {**account, "id": "OTHER"},
                {**account, "isAdmin": True},
                {**account, "isDelegatedAdmin": None},
                {**account, "primaryEmail": approval.APPROVER},
            ]:
                api = Mock()
                api.request.side_effect = [
                    {"customerDomain": "darulghufran.org"},
                    record,
                ]
                if record is account:
                    approval.check_google_policy(proposal, api)
                else:
                    with self.assertRaises(ToolError):
                        approval.check_google_policy(proposal, api)

    def test_remote_activation_requires_operator_and_separate_audience(self):
        from types import SimpleNamespace

        from cryptography.hazmat.primitives.asymmetric import rsa

        from deploy.pilot import activation

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        settings = {
            "ACTIVATION_HOST": "activation.invalid",
            "ACTIVATION_ISSUER": "https://test.cloudflareaccess.com",
            "ACTIVATION_AUDIENCE": "operator-test",
            "ACTIVATION_OPERATOR_EMAIL": "operator@example.invalid",
        }

        def headers(**overrides):
            claims = {
                "sub": "operator-1",
                "type": "app",
                "iss": settings["ACTIVATION_ISSUER"],
                "aud": settings["ACTIVATION_AUDIENCE"],
                "email": settings["ACTIVATION_OPERATOR_EMAIL"],
                "iat": int(time.time()),
                "exp": int(time.time()) + 60,
                **overrides,
            }
            return {
                "cf-access-jwt-assertion": jwt.encode(
                    claims, key, algorithm="RS256", headers={"kid": "local"}
                ),
                "accept": "application/json, text/event-stream",
            }

        with patch.dict(os.environ, settings, clear=True):
            app = activation.http_app()
            with (
                patch.object(
                    app.keys,
                    "get_signing_key_from_jwt",
                    return_value=SimpleNamespace(key=key.public_key()),
                ),
                TestClient(app, base_url="https://activation.invalid") as client,
            ):
                request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
                for invalid in [
                    {},
                    headers(aud="producer"),
                    headers(email="other@example.invalid"),
                ]:
                    self.assertEqual(
                        client.post("/mcp", json=request, headers=invalid).status_code,
                        401,
                    )
                response = client.post("/mcp", json=request, headers=headers())
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(
                    [item["name"] for item in response.json()["result"]["tools"]],
                    ["execute_directory_batch"],
                )
            del os.environ["ACTIVATION_AUDIENCE"]
            with self.assertRaises(KeyError):
                activation.http_app()

    def test_manual_onboarding_full_request(self):
        from types import SimpleNamespace

        from deploy.pilot import onboarding

        rid, digest, ids, email = self.onboarding_case()
        members = Google()

        users = self.synthetic_users(email)
        for index, pid in enumerate(ids):
            args = SimpleNamespace(
                operation="preflight",
                email=email,
                request_id=rid,
                digest=digest,
                proposal_id=pid,
                user_id="USER_1" if index else None,
                group_id=f"GROUP_{index - 1}" if index else None,
            )
            with patch.object(self.client, "post", side_effect=AssertionError):
                self.assertEqual(
                    onboarding.run_one(
                        args, self.client, self.config, users, members, self.ledger
                    )["status"],
                    "read_only_checks_passed",
                )
            args.operation = "execute-one"
            result = onboarding.run_one(
                args, self.client, self.config, users, members, self.ledger
            )
            self.assertEqual(result["status"], "succeeded")
            self.assertEqual(len(users.calls), 1)
            self.assertEqual(len(members.calls), index)
        self.assertTrue(users.calls[0][2]["changePasswordAtNextLogin"])
        self.assertNotIn(
            users.calls[0][2]["password"].encode(), self.ledger.read_bytes()
        )
        self.assertEqual(
            members.calls,
            [
                (
                    "POST",
                    f"directory/v1/groups/GROUP_{i}/members",
                    {"email": email, "role": "MEMBER"},
                )
                for i in range(3)
            ],
        )
        self.assertIsNone(self.claim())

    def test_manual_onboarding_account_only_and_pins(self):
        from deploy.pilot import onboarding

        rid, digest, ids, email = self.onboarding_case(group_count=0)
        claim = self.claim()
        pins = [rid, digest, ids[0], email]
        for i, value in enumerate(
            [uuid4(), "0" * 64, uuid4(), "other@darulghufran.org"]
        ):
            wrong = pins.copy()
            wrong[i] = value
            with self.assertRaises(ValueError):
                onboarding.check_batch(claim, self.config, *wrong)
        self.assertEqual(
            onboarding.check_batch(claim, self.config, *pins).resource, "user"
        )
        self.assertEqual(self.api.calls, [])

    def test_manual_onboarding_refuses_elevated_role(self):
        from deploy.pilot import onboarding

        rid, digest, ids, email = self.onboarding_case(role="OWNER")
        with self.assertRaises(ValueError):
            onboarding.check_batch(
                self.claim(), self.config, rid, digest, ids[0], email
            )
        self.assertEqual(self.api.calls, [])

    def test_manual_onboarding_refuses_partial_selection(self):
        from deploy.pilot import onboarding

        rid, digest, ids, email = self.onboarding_case(partial=True)
        with self.assertRaises(ValueError):
            onboarding.check_batch(
                self.claim(), self.config, rid, digest, ids[0], email
            )
        self.assertEqual(self.api.calls, [])

    def test_manual_onboarding_rejects_unsafe_lookup(self):
        from deploy.pilot import onboarding

        email = "fixture@darulghufran.org"
        for current in [
            {"id": "other"},
            {"id": "USER_1", "primaryEmail": email, "isAdmin": True},
            {},
        ]:
            for user_id in (None, "USER_1"):
                with (
                    patch.object(
                        self.api,
                        "request",
                        side_effect=[{"customerDomain": "darulghufran.org"}, current],
                    ),
                    self.assertRaises(ValueError),
                ):
                    onboarding.check_user(self.api, email, user_id)
        with (
            patch.object(
                self.api,
                "request",
                side_effect=[
                    {"customerDomain": "darulghufran.org"},
                    GoogleRejected(
                        "Google Admin SDK rejected the request with HTTP 403"
                    ),
                ],
            ),
            self.assertRaises(GoogleRejected),
        ):
            onboarding.check_user(self.api, email)

    def test_pilot_pins_single_membership_before_start(self):
        from deploy.pilot import membership

        member = self.member.model_copy(update={"proposal_id": uuid4()})
        member.change.values["email"] = "fixture@darulghufran.org"
        submission = Submission(
            id=uuid4(),
            reason="Synthetic membership pilot",
            items=[Artifact(approval_json=member.signed_bytes().decode())],
        )
        row = self.submit(submission.model_dump(mode="json")).json()["request"]
        decision = {
            **self.decision,
            "id": row["id"],
            "manifest_sha256": row["manifest_sha256"],
            "selected_item_ids": [str(member.proposal_id)],
        }
        self.assertEqual(self.decide(decision).status_code, 200)
        claim = self.claim()
        expected = [
            submission.id,
            row["manifest_sha256"],
            member.change.parent,
            member.change.values["email"],
        ]
        for i, mismatch in enumerate(
            (uuid4(), "a" * 64, "OTHER_GROUP", "other@darulghufran.org")
        ):
            invalid = expected.copy()
            invalid[i] = mismatch
            with self.assertRaises(ValueError):
                membership.validate_target(claim, self.config, *invalid)
        self.assertEqual(self.api.calls, [])
        membership.preflight(self.api, *expected[2:])
        self.assertEqual(self.api.calls, [])
        membership.validate_target(claim, self.config, *expected)
        self.assertEqual(self.run_claim(claim)["status"], "succeeded")
        self.assertEqual(
            self.api.calls,
            [("POST", "directory/v1/groups/GROUP_ID/members", member.change.values)],
        )
        from httpx import HTTPStatusError

        with self.assertRaises(HTTPStatusError):
            self.run_claim(claim)
        self.assertEqual(len(self.api.calls), 1)

    def test_pilot_stops_on_existing_or_inconclusive_membership(self):
        from deploy.pilot import membership

        for response in ({"isMember": True}, {}, {"isMember": 0}):
            with (
                patch.object(
                    self.api,
                    "request",
                    side_effect=[{"customerDomain": "darulghufran.org"}, response],
                ) as request,
                self.assertRaises(ValueError),
            ):
                membership.preflight(self.api, "GROUP_ID", "fixture@darulghufran.org")
            self.assertEqual(
                request.call_args.args,
                (
                    "GET",
                    "directory/v1/groups/GROUP_ID/hasMember/fixture%40darulghufran.org",
                ),
            )

    def test_pilot_dedicated_client_and_minimal_profile(self):
        from deploy.pilot import import_profile as importer

        consent = self.directory / "consent"
        consent.mkdir()
        client = {
            "client_id": "new.apps.googleusercontent.com",
            "client_secret": "fixture",
            "token_uri": "https://oauth2.googleapis.com/token",
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        }
        path = consent / "client_secrets.json"
        path.write_text(json.dumps({"installed": client}))
        path.chmod(0o600)
        old = self.directory / path.name
        old.write_bytes(path.read_bytes())
        with self.assertRaises(ValueError):
            importer.check_client(consent, [self.directory])
        old.write_text(json.dumps({"installed": {"client_id": "old"}}))
        importer.check_client(consent, [self.directory])
        account = "fixture@darulghufran.org"
        profile = {
            **client,
            "decoded_id_token": {"email": account},
            "refresh_token": "synthetic",
            "scopes": sorted(importer.SCOPES),
        }
        importer.validate(profile, account, client)
        for invalid in (
            {"client_id": "other"},
            {"client_secret": "other"},
            {"scopes": profile["scopes"][:1]},
            {"scopes": [*profile["scopes"], "unexpected"]},
            {"decoded_id_token": {"email": "other"}},
        ):
            with self.assertRaises(ValueError):
                importer.validate({**profile, **invalid}, account, client)

    def test_pilot_refuses_user_and_batch(self):
        from deploy.pilot import membership

        self.decide()
        claim = self.claim()
        with self.assertRaises(ValueError):
            membership.validate_target(
                claim,
                self.config,
                self.sub.id,
                self.state["manifest_sha256"],
                "GROUP_ID",
                "fixture@darulghufran.org",
            )
        self.assertEqual(self.api.calls, [])

    def test_mcp_submission_and_readback(self):
        import asyncio

        from gamcp.server import build_server

        config_path = self.directory / "producer.json"
        config_path.write_text(
            json.dumps(
                {
                    "origin": "https://synthetic.invalid",
                    "producer_token": self.config["producer_token"],
                }
            )
        )
        config_path.chmod(0o600)

        def local_request(_, method, path, data=None):
            r = self.http.request(
                method, PREFIX + path, json=data, headers=self.headers("producer")
            )
            r.raise_for_status()
            return r.json()

        async def call():
            server = build_server()
            names = {t.name for t in await server.list_tools()}
            self.assertIn("submit_directory_approval", names)
            self.assertIn("get_directory_approval", names)
            self.assertNotIn("execute_directory_approval", names)
            await server.call_tool(
                "submit_directory_approval",
                {
                    "request_id": str(self.sub.id),
                    "reason": self.sub.reason,
                    "items": self.wire["items"],
                },
            )
            result = await server.call_tool(
                "get_directory_approval", {"request_id": str(self.sub.id)}
            )
            self.assertIn(self.state["manifest_sha256"], str(result))

        with (
            patch.dict(
                os.environ, {"GAMCP_APPROVAL_PRODUCER_CONFIG": str(config_path)}
            ),
            patch("gamcp.hub.client.Client.request", local_request),
        ):
            asyncio.run(call())

    def test_pickup_link_is_pinned_to_original_user_review(self):
        origin = "https://station.example.ts.net"
        self.assertNotIn('"kind": "link"', json.dumps(self.state))
        with (
            TestClient(
                broker.application({**self.config, "pickup_origin": origin})
            ) as http,
            patch.object(self, "http", http),
        ):
            self.assertEqual(self.submit(self.wire).json()["request"], self.state)
            self.assertEqual(
                self.submit({**self.wire, "pickup_origin": origin}).status_code, 422
            )
            rid, sha, ids, _ = self.onboarding_case(group_count=1)

        # Read back from the original broker without the option.
        row = self.http.get(
            PREFIX + "/requests/" + str(rid), headers=self.headers("bff")
        ).json()["request"]
        links = [
            (item["id"], field["value"])
            for item in row["items"]
            for field in item["fields"]
            if field["kind"] == "link"
        ]
        self.assertEqual(links, [(ids[0], origin + "/#" + ids[0])])
        claim = self.claim()
        self.assertEqual(digest(canonical(claim["manifest"])), sha)
        self.assertNotIn(origin, json.dumps(claim))
        self.assertEqual(self.run_claim(claim)["status"], "succeeded")
        result = self.http.get(
            PREFIX + "/requests/" + str(rid), headers=self.headers("bff")
        ).json()["request"]
        self.assertEqual(row["items"][0]["fields"], result["items"][0]["fields"])
        self.assertNotIn(self.api.calls[0][2]["password"], json.dumps(result))

    def test_pickup_origin_rejects_untrusted_shapes(self):
        for invalid in (
            "http://station.example.ts.net",
            "https://user@station.example.ts.net",
            "https://station.example.ts.net.evil.com",
            "https://station.example.ts.net/?url=evil",
            "https://station.example.ts.net#fragment",
            "",
            42,
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                broker.application({**self.config, "pickup_origin": invalid})

    def test_review_derived_and_incomplete_rejected(self):
        self.assertEqual(
            self.state["items"][0]["target"], self.user.change.values["primaryEmail"]
        )
        for key in ("items", "review", "approved_by"):
            wire = {**self.wire, "id": str(uuid4()), key: []}
            self.assertGreaterEqual(self.submit(wire).status_code, 400)
        changed = copy.deepcopy(self.wire)
        changed["id"] = str(uuid4())
        changed["items"][1]["depends_on"] = []
        self.assertEqual(self.submit(changed).status_code, 422)

    def test_concurrent_claims_and_starts(self):
        self.assertEqual(self.decide().status_code, 200)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.claim(), range(2)))
        self.assertEqual(sum(r is not None for r in results), 1)
        attempt = worker.inspect_claim(next(r for r in results if r), self.config)[1]

        def start(_):
            return self.http.post(
                PREFIX + "/attempts/" + attempt + "/start",
                json={},
                headers=self.headers("executor"),
            ).status_code

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(start, range(2))), [200, 409])
        with store.transaction(self.config["database"]) as db:
            db.execute("UPDATE attempts SET until_at=?", (now().isoformat(),))
        self.assertIsNone(self.claim())
        self.assertEqual(self.detail()["execution_status"], "uncertain")

    def test_receipt_tamper_and_expiry(self):
        self.decide()
        claim = self.claim()
        changed = copy.deepcopy(claim)
        changed["manifest"]["reason"] = "Different"
        with self.assertRaises(ValueError):
            self.run_claim(changed)
        header = jwt.get_unverified_header(claim["receipt"])
        claims = jwt.decode(claim["receipt"], options={"verify_signature": False})
        for mods in [
            {"tenant": "other"},
            {"aud": "other"},
            {"sub": "other"},
            {"selected_item_ids": self.ids[1:]},
            {"revision": 2},
            {"exp": int(time.time()) - 1},
        ]:
            changed = dict(
                claim,
                receipt=jwt.encode(
                    {**claims, **mods},
                    self.config["receipt_private_key"],
                    algorithm="EdDSA",
                    headers=header,
                ),
            )
            with self.assertRaises((ValueError, jwt.PyJWTError)):
                self.run_claim(changed)
        self.assertFalse(self.api.calls)
        with patch("gamcp.hub.store.now", return_value=now() + timedelta(hours=1)):
            state = self.detail()
        self.assertEqual(state["decision"]["status"], "approved")
        self.assertEqual(state["execution_status"], "skipped")

    def test_partial_success_lost_ack_and_password(self):
        self.decide()
        self.client.lose_result = True
        with self.assertRaises(ConnectionError):
            self.run_claim(self.claim())
        worker.flush(self.ledger, self.client)
        self.assertEqual(len(self.api.calls), 1)
        password = self.api.calls[0][2]["password"]
        self.assertGreaterEqual(len(password), 24)
        self.assertNotIn(password, json.dumps(self.detail()))
        self.assertNotIn(password.encode(), self.ledger.read_bytes())
        from io import StringIO

        display = StringIO()
        from contextlib import nullcontext

        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("sys.stdout.isatty", return_value=True),
            patch("builtins.open", return_value=nullcontext(display)),
        ):
            worker.pickup(self.ledger, self.ids[0], self.config)
            self.assertEqual(display.getvalue().strip(), password)
            with self.assertRaises(ValueError):
                worker.pickup(self.ledger, self.ids[0], self.config)
        worker.confirm_handoff(self.ledger, self.ids[0])
        worker.confirm_handoff(self.ledger, self.ids[0])
        worker.flush(self.ledger, self.client)
        events = [e["label"] for e in self.detail()["events"]]
        self.assertEqual(sum("confirmed handoff" in e for e in events), 1)
        self.assertTrue(any("handoff pending" in e for e in events))
        self.assertNotIn(password, json.dumps(events))
        self.api.failure = GoogleRejected("synthetic rejection")
        self.assertEqual(self.run_claim(self.claim())["status"], "failed")
        self.assertEqual(self.detail()["execution_status"], "partially_succeeded")
        self.assertIsNone(self.claim())

    def test_uncertain_and_shared_sshsig_journal(self):
        self.decide()
        self.api.failure = ToolError("mock timeout")
        self.assertEqual(self.run_claim(self.claim())["status"], "uncertain")
        self.assertIsNone(self.claim())
        with (
            patch.object(approval, "verify_signature"),
            self.assertRaisesRegex(ToolError, "consumed"),
        ):
            approval.execute(self.user, Path("synthetic"), self.api, self.ledger)
        self.assertEqual(len(self.api.calls), 1)

    def test_manual_reconciliation_and_one_time_release(self):
        self.decide()
        self.api.failure = ToolError("lost provider response")
        attempt = self.run_claim(self.claim())["attempt_id"]
        for _ in range(2):
            outcome = worker.reconcile(
                self.ledger, self.client, attempt, "succeeded", "test-audit-id"
            )
            self.assertEqual(outcome["status"], "succeeded")
        with store.transaction(self.ledger) as db:
            self.assertEqual(
                db.execute("SELECT status FROM password_pickup").fetchone()[0], "ready"
            )
        self.assertEqual(len(self.api.calls), 1)
        self.assertEqual(self.detail()["items"][0]["execution"]["status"], "succeeded")
        with self.assertRaises(ValueError):
            worker.reconcile(
                self.ledger, self.client, attempt, "failed", "test-audit-id"
            )

    def test_lease_expiry_and_partial_selection(self):
        selected = {**self.decision, "selected_item_ids": self.ids[:1]}
        self.assertEqual(self.decide(selected).status_code, 200)
        old = self.claim()
        old_id = worker.inspect_claim(old, self.config)[1]
        with store.transaction(self.config["database"]) as db:
            db.execute("UPDATE attempts SET until_at=?", (now().isoformat(),))
        new = self.claim()
        self.assertNotEqual(worker.inspect_claim(new, self.config)[1], old_id)
        self.assertEqual(
            self.http.post(
                PREFIX + "/attempts/" + old_id + "/start",
                json={},
                headers=self.headers("executor"),
            ).status_code,
            409,
        )
        self.assertEqual(self.run_claim(new)["status"], "succeeded")
        self.assertIsNone(self.claim())
        self.assertEqual(self.detail()["execution_status"], "succeeded")

    def test_preexisting_sshsig_consumption(self):
        self.decide()
        with store.transaction(self.ledger) as db:
            db.execute(
                "INSERT INTO approvals VALUES(?,?,?,?,?,?)",
                (self.ids[0], "test", "test", "{}", now().isoformat(), "succeeded"),
            )
        self.assertEqual(self.run_claim(self.claim())["status"], "failed")
        self.assertEqual(self.detail()["items"][1]["execution"]["status"], "skipped")
        self.assertFalse(self.api.calls)

    def test_isolated_routes_and_enrollment(self):
        cfg = {k: self.config[k] for k in ("database", "bff_token", "bff_signing_key")}
        with TestClient(
            broker.application({**cfg, "owner_subject": None}, isolated=True)
        ) as test:
            self.assertEqual(
                test.get(PREFIX + "/requests", headers=self.headers("bff")).status_code,
                200,
            )
            self.assertEqual(
                test.post(DECISIONS, json={}, headers=self.headers("bff")).status_code,
                403,
            )
            for route in (
                "/claims",
                "/submissions",
                "/attempts/any/start",
                "/attempts/any/result",
            ):
                self.assertEqual(
                    test.post(
                        PREFIX + route, json={}, headers=self.headers("executor")
                    ).status_code,
                    404,
                )
        with (
            TestClient(
                broker.application(
                    {**cfg, "owner_subject": "site-user-1"}, isolated=True
                )
            ) as test,
            patch.object(self, "http", test),
        ):
            self.assertEqual(self.decide().status_code, 200)
            self.assertEqual(self.detail()["execution_status"], "waiting")
            self.assertEqual(
                test.post(
                    PREFIX + "/claims", json={}, headers=self.headers("executor")
                ).status_code,
                404,
            )

    @unittest.skipUnless(
        shutil.which("node"), "requires Node for independent crypto interoperability"
    )
    def test_node_jws_interoperability(self):
        raw = canonical(self.decision)
        params = {
            "key": self.config["bff_signing_key"],
            "claims": {
                "iss": BFF,
                "aud": "workday-approval-service",
                "sub": "site-user-1",
                "iat": int(time.time()),
                "exp": int(time.time()) + 60,
                "jti": str(uuid4()),
                "method": "POST",
                "path": DECISIONS,
                "body_sha256": digest(raw),
            },
        }
        node = """const crypto=require('node:crypto'),p=JSON.parse(require('fs').readFileSync(0));
const encode=x=>Buffer.from(JSON.stringify(x)).toString('base64url');
const input=encode({alg:'HS256',typ:'workday-human-decision+jwt'})+'.'+encode(p.claims);
process.stdout.write(input+'.'+crypto.createHmac('sha256',p.key).update(input).digest('base64url'));"""
        token = subprocess.check_output(
            ["node", "-e", node], input=canonical(params)
        ).decode()
        result = self.http.post(
            DECISIONS,
            content=raw,
            headers={
                **self.headers("bff"),
                "content-type": "application/json",
                "Idempotency-Key": self.decision["idempotency_key"],
                "X-Workday-Human-Attestation": token,
            },
        )
        self.assertEqual(result.status_code, 200)
        verify = """const crypto=require('node:crypto'),p=JSON.parse(require('fs').readFileSync(0));
const [a,b,s]=p.receipt.split('.');
process.exit(crypto.verify(null,Buffer.from(a+'.'+b),p.key,Buffer.from(s,'base64url')) ? 0 : 1);"""
        subprocess.run(
            ["node", "-e", verify],
            input=canonical(
                {
                    "receipt": self.claim()["receipt"],
                    "key": self.config["trusted_keys"]["test"],
                }
            ),
            check=True,
        )

    def test_registered_unrelated_workflow(self):
        from typing import Literal
        from uuid import UUID

        from pydantic import Field

        from gamcp.hub.protocol import Model

        class Document(Model):
            id: UUID
            workflow: Literal["test.document"]
            reason: str
            heading: str = Field(min_length=1, max_length=100)

        def inspect(doc):
            item = {
                "id": str(doc.id),
                "action": "document.update",
                "title": "Update heading",
                "target": "Synthetic document",
                "depends_on": [],
                "warnings": [],
                "execution": {"status": "not_started"},
                "fields": [
                    {
                        "id": "heading",
                        "label": "Heading",
                        "kind": "text",
                        "value": doc.heading,
                    }
                ],
            }
            return [item], now() + timedelta(minutes=5)

        definition = {
            "id": "test.document",
            "version": "1",
            "label": "Document",
            "description": "Test registration",
            "icon": "document",
        }
        reg = Workflow(
            definition, "producer", "other-executor", Document.model_validate, inspect
        )
        with TestClient(
            broker.application(self.config, Registry((DIRECTORY, reg)))
        ) as api:
            resp = api.post(
                PREFIX + "/submissions",
                json={
                    "id": str(uuid4()),
                    "workflow": "test.document",
                    "reason": "test",
                    "heading": "Changed heading",
                },
                headers=self.headers("producer"),
            )
            self.assertEqual(resp.status_code, 200, resp.text)
            self.assertEqual(
                resp.json()["request"]["items"][0]["fields"][0]["value"],
                "Changed heading",
            )
            listing = api.get(
                PREFIX + "/requests?workflow=test.document", headers=self.headers("bff")
            ).json()
            self.assertEqual(len(listing["requests"]), 1)


if __name__ == "__main__":
    unittest.main()
