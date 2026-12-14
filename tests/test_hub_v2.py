"""Synthetic, in-process broker, executor and provider. No network or live credentials."""

import copy
import json
import os
import secrets
import shutil
import subprocess
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from typing import Literal
from unittest.mock import patch
from uuid import UUID, uuid4

import jwt
import test_workday
from pydantic import AwareDatetime
from starlette.testclient import TestClient

from deploy.pilot import dispatch_listener
from gamcp.hub import broker, dispatch, store, worker
from gamcp.hub.dispatch import PREFIX
from gamcp.hub.protocol import (
    AUDIENCE,
    BFF,
    POLICY,
    TENANT,
    Model,
    canonical,
    digest,
    now,
)
from gamcp.hub.registrations import GAMCP, Adapter
from gamcp.hub.registry import Workflow


class Local:
    def __init__(self, test):
        self.test = test

    def post(self, path, data):
        result = self.test.send("executor", path, data)
        result.raise_for_status()
        return result.json()

    def request(self, method, path):
        result = self.test.send("executor", path)
        result.raise_for_status()
        return result.json()


class HubTest(unittest.TestCase):
    def setUp(self):
        base = test_workday.WorkdayTest()
        self.addCleanup(base.doCleanups)
        base.setUp()
        self.base = base
        self.config = copy.deepcopy(base.config)
        self.file = base.directory / "directory.json"
        self.policy = {
            "schema_version": 1,
            "integration_id": "gamcp",
            "integration_name": "GAMCP",
            "tenant": TENANT,
            "workflow": "google-workspace.directory",
            "workflow_version": "1",
            "policy_version": POLICY,
            "audience": AUDIENCE,
            "actions": ["user.create", "member.create"],
            "executable_actions": ["user.create", "member.create"],
            **{role: role for role in ("admin", "producer", "executor", "bff")},
        }
        self.write(self.file, self.policy)
        self.principals = {
            name: {"role": name, "token": secrets.token_hex(32)}
            for name in ("producer", "executor", "admin", "bff")
        }
        self.principals["bff"]["signing_key"] = secrets.token_hex(32)
        self.principals["executor"].update(
            dispatch_origin="https://executor.invalid",
            dispatch_token=secrets.token_hex(32),
            execution_subject=self.config["owner_subject"],
        )
        self.config["approval_hub"] = {
            "registrations": [str(self.file)],
            "principals": self.principals,
        }
        self.tokens = []
        self.http = TestClient(broker.application(self.config, push=self.push))
        self.addCleanup(self.http.close)
        self.sha = self.send("admin", "/admin/registrations").json()["registrations"][
            0
        ]["registration_sha256"]
        for status in ("draft", "validated", "enabled"):
            self.assertEqual(self.transition(status).status_code, 200)
        self.host = {
            "origin": "https://broker.invalid",
            "executor_token": self.principals["executor"]["token"],
            "dispatch": {
                **{
                    k: self.policy[k]
                    for k in (
                        "audience",
                        "executor",
                        "tenant",
                        "workflow",
                        "workflow_version",
                        "policy_version",
                        "integration_id",
                    )
                },
                "registration_sha256": self.sha,
                "execution_subject": self.config["owner_subject"],
                "dispatch_token": self.principals["executor"]["dispatch_token"],
            },
            **{
                k: self.config[k]
                for k in ("pickup_key", "trusted_keys", "owner_subject")
            },
        }
        self.users = base.synthetic_users("fixture@" + TENANT)
        self.delays = []
        self.listener = TestClient(
            dispatch_listener.application(
                self.host,
                transport=Local(self),
                ledger=base.ledger,
                sleep=self.delays.append,
                provider_profiles={"users": self.users, "members": base.api},
            )
        )
        self.addCleanup(self.listener.close)
        self.row, self.wire = self.submit()
        self.data = self.decision(self.row)

    @staticmethod
    def write(path, data):
        path.write_bytes(canonical(data))
        path.chmod(0o600)

    def send(self, role, path, data=None):
        return self.http.request(
            "GET" if data is None else "POST",
            PREFIX + path,
            json=data,
            headers={"Authorization": "Bearer " + self.principals[role]["token"]},
        )

    def transition(self, status):
        return self.send(
            "admin",
            "/admin/registrations",
            {"registration_sha256": self.sha, "status": status},
        )

    def submit(self, role="MEMBER"):
        wire = copy.deepcopy(self.base.wire)
        wire["id"] = str(uuid4())
        uid = str(uuid4())
        for index, original in enumerate((self.base.user, self.base.member)):
            p = original.model_copy(
                deep=True, update={"proposal_id": uuid4() if index else UUID(uid)}
            )
            p.change.values["email" if index else "primaryEmail"] = "fixture@" + TENANT
            if index:
                p.change.values["role"] = role
            wire["items"][index] = {
                "approval_json": p.signed_bytes().decode(),
                "depends_on": [uid] if index else [],
            }
        res = self.send("producer", "/submissions", wire)
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["request"], wire

    def decision(self, row):
        return {
            "id": row["id"],
            "expected_revision": 1,
            "manifest_sha256": row["manifest_sha256"],
            "selected_item_ids": [i["id"] for i in row["items"]],
            "idempotency_key": str(uuid4()),
            "decision": "approved",
            "execution_intent": "execute_now",
        }

    def act(self, data, endpoint="/human-decisions", **overrides):
        raw = canonical(data)
        claims = {
            "sub": self.config["owner_subject"],
            "iss": BFF,
            "aud": "workday-approval-service",
            "iat": int(time.time()),
            "exp": int(time.time()) + 60,
            "jti": str(uuid4()),
            "method": "POST",
            "path": PREFIX + endpoint,
            "body_sha256": digest(raw),
            **overrides,
        }
        token = jwt.encode(
            claims,
            self.principals["bff"]["signing_key"],
            algorithm="HS256",
            headers={"typ": "workday-human-decision+jwt"},
        )
        return self.http.post(
            PREFIX + endpoint,
            content=raw,
            headers={
                "Authorization": "Bearer " + self.principals["bff"]["token"],
                "Content-Type": "application/json",
                "Idempotency-Key": data["idempotency_key"],
                "X-Workday-Human-Attestation": token,
            },
        )

    def detail(self):
        return self.send("bff", "/requests/" + self.row["id"]).json()["request"]

    def receive(self, token):
        return self.listener.post(
            dispatch.DISPATCH,
            json={"authorization": token},
            headers={
                "Authorization": "Bearer " + self.host["dispatch"]["dispatch_token"]
            },
        )

    async def push(self, principal, token, key):
        self.tokens.append(token)
        import asyncio

        (await asyncio.to_thread(self.receive, token)).raise_for_status()

    def test_execute_now_and_duplicate_event_use_real_batch(self):
        self.assertTrue(self.row["capabilities"]["approve_and_execute"])
        self.assertEqual(
            self.act(self.data).json()["request"]["execution_authorization"]["status"],
            "queued",
        )
        row = self.detail()
        self.assertEqual(row["execution_status"], "succeeded", row["events"])
        self.assertEqual(row["execution_authorization"]["status"], "completed")
        self.assertEqual(self.act(self.data).json()["request"], row)
        self.assertEqual(len(self.tokens), 1)
        self.assertEqual(self.receive(self.tokens[0]).status_code, 409)
        self.assertEqual(self.delays, [10])
        self.assertEqual((len(self.users.calls), len(self.base.api.calls)), (1, 1))
        self.assertNotIn(self.users.calls[0][2]["password"], json.dumps(row))
        with store.transaction(self.base.ledger) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM approvals").fetchone()[0], 2
            )
            self.assertEqual(
                db.execute("SELECT proposal FROM approvals ORDER BY rowid").fetchone()[
                    0
                ],
                self.wire["items"][0]["approval_json"],
            )
        self.assertNotIn("approval_json", json.dumps(row))

    def test_execute_later_and_v1_isolation(self):
        decision = dict(self.data, execution_intent="approve_only")
        self.assertTrue(self.act(decision).json()["request"]["capabilities"]["execute"])
        self.assertEqual(self.tokens, [])
        self.assertIsNone(self.base.claim())
        self.assertEqual(self.base.submit(self.wire).status_code, 409)
        self.assertEqual(
            self.base.http.get(
                "/api/approvals/v1/requests/" + self.row["id"],
                headers=self.base.headers("bff"),
            ).status_code,
            404,
        )
        self.assertEqual(
            self.send("bff", "/requests/" + self.base.state["id"]).status_code, 404
        )
        self.assertEqual(
            self.send("producer", "/submissions", self.base.wire).status_code, 409
        )
        payload = {
            k: v
            for k, v in self.data.items()
            if k not in {"decision", "execution_intent"}
        }
        path = "/execution-authorizations"
        self.assertEqual(self.act(payload, path).status_code, 409)
        payload["idempotency_key"] = str(uuid4())
        self.assertEqual(
            self.act(
                dict(payload, selected_item_ids=payload["selected_item_ids"][::-1]),
                path,
            ).status_code,
            409,
        )
        self.assertEqual(self.act(payload, path, body_sha256="0" * 64).status_code, 403)
        self.assertEqual(self.act(payload, path).status_code, 200)
        self.assertEqual(self.act(payload, path).status_code, 200)
        self.assertEqual(len(self.tokens), 1)
        self.assertEqual(self.detail()["execution_status"], "succeeded")

    def test_combined_rollback_selection_and_rejection(self):
        row, _ = self.submit(role="OWNER")
        data = self.decision(row)
        ids = data["selected_item_ids"]
        self.assertEqual(row["capabilities"]["executable_item_ids"], ids[:1])
        caps = self.send(
            "bff",
            "/requests/" + row["id"] + "/capabilities",
            {"selected_item_ids": ids},
        )
        self.assertFalse(caps.json()["capabilities"]["approve_and_execute"])
        self.assertEqual(self.act(data).status_code, 403)
        self.assertEqual(
            self.act(dict(data, selected_item_ids=ids[1:])).status_code, 422
        )
        self.assertEqual(
            self.send("bff", "/requests/" + row["id"]).json()["request"]["decision"][
                "status"
            ],
            "pending",
        )
        self.assertEqual(
            self.act(dict(data, selected_item_ids=ids[:1])).status_code, 200
        )
        self.assertEqual(len(self.users.calls), 1)
        self.assertEqual(self.base.api.calls, [])
        reject = dict(self.data, selected_item_ids=[], decision="rejected")
        self.assertEqual(self.act(reject).status_code, 422)
        self.assertEqual(
            self.act(dict(reject, execution_intent="approve_only")).status_code, 200
        )
        self.assertEqual(self.detail()["decision"]["status"], "rejected")
        self.assertEqual(len(self.tokens), 1)

    def test_admin_lifecycle_and_identity(self):
        self.assertEqual(self.send("producer", "/admin/registrations").status_code, 401)
        self.assertEqual(self.send("admin", "/submissions", self.wire).status_code, 401)
        self.assertEqual(self.send("executor", "/requests").status_code, 401)
        self.assertEqual(self.send("bff", "/claims/batch", {}).status_code, 401)
        self.assertEqual(
            self.send("bff", "/integrations").json()["integrations"][0]["id"], "gamcp"
        )
        self.assertEqual(self.transition("draft").status_code, 409)
        self.assertEqual(self.transition("suspended").status_code, 200)
        self.assertEqual(self.send("producer", "/workflows").json()["workflows"], [])
        self.assertEqual(self.act(self.data).status_code, 403)
        self.assertFalse(self.detail()["capabilities"]["approve"])
        self.assertEqual(self.transition("enabled").status_code, 200)
        self.assertEqual(self.transition("retired").status_code, 200)
        self.assertEqual(self.transition("enabled").status_code, 409)
        events = self.send("admin", f"/admin/registrations/{self.sha}/events").json()[
            "events"
        ]
        self.assertEqual(len(events), 6)
        self.assertNotIn("token", json.dumps(events))

    def test_no_policy_widening_or_unsigned_changes(self):
        for policy in (
            dict(self.policy, callback_url="https://example.invalid"),
            dict(self.policy, executable_actions=["group.delete"]),
            dict(self.policy, tenant="other"),
            dict(self.policy, actions=["user.delete"], executable_actions=[]),
        ):
            self.write(self.file, policy)
            with self.assertRaises(ValueError):
                broker.application(self.config)
        self.write(self.file, self.policy)
        self.principals["producer"]["token"] = self.config["bff_token"]
        with self.assertRaises(ValueError):
            broker.application(self.config)
        self.assertEqual(self.act(self.data, sub="other").status_code, 403)
        self.assertEqual(
            self.act(
                self.data,
                body_sha256=digest(
                    canonical(dict(self.data, execution_intent="approve_only"))
                ),
            ).status_code,
            403,
        )
        self.assertEqual(self.act(dict(self.data, runner="other")).status_code, 422)
        self.assertEqual(
            self.act(dict(self.data, expected_revision=2)).status_code, 409
        )
        self.assertEqual(self.tokens, [])

    def test_concurrent_authorizations_single_grant(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(self.act, [self.data, self.data]))
        self.assertEqual([r.status_code for r in results], [200, 200])
        self.assertEqual(len(self.tokens), 1)
        self.assertEqual(len(self.users.calls), 1)

    def test_suspension_after_claim_blocks_start_and_v1_bypass(self):
        original = Local.post
        seen = []

        def intercept(client, path, data):
            if path.endswith("/start"):
                seen.append(path)
                self.assertEqual(
                    self.send(
                        "executor", path, {"authorization_id": str(uuid4())}
                    ).status_code,
                    409,
                )
                self.assertEqual(
                    self.base.http.post(
                        "/api/approvals/v1" + path,
                        headers=self.base.headers("executor"),
                        json={},
                    ).status_code,
                    404,
                )
                self.transition("suspended")
            return original(client, path, data)

        with patch.object(Local, "post", intercept):
            self.act(self.data)
        self.assertEqual(len(seen), 1)
        self.assertEqual(
            self.detail()["execution_authorization"]["status"], "uncertain"
        )
        self.assertEqual(self.users.calls, [])

    def test_missing_or_tampered_receipt_cannot_start(self):
        original = Local.post
        seen = []

        def intercept(client, path, data):
            result = original(client, path, data)
            if path.endswith("/batch"):
                seen.append(data)
                result["claim"]["receipt"] = self.tokens[-1]
            return result

        with patch.object(Local, "post", intercept):
            self.act(self.data)
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.users.calls, [])
        self.assertEqual(self.receive(self.tokens[0] + "x").status_code, 403)
        self.assertEqual(
            self.listener.post(
                dispatch.DISPATCH, json={"authorization": self.tokens[0]}
            ).status_code,
            401,
        )
        self.assertEqual(self.detail()["items"][0]["execution"]["status"], "claimed")

    def test_interrupted_dispatch_recovery(self):
        async def interrupted(*args):
            pass

        with patch.object(dispatch, "deliver", interrupted):
            self.act(self.data)
        self.assertEqual(self.detail()["execution_authorization"]["status"], "queued")
        with TestClient(broker.application(self.config, push=self.push)):
            pass
        self.assertEqual(len(self.tokens), 1)
        self.assertEqual(self.detail()["execution_status"], "succeeded")
        with TestClient(broker.application(self.config, push=self.push)):
            pass
        self.assertEqual(len(self.tokens), 1)

    def test_uncertain_reconciliation_and_versioned_reporting(self):
        self.users.failure = ConnectionError("ambiguous")
        self.act(self.data)
        row = self.detail()
        attempt = row["items"][0]["execution"]["reference"]
        self.assertEqual(row["execution_authorization"]["status"], "uncertain")
        with store.transaction(self.config["database"]) as db:
            db.execute(
                "UPDATE attempts SET until_at=? WHERE id=?",
                ((now() - timedelta(seconds=5)).isoformat(), attempt),
            )
        self.transition("suspended")
        local = Local(self)
        local.registration = self.sha
        self.assertEqual(
            worker.reconcile(
                self.base.ledger, local, attempt, "succeeded", "external-reference"
            )["status"],
            "succeeded",
        )
        worker.flush(self.base.ledger, self.base.client)
        worker.flush(self.base.ledger, local)
        self.assertEqual(self.detail()["items"][0]["execution"]["status"], "succeeded")
        self.assertEqual(len(self.users.calls), 1)

    def test_workday_handler(self):
        """The optional external checkout is never downloaded or contacted."""
        service = os.environ.get("WORKDAY_TEST_SERVICE")
        if not service or not shutil.which("node"):
            self.skipTest(
                "Set WORKDAY_TEST_SERVICE to a local Workday service.ts and provide Node 24"
            )
        self.submit()
        env = {
            "WORKDAY_OWNER_EMAIL": "test@example.invalid",
            "WORKDAY_APPROVALS_KEY": secrets.token_hex(32),
            "WORKDAY_APPROVAL_V2_API_URL": "https://synthetic.invalid",
            "WORKDAY_APPROVAL_V2_API_TOKEN": self.principals["bff"]["token"],
            "WORKDAY_APPROVAL_V2_BFF_SIGNING_KEY": self.principals["bff"][
                "signing_key"
            ],
        }
        with subprocess.Popen(
            ["node", str(Path(__file__).with_name("workday_v2_interop.mjs")), service],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        ) as process:

            def reply(data):
                process.stdin.write(json.dumps(data) + "\n")
                process.stdin.flush()

            reply({"env": env, "subject": self.host["owner_subject"]})
            success = False
            for line in process.stdout:
                call = json.loads(line)
                if call.get("success"):
                    success = True
                    break
                self.assertTrue(call["path"].startswith(PREFIX + "/"))
                if call["path"].endswith("/human-decisions"):
                    self.users.calls.clear()
                result = self.http.request(
                    call.get("method", "GET"),
                    call["path"],
                    content=call.get("body"),
                    headers=call["headers"],
                )
                reply({"status": result.status_code, "body": result.json()})
            self.assertEqual(process.wait(timeout=10), 0)
            self.assertTrue(success)
            self.assertEqual(len(self.tokens), 2)

    def test_distinct_dispatches_wait_in_executor_order(self):
        import asyncio

        second, _ = self.submit()
        observed = []

        async def hold(principal, token, key):
            observed.append("start")
            await asyncio.sleep(0.03)
            self.users.calls.clear()
            await self.push(principal, token, key)
            observed.append("end")

        with TestClient(broker.application(self.config, push=hold)) as app:
            self.http = app
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(self.act, [self.data, self.decision(second)]))
            self.assertTrue(all(res.status_code == 200 for res in results))
            self.assertEqual(observed, ["start", "end", "start", "end"])
            self.assertEqual(len(self.base.api.calls), 2)

    def test_one_person_and_disabled_restart(self):
        wire = copy.deepcopy(self.wire)
        wire["id"] = str(uuid4())
        wire["items"][1]["approval_json"] = self.base.member.signed_bytes().decode()
        self.assertEqual(
            self.send("producer", "/submissions", wire).json()["error"]["code"],
            "one_person_required",
        )
        self.act(dict(self.data, execution_intent="approve_only"))
        with TestClient(broker.application(self.base.config)) as app:
            self.assertEqual(app.get(PREFIX + "/requests").status_code, 404)
            executor = test_workday.LocalClient(app, self.base.config["executor_token"])
            self.assertIsNone(executor.post("/claims", {})["claim"])
            self.assertIsNone(
                executor.post(
                    "/claims/batch",
                    {
                        "request_id": self.row["id"],
                        "manifest_sha256": self.row["manifest_sha256"],
                        "selected_item_ids": self.data["selected_item_ids"],
                        "completed_attempt_ids": [],
                    },
                )["claim"]
            )

    def test_unrelated_document_adapter_and_scopes(self):
        class Document(Model):
            workflow: Literal["test.document"]
            workflow_version: Literal["1"]
            tenant: Literal["fixture.invalid"]
            id: UUID
            item_id: UUID
            reason: str
            document: str
            expires_at: AwareDatetime

        def project(sub):
            return [
                {
                    "id": str(sub.item_id),
                    "action": "document.publish",
                    "title": "Publish document",
                    "target": sub.document,
                    "depends_on": [],
                    "warnings": [],
                    "fields": [
                        {
                            "id": "document",
                            "label": "Document",
                            "kind": "text",
                            "value": sub.document,
                        }
                    ],
                    "execution": {"status": "not_started"},
                }
            ], sub.expires_at

        workflow = Workflow(
            {
                "id": "test.document",
                "version": "1",
                "label": "Documents",
                "description": "Synthetic adapter",
                "icon": "document",
            },
            "docs-producer",
            "docs-worker",
            Document.model_validate,
            project,
        )
        adapter = Adapter(
            workflow,
            "fixture.invalid",
            "doc-v1",
            "doc-host",
            frozenset(["document.publish"]),
            lambda sub, items, selected: (
                False if sub.document == "Restricted" else None
            ),
            lambda sub: {str(sub.item_id): {"document": sub.document}},
        )
        file = self.base.directory / "document.json"
        reg = dict(
            self.policy,
            integration_id="documents",
            integration_name="Documents",
            workflow="test.document",
            policy_version="doc-v1",
            audience="doc-host",
            tenant="fixture.invalid",
            producer="docs-producer",
            executor="docs-worker",
            actions=["document.publish"],
            executable_actions=["document.publish"],
        )
        self.write(file, reg)
        self.config["approval_hub"]["registrations"].append(str(file))
        self.principals["docs-producer"] = {
            "role": "producer",
            "token": secrets.token_hex(32),
        }
        self.principals["docs-worker"] = dict(
            self.principals["executor"],
            token=secrets.token_hex(32),
            dispatch_token=secrets.token_hex(32),
            dispatch_origin="https://docs.invalid",
        )
        published = []

        async def publish(principal, token, key):
            pins = dict(
                self.host["dispatch"],
                **{
                    k: reg[k]
                    for k in (
                        "audience",
                        "workflow",
                        "policy_version",
                        "tenant",
                        "executor",
                        "integration_id",
                    )
                },
                registration_sha256=self.sha,
            )
            host = dict(self.host, dispatch=pins)
            grant = dispatch.verify(token, host, dispatch.GRANT)
            target = {
                k: grant[k]
                for k in (
                    "authorization_id",
                    "request_id",
                    "manifest_sha256",
                    "selected_item_ids",
                )
            }
            target["completed_attempt_ids"] = []
            self.assertEqual(
                self.send("executor", "/claims/batch", target).status_code, 404
            )
            claim = self.send("docs-worker", "/claims/batch", target).json()["claim"]
            receipt = dispatch.verify(
                claim["receipt"], dict(host, active_grant=grant), dispatch.RECEIPT
            )
            self.assertEqual(
                digest(canonical(claim["manifest"])), receipt["manifest_sha256"]
            )
            parsed = Document.model_validate(claim["manifest"])
            self.assertEqual(str(parsed.item_id), receipt["item_id"])
            attempt = "/attempts/" + receipt["attempt_id"]
            self.assertEqual(
                self.send(
                    "docs-worker", attempt + "/start", {"authorization_id": key}
                ).status_code,
                200,
            )
            published.append(parsed.document)
            self.send(
                "docs-worker", attempt + "/result", {"status": "succeeded"}
            ).raise_for_status()

        self.http = TestClient(
            broker.application(self.config, adapters=[GAMCP, adapter], push=publish)
        )
        self.addCleanup(self.http.close)
        self.sha = self.send("admin", "/admin/registrations").json()["registrations"][
            1
        ]["registration_sha256"]
        for status in ("draft", "validated", "enabled"):
            self.transition(status).raise_for_status()
        wire = {
            "workflow": "test.document",
            "workflow_version": "1",
            "tenant": "fixture.invalid",
            "id": str(uuid4()),
            "item_id": str(uuid4()),
            "reason": "Synthetic test",
            "document": "Example",
            "expires_at": (now() + timedelta(minutes=10)).isoformat(),
        }
        self.assertEqual(self.send("producer", "/submissions", wire).status_code, 403)
        self.assertEqual(
            self.send(
                "docs-producer", "/submissions", dict(wire, title="forged")
            ).status_code,
            422,
        )
        for fields in (
            [],
            [
                {
                    "id": "document",
                    "label": "Document",
                    "kind": "text",
                    "value": "inaccurate",
                }
            ],
            [
                {
                    "id": "document",
                    "label": "Document",
                    "kind": "html",
                    "value": "Example",
                }
            ],
        ):

            def incomplete(sub, fields=fields):
                items, expiry = project(sub)
                items[0]["fields"] = fields
                return items, expiry

            from dataclasses import replace

            altered = replace(adapter, workflow=replace(workflow, inspect=incomplete))
            previous = self.http
            with TestClient(
                broker.application(self.config, adapters=[GAMCP, altered], push=publish)
            ) as app:
                self.http = app
                self.assertEqual(
                    self.send("docs-producer", "/submissions", wire).status_code, 422
                )
            self.http = previous
        blocked = self.send(
            "docs-producer",
            "/submissions",
            dict(wire, id=str(uuid4()), item_id=str(uuid4()), document="Restricted"),
        ).json()["request"]
        self.assertFalse(blocked["capabilities"]["approve_and_execute"])
        self.assertEqual(self.act(self.decision(blocked)).status_code, 403)
        row = self.send("docs-producer", "/submissions", wire).json()["request"]
        self.assertEqual(
            self.send("producer", "/submissions/" + row["id"]).status_code, 404
        )
        self.assertEqual(row["items"][0]["fields"][0]["value"], wire["document"])
        self.act(self.decision(row)).raise_for_status()
        self.assertEqual(published, ["Example"])

    def test_replay_path_binding_and_expired_grant(self):
        self.assertEqual(
            self.act(self.data, path=PREFIX + "/execution-authorizations").status_code,
            403,
        )
        jti = str(uuid4())
        self.assertEqual(
            self.act(
                dict(self.data, execution_intent="approve_only"), jti=jti
            ).status_code,
            200,
        )
        self.assertEqual(
            self.act(self.data, jti=jti).json()["error"]["code"], "attestation_replay"
        )
        payload = {
            k: v
            for k, v in self.data.items()
            if k not in {"decision", "execution_intent"}
        }
        payload["idempotency_key"] = str(uuid4())
        future = now() + timedelta(hours=1)
        with (
            patch("gamcp.hub.hub_v2.now", return_value=future),
            patch.object(store, "now", return_value=future),
        ):
            self.assertEqual(
                self.act(payload, "/execution-authorizations").json()["error"]["code"],
                "approval_expired",
            )
            self.assertEqual(self.detail()["execution_status"], "skipped")
            self.assertEqual(self.tokens, [])

    def test_host_delegation_and_expiry_pins(self):
        self.act(self.data)
        token = self.tokens[0]
        for key in (
            "workflow",
            "policy_version",
            "tenant",
            "executor",
            "registration_sha256",
            "execution_subject",
        ):
            with patch.dict(self.host["dispatch"], {key: "mismatch"}):
                self.assertEqual(self.receive(token).status_code, 403)
        with patch.dict(self.host, {"trusted_keys": {}}):
            self.assertEqual(self.receive(token).status_code, 403)
        from gamcp.hub.security import private_key

        claims = dispatch.verify(token, self.host, dispatch.GRANT)
        expired = dict(claims, iat=int(time.time()) - 60, exp=int(time.time()) - 1)
        expired_token = dispatch.sign(
            self.config,
            private_key(self.config["receipt_private_key"]),
            expired,
            dispatch.GRANT,
        )
        self.assertEqual(self.receive(expired_token).status_code, 403)
        self.assertEqual(len(self.users.calls), 1)

    @unittest.skipUnless(shutil.which("node"), "Node required for Ed25519 verification")
    def test_v2_cross_language_grant_and_receipt(self):
        receipts = []
        original = Local.post

        def capture(client, path, data):
            result = original(client, path, data)
            if path == "/claims/batch":
                receipts.append(result["claim"]["receipt"])
            return result

        with patch.object(Local, "post", capture):
            self.act(self.data)
        self.assertEqual(len(receipts), 2)
        script = r"""
        const crypto = require("node:crypto");
        const assert = require("node:assert/strict");
        const {tokens,key,ids,sha,rid} = JSON.parse(require("node:fs").readFileSync(0));
        let grant;
        for (const [i,token] of tokens.entries()) {
          const [h,p,s] = token.split(".");
          assert(crypto.verify(null,Buffer.from(h+"."+p),key,Buffer.from(s,"base64url")));
          const header = JSON.parse(Buffer.from(h,"base64url"));
          assert.equal(header.alg,"EdDSA");
          assert.equal(header.typ,i ? "workday-execution-v2+jwt" : "workday-authorization+jwt");
          const {item_id,attempt_id,...claims} = JSON.parse(Buffer.from(p,"base64url"));
          if (!i) grant=claims;
          else {
             assert.equal(item_id,ids[i-1]);
             assert(attempt_id);
             assert.deepEqual(claims,grant);
          }
          assert.deepEqual(claims.selected_item_ids,ids);
          assert.equal(claims.registration_sha256,sha);
          assert.equal(claims.request_id,rid);
        }
        """
        subprocess.run(
            ["node", "-e", script],
            input=canonical(
                {
                    "tokens": self.tokens + receipts,
                    "key": self.host["trusted_keys"]["test"],
                    "ids": self.data["selected_item_ids"],
                    "sha": self.sha,
                    "rid": self.row["id"],
                }
            ),
            check=True,
        )

    def test_mcp_opt_in_fixed_v2_routes(self):
        import asyncio
        from contextlib import contextmanager

        from gamcp.server import build_server

        file = self.base.directory / "producer.json"
        origin = "https://synthetic.invalid"
        self.write(
            file,
            {
                "origin": origin,
                "api_version": "v2",
                "producer_token": self.principals["producer"]["token"],
            },
        )
        calls = []

        @contextmanager
        def adapter(method, url, **options):
            calls.append((method, url))
            self.assertFalse(options["follow_redirects"])
            self.assertFalse(options["trust_env"])
            yield self.http.request(
                method,
                url.removeprefix(origin),
                headers=options["headers"],
                json=options["json"],
            )

        async def invoke():
            server = build_server()
            rid = self.row["id"]
            await server.call_tool(
                "submit_directory_approval",
                {
                    "request_id": rid,
                    "reason": self.wire["reason"],
                    "items": self.wire["items"],
                },
            )
            result = await server.call_tool(
                "get_directory_approval", {"request_id": rid}
            )
            self.assertIn(self.row["manifest_sha256"], str(result))

        with (
            patch.dict(os.environ, {"GAMCP_APPROVAL_PRODUCER_CONFIG": str(file)}),
            patch("gamcp.hub.client.httpx.stream", adapter),
        ):
            asyncio.run(invoke())
        self.assertEqual(
            calls,
            [
                ("POST", origin + PREFIX + "/submissions"),
                ("GET", origin + PREFIX + "/submissions/" + self.row["id"]),
            ],
        )
