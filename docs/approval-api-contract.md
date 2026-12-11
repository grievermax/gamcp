# Approval Hub contract

## Status and scope

This checkout contains a generic review contract, an isolated in-memory preview client, and a dormant server bridge for a future external approval service. It does not contain or deploy that external service, issue executor approval receipts, connect GAMCP, create Google users, or send messages from preview controls.

The shared TypeScript contract is `lib/approval-hub/types.ts`. Strict service-response and decision validation is in `lib/approval-hub/validation.ts`. The same generic renderer can consume the mock or browser service client. Workflow IDs identify registered integrations; they must not select bespoke UI approval logic.

## Two different boundaries

1. **Browser to Workday BFF:** authenticated owner session, same-origin browser checks and owner-bound CSRF. Only this boundary accepts the human review decision.
2. **Workday BFF to external service:** a narrowly scoped service credential and a short-lived signed attestation of the verified human decision. The service maintains the authoritative proposal, decision and execution state.

Producers and executors require their own separately scoped identities at the external service. They never receive Workday's BFF credential, human-attestation key or a Site-wide bypass token. The BFF attestation is not a GAMCP SSH signature and is not an executor grant.

## Browser interface

```ts
interface ApprovalHubClient {
  readonly kind: 'preview' | 'service';
  list(query?: ApprovalHubListQuery): Promise<ApprovalHubListResult>;
  get(id: string): Promise<{ request: ApprovalHubRequest }>;
  decide(input: ApprovalHubDecisionInput): Promise<{ request: ApprovalHubRequest }>;
}
```

`createApprovalHubClient()` in `lib/approval-hub/client.ts` talks only to the relative, same-origin `/api/approval-hub` route. It carries no upstream secrets. A fresh read obtains `csrf_token`. A decision reuses the caller-supplied idempotency key and does not automatically retry a failed or ambiguous POST.

| Browser request | Response |
|---|---|
| `GET /api/approval-hub?operation=status` | `ApprovalHubStatus`, plus CSRF when available |
| `GET /api/approval-hub?operation=list&view=review` | Requests, workflow definitions, tab counts, next cursor, CSRF |
| `GET /api/approval-hub?operation=detail&id=...` | Exact request and CSRF |
| `POST /api/approval-hub` with `operation: "decision"` | Confirmed saved request |

POST requires JSON and `X-Workday-CSRF`. Its body combines `operation: "decision"` with the following decision input. Rejection applies to the whole request and uses an empty item selection.

Connection status distinguishes `connected` from `ready`. A readable broker can return `connected: true`, `ready: false`, with `approval_identity_unconfigured` when owner/CSRF decision protection is unavailable. Readability and local prerequisites do not prove that the broker will accept a signed decision, that a workflow's executor is deployed, or that it has provider write permissions; those require separate validation.

```json
{
  "operation": "decision",
  "id": "example-request",
  "expected_revision": 1,
  "manifest_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "decision": "approved",
  "selected_item_ids": ["publish-update"],
  "idempotency_key": "6576bf2e-2c30-46ca-b076-df21db704f21"
}
```

All example IDs, hashes, domains and dates in this document are illustrative. They are not executable requests or valid grants.

## Read model

The request returned for review is a safe projection of the service's authoritative immutable manifest. The service must retain the full executable payload/native artifacts and derive the displayed fields from them. It must not trust a producer's prose summary as the execution specification.

```json
{
  "request": {
    "id": "example-request",
    "workflow": {
      "id": "community.content",
      "version": "1",
      "label": "Website publishing",
      "description": "Content updates rendered through the generic review contract.",
      "icon": "document"
    },
    "title": "Publish the briefing details",
    "reason": "The reviewed time and location are ready to publish.",
    "scope": "work",
    "requested_by": { "id": "example-producer", "label": "Publishing assistant" },
    "revision": 1,
    "manifest_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "created_at": "2030-01-01T02:00:00.000Z",
    "expires_at": "2030-01-01T02:30:00.000Z",
    "decision": { "status": "pending", "selected_item_ids": [] },
    "execution_status": "not_started",
    "items": [{
      "id": "publish-update",
      "action": "content.publish",
      "title": "Publish the updated heading",
      "target": "Volunteer briefing page",
      "depends_on": [],
      "fields": [{
        "id": "heading",
        "label": "Heading",
        "kind": "change",
        "before": "Details coming soon",
        "value": "Saturday at 10 am"
      }],
      "warnings": ["The updated heading will be visible on the example website."],
      "execution": { "status": "not_started" }
    }],
    "events": [{
      "id": "example-event",
      "type": "submitted",
      "at": "2030-01-01T02:00:00.000Z",
      "actor": "Publishing assistant",
      "label": "Request prepared"
    }]
  }
}
```

Supported field kinds are `text`, `email`, `code`, `multiline`, `boolean`, `change` and `link`. Links are HTTP/HTTPS without embedded credentials. Only `change` accepts `before`. Unknown field kinds and extra unrecognized response fields fail validation. A new registered workflow using these field kinds does not require a new renderer or action-type switch.

This generic validation does **not** prove that a review is complete. The BFF permits an empty `fields` array and does not possess the native executable payload. The broker's workflow registry must validate all required execution-relevant fields and derive the review projection from the immutable manifest. It must reject an incomplete or misleading projection before presenting it for approval. The BFF can check the returned structure and preserve the reviewed hash; it cannot independently establish that the hash represents every intended provider operation.

Service responses are limited to 512 KiB. Lists contain at most 50 requests and 100 workflow versions; one request contains at most 100 items, 40 fields per item and 250 audit events. Dependencies must refer to existing items, have no duplicates and form an acyclic graph. Limits are enforced by the BFF; the service should reject oversized submissions earlier.

## Revision, selection and idempotency

`revision` is the immutable **content revision**. A content edit creates a new revision and manifest hash. A decision or execution update does not change either. The human decision must bind the exact revision and hash they reviewed. Approved content cannot be edited in place.

Approval selects a nonempty, duplicate-free, dependency-closed subset of known item IDs. If a group addition depends on account creation, both must be selected. Rejection uses `selected_item_ids: []`. Unselected items are never executed.

The external service owns an idempotency ledger scoped to the authenticated caller and decision route. An identical retry returns the same recorded decision without saving another decision; changed input under the same key returns `409 idempotency_conflict`. The returned request may include execution state that has advanced since the original decision, while its approved content, revision, hash, approver and selected items remain unchanged. A stale revision requires a refreshed review and a new decision key. A lost response requires reading the original request first, not submitting a replacement request or silently changing the key.

Decision states are `pending`, `approved`, `rejected`, `cancelled` and `expired`. Item execution states are `not_started`, `claimed`, `started`, `succeeded`, `failed`, `uncertain` and `skipped`. Aggregate execution additionally uses `waiting`, `running` and `partially_succeeded`.

The read model must be internally consistent:

- Pending requests have aggregate `not_started` and every item `not_started`.
- Unselected items in an approved request can only be `not_started` or `skipped`; they cannot have an execution outcome.
- A `started`, `succeeded`, `failed` or `uncertain` item requires all of its dependencies to have succeeded.
- Aggregate status reflects selected item outcomes. An uncertain item cannot be hidden behind an aggregate success. Partial success includes at least one succeeded item and at least one failed or skipped item; success requires every selected item to succeed.
- Rejected, cancelled and expired decisions have no execution: aggregate and item states remain `not_started` or `skipped`.
- If an approved request's execution window expires before work starts, retain the historical approved decision and mark its selected items skipped. Do not rewrite that prior approval as a never-approved expired decision.

These lifecycle checks reject inconsistent service responses. They do not establish that a provider write happened; execution evidence must come from the registered executor and any subsequent verification.

The initial approval normally records `approved` plus `waiting`; approval alone does not execute a Google change or send a message. A response or idempotent replay may legitimately show `running`, a terminal outcome or `uncertain` if the registered executor has already progressed. The client must show that returned state rather than forcing it back to waiting. An uncertain result remains blocked until the original attempt is reconciled. Neither a timer nor a new claim permits automatically repeating a possibly completed operation.

## Upstream contract implemented by the BFF

The configured origin is HTTPS without path, query, fragment or embedded credentials. The BFF calls these paths:

- `GET /api/approvals/v1/requests?view=review|in_progress|history&workflow=...&query=...&cursor=...`
- `GET /api/approvals/v1/requests/{id}`
- `POST /api/approvals/v1/human-decisions`

List responses use `ApprovalHubListResult`; details and decisions use `{ "request": ApprovalHubRequest }`. `list()` defaults to the review view. The BFF uses `Authorization: Bearer ...` and rejects redirects. Before forwarding a decision it reads and validates the current request. It validates that the response preserves the reviewed content/hash/revision and records the exact selected items and authenticated human principal.

The decision POST body is exactly `ApprovalHubDecisionInput`, with no `operation` field. `Idempotency-Key` repeats the body's `idempotency_key`. `X-Workday-Human-Attestation` carries a compact HS256 JWS with this fixed type and claim contract:

| Field | Required value/meaning |
|---|---|
| Protected `alg` | `HS256`, fixed by this BFF contract |
| Protected `typ` | `workday-human-decision+jwt` |
| `iss` | `san-workday:appgprj_6b179211c9988191bedc476234d95af8` |
| `aud` | `workday-approval-service` |
| `sub` | Verified stable Sites owner user ID |
| `iat`, `exp` | Issued now; expires after 60 seconds |
| `jti` | Fresh UUID for the attestation |
| `body_sha256` | SHA-256 of the exact outbound UTF-8 JSON bytes |
| `method` | `POST` |
| `path` | `/api/approvals/v1/human-decisions` |

The upstream service must verify the service credential's scope, fixed signature algorithm, exact issuer/audience, permitted subject mapping, validity window, body/path/method and replay state before saving a decision. Attestation replay handling and decision idempotency must not produce a duplicate decision. This is a trusted BFF attestation, not San's personal SSHSIG signature and not the eventual asymmetric execution receipt.

## Errors and ambiguity

The BFF returns `{ "error": { "code": "...", "message": "..." } }`. It sanitizes upstream errors and never forwards private upstream diagnostics. The browser maps upstream aliases to stable UI codes such as `revision_conflict`, `expired`, `invalid_selection`, `invalid_state`, `upstream_unavailable` and `unconfirmed`.

A POST timeout, redirect, malformed response, wrong request, wrong hash/revision, wrong approver or mismatched selection is **unconfirmed**. Do not infer failure or success. Read the saved request and reconcile the original decision key. There are no automatic POST retries.

## Isolated preview

`createMockApprovalHubClient()` uses memory only. It does not fetch, persist, publish, sign, call provider APIs or load production approval records. Its timestamps reset relative to the current preview time. The directory fixture demonstrates a 30-minute proposal window.

Scenarios: `normal`, `empty`, `disconnected`, `expired`, `stale_revision`, `partial_outcomes`, `unsupported_schema`. The normal scenario includes three different pending workflows, an approved request waiting for an executor, an uncertain send, and completed/partial/expired/rejected history. All people and provider identifiers are fictional; email and website examples use reserved domains.

`reset`, `setScenario` and `simulateCompletion` are preview controls only. The core client interface exposes no execution method. Simulated uncertain or completed work cannot restart. The fixture SHA-256 covers its immutable review projection; it is not a production cryptographic approval proof.

Run the meaningful mock/browser invariants with:

```sh
node --test tests/approval-hub-mock.test.mjs
```

They cover network isolation, immutable copies, stale hash/revision rejection, dependency selection, idempotency/concurrency, expiry, no uncertain retries, partial outcomes, same-origin CSRF transport, redirects, and mismatched mutation receipts.
