# Approval Hub v2 operator and integration guide

This is an opt-in implementation for a separately authorized rollout. The default broker exposes v1 only. Existing Workday, WhatsApp, manual execution and SSHSIG procedures continue unchanged. Never use a submission, decision, dispatch, claim, start, report or reconciliation to check readiness. Use a single scoped read and inspect the original IDs.

## Authority and rollout

**Approve only** saves the decision and leaves the selection waiting. **Approve & Execute** also authorizes the host for that exact selection. **Execute** adds the same authorization later to a previously approved, unchanged selection. Approval by itself never triggers a push. Both execution controls require independent host enrollment of the verified Sites subject as an operator, plus an enabled workflow and an eligible selection. The executor independently checks the signed grant, every receipt, the profile, Google tenant and native policy. It cannot verify a browser gesture itself. The trusted BFF must authenticate the owner, protect POSTs with CSRF and require an explicit execution choice. Protect its signing key accordingly.

1. Obtain separate deployment and credential authorization. Back up the broker database, shared executor ledger and custody state consistently. Upgrade **all** broker, executor and reporting binaries that can access either database. Run one broker process on one local SQLite primary. Keep polling and HTTP retries off. Do not run a pre-v2 broker against this database. It would mistake approved v2 requests for ordinary v1 work. Old reporters also lack journal routing.
2. Prepare an isolated installation with synthetic data and an injected provider. Apply the configuration and file protections from [the operator guide](workday-operations.md#installation-and-enrollment). Keep the producer, BFF, registry administrator and executor identities separate. Only the executor gets privileged profiles, journal and custody access. Provision independent, high-entropy secrets through the operator's secret manager. No placeholder below is a usable credential.
3. Install the reviewed adapter and registration file, then restart the broker with the protected configuration addition below. Review the scoped admin listing, register a draft, validate, verify the SHA-256 and operator delegation independently on the host, and explicitly enable. No API can install code, edit policy, set endpoints, upload credentials or grant itself membership.
4. Coordinate Workday preview and production separately with the Site owner. The Site BFF uses `WORKDAY_APPROVAL_V2_API_URL`, `WORKDAY_APPROVAL_V2_API_TOKEN` and `WORKDAY_APPROVAL_V2_BFF_SIGNING_KEY`, plus existing owner and CSRF configuration. The origin may be shared with v1. Keep all credentials distinct. Configure the proxy to preserve the signed path, raw JSON, Authorization, Idempotency-Key and X-Workday-Human-Attestation. Disable redirects, retries, caching and body/header logging. Restrict admin and executor routes to their service networks.
5. For the MCP producer, set `api_version` to `"v2"` alongside its existing `origin` and the new scoped `producer_token` in its protected file. Omission selects v1. Existing tool names and native payloads are unchanged. Use one fresh request per person. Drain v1 first or retain separate v1 status access. Choose the route before submission. Review-only actions have no alternative v2 execution route. Keep manual-only work on v1. Never resubmit a request to a different version or create overlapping proposals for the same pending effects.

### Example protected registration

Install one JSON file per tenant, workflow and version under a protected absolute directory. This example registers restricted GAMCP onboarding. It permits one root-OU user and up to three dependent ordinary memberships, or up to three ordinary additions for an existing internal account. The broker and executor independently enforce the restricted selection profile. Changes outside this profile cannot be dispatched, even when the individual action name is listed.

```json
{
  "schema_version": 1,
  "integration_id": "gamcp",
  "integration_name": "GAMCP",
  "tenant": "darulghufran.org",
  "workflow": "google-workspace.directory",
  "workflow_version": "1",
  "policy_version": "gamcp.directory.v1",
  "producer": "directory-producer",
  "executor": "directory-executor",
  "bff": "workday",
  "admin": "hub-admin",
  "actions": ["user.create", "member.create"],
  "executable_actions": ["user.create", "member.create"],
  "audience": "ghufran-gamcp-executor"
}
```

The following fragment goes in the existing broker file alongside its v1 keys, pinned `owner_subject`, Ed25519 receipt key and `kid`. Use the same enrolled Sites account identifier in place of `site-user-example` on both hosts. Omit all three executor delegation fields and use `executable_actions: []` for a deliberately review-only workflow. Changing that choice after registration requires a new adapter version.

```json
{
  "approval_hub": {
    "registrations": ["/etc/gamcp-broker/registrations/directory-v1.json"],
    "principals": {
      "directory-producer": {"role": "producer", "token": "<producer>"},
      "workday": {"role": "bff", "token": "<bff>", "signing_key": "<hmac>"},
      "hub-admin": {"role": "admin", "token": "<admin>"},
      "directory-executor": {
        "role": "executor",
        "token": "<executor>",
        "execution_subject": "site-user-example",
        "dispatch_origin": "https://executor.example.invalid",
        "dispatch_token": "<broker-to-listener>"
      }
    }
  }
}
```

### Scoped administrative lifecycle

All API paths below are relative to `/api/approvals/v2`. Use the dedicated bearer for the listed role. Every POST uses JSON.

* With the admin bearer, `GET /admin/registrations` lists only assigned files. Each record includes its policy, `registration_sha256` and current status. The digest covers canonical JSON of the array `[registration, owner_subject, dispatch_origin]`. File schema, installed adapter, policy, audience, identity bindings, origin and ceilings are validated on load, before a draft is available. The digest excludes secrets so they can rotate independently.
* `POST /admin/registrations` accepts only `{"registration_sha256":"<digest>","status":"draft"}` or the same shape with the next status. Follow `unregistered → draft → validated → enabled`. The validated transition records administrative acceptance of that exact prevalidated snapshot. An enabled registration can become suspended. Suspension blocks new work, claims and starts. Re-enable only after review of outstanding grants. Existing results, evidence and custody reports remain available. Any registered version can be retired permanently. Repeating the current state is a no-op. Changed policy, owner or routing requires a new version. Keep old files and credentials available for scoped recovery until all work is reconciled.
* `GET /admin/registrations/{registration_sha256}/events` returns lifecycle actor, time and transition history. `GET /integrations` and `GET /workflows` expose only enabled registrations assigned to the caller, including the action ceilings. Neither returns secrets or endpoints.

### Host opt-in

The privileged listener requires root-owned `/etc/gamcp-admin/workday-v2.json` with the following shape. Independently pin the approved registration digest and Ed25519 public keys. Use the existing protected custody key at `/etc/gamcp-pickup/key.json`, the two [restricted profiles](executor-activation.md#host-installation) and the same intact `/var/lib/gamcp-admin/approvals.sqlite3` used by the other execution paths. The listener never selects the full-write profile.

```json
{
  "origin": "https://broker.example.invalid",
  "executor_token": "<executor>",
  "owner_subject": "site-user-example",
  "trusted_keys": {"<kid>": "<Ed25519 public PEM>"},
  "dispatch": {
    "dispatch_token": "<broker-to-listener>",
    "registration_sha256": "<64 lowercase hex characters>",
    "execution_subject": "site-user-example",
    "tenant": "darulghufran.org",
    "workflow": "google-workspace.directory",
    "workflow_version": "1",
    "policy_version": "gamcp.directory.v1",
    "integration_id": "gamcp",
    "executor": "directory-executor",
    "audience": "ghufran-gamcp-executor"
  }
}
```

On an authorized host run `python -m deploy.pilot.dispatch_listener listen` from the reviewed checkout under the executor identity. The Dockerfile's `activation` target includes that module. For a container use the explicit entrypoint `/app/.venv/bin/python` and arguments `-m deploy.pilot.dispatch_listener listen`. The listener binds only `127.0.0.1:8769`. Place the private TLS reverse proxy in the same network namespace and forward only `POST /api/approvals/v2/dispatch`. Restrict ingress to the broker. Allow up to 300 seconds for the acknowledgment. Do not expose the executor as a public browser route. Neither the default server nor an existing operator service starts this listener.

## Integration contract

* Producers submit a strict adapter manifest via `POST /submissions`. For GAMCP use the [existing submission shape](workday-operations.md#submitting-and-executing), including workflow ID and version and the exact original native strings with final newlines. Read `GET /submissions/{id}` after a timeout. UUIDs and artifacts share the v1 ledger and retain their native deadline of at most 30 minutes.
* The BFF reads `GET /requests` with v1 filters, counts and pagination and `GET /requests/{id}`. Each review adds tenant, integration ID and name, capabilities and nullable execution authorization. `POST /requests/{id}/capabilities` takes `{"selected_item_ids":[...]}`. Check the exact combination before enabling a combined action. Individual item eligibility alone cannot prove batch eligibility.
* `POST /human-decisions` takes the v1 body plus required `execution_intent` of `approve_only` or `execute_now`. Rejection requires `approve_only` and an empty selection. `POST /execution-authorizations` takes only `id`, `expected_revision`, `manifest_sha256`, `selected_item_ids` and a fresh `idempotency_key`. Preserve the exact approved order. Use the v1 human HS256 attestation format with the actual v2 path and SHA-256 of the raw body. The enrolled subject, independent BFF bearer and matching Idempotency-Key header are required. Both endpoints return `{request}`. Duplicate identical inputs return current state. Reusing a key with a different intent fails. A queued grant only confirms durable authorization.
* The broker pushes `{"authorization":"<compact JWS>"}` once to the pinned listener with its separate bearer. Verify EdDSA, pinned key ID, type `workday-authorization+jwt`, issuer `ghufran-approval-service`, audience, subject, executor, tenant, workflow and version, policy version, integration ID, registration digest, authorization UUID, request UUID, revision, manifest digest, exact selection and signed lifetime. The executor posts `/claims/batch` with `authorization_id`, `request_id`, `manifest_sha256`, `selected_item_ids` and `completed_attempt_ids` from this invocation. The response contains `claim` with manifest and EdDSA receipt of type `workday-execution-v2+jwt` binding those grant claims plus item and attempt UUIDs. Verify the receipt and derive the write from the validated manifest.
* `POST /attempts/{id}/start` requires `{"authorization_id":"<uuid>"}`. A claim reserves one item for 90 seconds. Verify the exact start confirmation and commit the local native UUID reservation before each write. Publish `/result`, `/custody` and `/reconcile` under the original executor identity using the existing attempt formats. Return HTTP 200 and `{"authorization_id":"<uuid>","status":"completed"}` to the broker only after all results are confirmed. The broker checks its own outcomes.

### Adding another integration

Implement a reviewed Python `Workflow` parser and inspector and wrap it in an `Adapter` from `gamcp.hub.registrations`. Assign the tenant, policy version, audience and action ceiling in code. Use strict models with UUID request and item IDs, workflow/version, reason, a bounded timezone-aware expiry and all executable inputs. The inspector returns the ordered generic items and earliest deadline. Independently derive `review_values(submission)` as an item UUID to required field/value mapping. Derive both views from validated native data. The broker rejects missing, mismatched or unsupported fields. Make `check_selection(submission, items, selected)` return `None` on success and raise `ValueError` on unsupported combinations. Other return values deny execution. Implement independent signed-grant, durable journal and provider controls in the corresponding executor. Test every executable field, replay and uncertainty with a temporary provider.

An operator-managed ASGI module can install trusted adapters without changing Workday. Supply an installed, audited `document_adapter` in this illustrative entry point. Run one ASGI worker bound to loopback with lifespan enabled and access logs disabled. No registry field selects a Python import.

```python
from gamcp.hub.broker import application
from gamcp.hub.registrations import GAMCP
from gamcp.hub.security import protected_config
from organization.documents import document_adapter

app = application(
    protected_config("/etc/gamcp-broker/config.json"),
    adapters=(GAMCP, document_adapter),
)
```

See [the unrelated document integration test](../tests/test_hub_v2.py) for a synthetic implementation. Run the normal suite with Node on PATH. To include the real TypeScript BFF in the offline test, set `WORKDAY_TEST_SERVICE` to the absolute path of a trusted local Workday checkout's `lib/approval-hub/service.ts` with its dependencies installed and Node 24 available. Requests use an in-process bridge without contacting a Site.

## Recovery and rollback

The broker commits the human decision, replay and idempotency records, grant and outbox atomically. Pushes serialize per executor. On startup it checks queued work once and revalidates before dispatch. A suspended or expired registration cannot start a write. After investigation and explicit operator authorization only, an administrator may release a still-queued event with `POST /admin/dispatches/{authorization_id}/deliver` and `{}`. Dispatched or ambiguous events cannot be redelivered. A lost response, provider timeout, or interrupted dispatch requires inspection by request ID and attempt ID. An unresolved started attempt becomes uncertain after two minutes on observation. Keep the original evidence. Do not use readiness polling or a fresh execution to diagnose a timeout.

Follow [the recovery procedure](workday-operations.md#recovery). After authorization use `python -m deploy.pilot.dispatch_listener report` for recorded v2 results and custody events, or `python -m deploy.pilot.dispatch_listener reconcile ATTEMPT_UUID succeeded EVIDENCE_ID` for a verified outcome. The alternate outcome is `failed`. These commands never initiate Google writes. Keep pickup and handoff on the existing custodian-only path. No automatic continuation follows partial success. Resolve every uncertain effect before preparing fresh proposals for outstanding work.

To disable, suspend the registration, reconcile in-flight work and stop the listener. Preserve the upgraded broker and both ledgers. After draining v2, removing the `approval_hub` configuration disables its routes while retaining the v1 isolation checks. Never point an older binary at either upgraded store.
