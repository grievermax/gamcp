import asyncio
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.testclient import TestClient

from deploy.pilot import activation
from gamcp.access import CloudflareAccess
from gamcp.server import build_server


class RelayTest(unittest.TestCase):
    def test_http_only_opt_in_and_signed_delegation(self):
        host = "gamcp.invalid"
        operator = "operator@example.invalid"
        issuer = "https://test.cloudflareaccess.com"
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        now = int(time.time())
        assertion = jwt.encode(
            {
                "iss": issuer,
                "aud": "app-id",
                "sub": "operator",
                "type": "app",
                "email": operator,
                "iat": now,
                "exp": now + 120,
            },
            key,
            algorithm="RS256",
            headers={"kid": "test"},
        )
        target = {
            "request_id": str(uuid4()),
            "manifest_sha256": "a" * 64,
            "selected_item_ids": [str(uuid4())],
        }
        name = "execute_directory_batch"
        rpc = {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": name, "arguments": {"target": target}},
        }
        run = Mock(
            return_value={"request_id": target["request_id"], "status": "succeeded"}
        )
        with patch.dict(os.environ, {}, clear=True):
            self.assertNotIn(
                name, [t.name for t in asyncio.run(build_server(host).list_tools())]
            )
            os.environ["GAMCP_BATCH_OPERATOR_EMAIL"] = operator
            self.assertNotIn(
                name, [t.name for t in asyncio.run(build_server().list_tools())]
            )
            gateway = build_server(host)
            executor = activation.build_server(run, public_host=host)

        def authenticated(server):
            app = CloudflareAccess(
                server.streamable_http_app(),
                issuer=issuer,
                audience="app-id",
                email=operator,
            )
            app.keys.get_signing_key_from_jwt = Mock(
                return_value=SimpleNamespace(key=key.public_key())
            )
            return app

        backend = authenticated(executor)
        headers = {
            "accept": "application/json, text/event-stream",
            "cf-access-jwt-assertion": assertion,
            "authorization": "ignored",
        }
        with (
            TestClient(backend) as internal,
            TestClient(authenticated(gateway), base_url="https://" + host) as public,
        ):

            def forward(request):
                self.assertEqual(str(request.url), "http://directory-executor:8768/mcp")
                self.assertNotIn("authorization", request.headers)
                reply = internal.post(
                    "/mcp", headers=dict(request.headers), content=request.content
                )
                return httpx.Response(reply.status_code, content=reply.content)

            factory = httpx.AsyncClient
            with patch(
                "gamcp.hub.relay.httpx.AsyncClient",
                side_effect=lambda **kw: factory(
                    transport=httpx.MockTransport(forward), **kw
                ),
            ):
                self.assertEqual(public.post("/mcp", json=rpc).status_code, 401)
                run.assert_not_called()
                response = public.post("/mcp", json=rpc, headers=headers)
                self.assertEqual(
                    response.json()["result"]["structuredContent"], run.return_value
                )
                run.assert_called_once()
                self.assertEqual(run.call_args.args[0].model_dump(mode="json"), target)
                self.assertNotIn(assertion, response.text)
                backend.audience = "different-audience"
                denied = public.post("/mcp", json=rpc, headers=headers)
                self.assertTrue(denied.json()["result"]["isError"])
                self.assertNotIn(assertion, denied.text)
                run.assert_called_once()
