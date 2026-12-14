# GAMCP architecture

The public MCP server authenticates a remote request through Cloudflare Access or accepts a local stdio session. It exposes inventory, reports, native proposal preparation and, when the private producer configuration is present, submission and status tools. Its Google profiles grant read access. The broker and privileged executor run as separate OS identities with separate configuration files.

```mermaid
flowchart LR
    MCP["GAMCP MCP producer"] -->|Canonical proposals| Broker["Approval broker"]
    Owner["Workday owner"] --> BFF["Workday BFF"]
    BFF -->|Bearer + signed decision or execution intent| Broker
    Broker -->|v2 signed authorization push| Worker
    Broker --- Store[("Authoritative SQLite database")]
    Worker["Privileged executor"] -->|Claim, start, result| Broker
    Operator["Legacy v1 operator MCP client"] -->|One authorized v1 selection| Worker
    Broker -->|Manifest and Ed25519 receipt| Worker
    Worker --- Journal[("Local attempt and password journal")]
    Worker -->|Directory API| Google["Google Workspace"]
    Custodian["Authorized credential custodian"] -->|One-time terminal or private browser pickup| Worker
```

## Components

| Component | Responsibility |
|---|---|
| `gamcp.changes` and `gamcp.approval` | Construct and validate native canonical JSON, enforce directory field and Google tenant policy, implement the existing interactive SSHSIG path. |
| `gamcp.hub.protocol` and `registry` | Register versioned schemas in trusted code. Recompute review fields, targets, item dependencies, native expiry and the manifest hash. The first production registration is `google-workspace.directory@1`. |
| `gamcp.hub.broker` and `store` | Authenticate each HTTP role and commit manifest, JWS replay, decision idempotency, state transitions and audit events to one store. Bind the response to the BFF's immutable content revision. |
| `gamcp.hub.security` | Check the Workday owner attestation against a pinned Sites subject and issuer. Sign a separate Ed25519 execution receipt and verify independently pinned issuer, key ID, audience, tenant, policy, subject, selected IDs, item, request, attempt and expiry. |
| `gamcp.hub.client` | Connect only to the configured HTTPS origin. MCP submits up to 30 native artifacts with explicit dependencies and retrieves the original submission by UUID. |
| `gamcp.hub.worker` | Verify the native bytes and grant, obtain one successful start, persist the unique native UUID, reserve encrypted password pickup, call Google once, and report the outcome. |

## Production onboarding

The [production deployment](docs/workday-production-status.md) uses [Approval Hub v2](docs/approval-hub-v2.md) for new onboarding requests. **Approve only** saves the decision without dispatch. **Approve & Execute** or a later **Execute** supplies explicit host authorization in Workday. The producer needs no further chat instruction. The restricted executor supports one internal root-OU creation with up to three ordinary memberships or membership-only additions for one existing internal account. Polling stays disabled.

Protected file registrations bind trusted adapters and service identities. The broker stores the human decision and optional host authorization in one transaction with a durable outbox. A single authenticated push invokes the existing restricted batch executor. All v1 routes exclude v2 requests even after v2 is disabled. Both paths retain the shared native UUID ledger.

## Legacy v1 execution

Existing v1 records stay on v1. The manually authorized `execute_directory_batch` tool cannot execute v2 requests. The [optional activation service](docs/executor-activation.md) hosts one MCP tool under the executor identity. A separate operator client invokes it over local stdio or a dedicated Cloudflare Access application. The executor calls `POST /api/approvals/v1/claims/batch` with the request ID, digest, exact approved selection and previously acknowledged attempt IDs from this invocation. The broker reserves one dependency-ready item at a time. The executor independently computes the same order and verifies every receipt against the pinned selection and immutable manifest. The default profiles restrict execution to onboarding. A separate, explicitly mounted directory write profile supports all native operations. Neither the producer nor BFF token authorizes execution. In the optional shared HTTP connector deployment, the operator tool forwards only the validated batch target and original signed Access assertion to a separate executor over a private Docker network. The executor verifies the assertion again. The connector has no executor credentials or journal mount.

The v1 implementation also includes the manual runner in [deploy/pilot](deploy/pilot/onboarding.yaml). The ChatGPT connector has the producer role. The owner decides in Workday and an authorized host operator invokes one exact item at a time. The runner uses separate provisioning and membership profiles. It verifies the approved batch, request, digest, item, address and applicable group before starting a write. The custody process has no network or Google profile. The [browser pickup gateway](docs/pickup-link.md) relays an encrypted display over a Unix socket and has no journal or custody key. A separate report command publishes recorded outcomes and custody events without claiming work. The general polling mode stays disabled.

## Storage and lifecycle

Run one broker on local persistent disk on Marcomm Station behind a dedicated HTTPS reverse proxy or Cloudflare Tunnel. The service binds loopback. SQLite `BEGIN IMMEDIATE` serializes competing state changes. All broker instances serving a queue would have to use the same transactional primary. This implementation targets one host, without independent databases at the edge. An ASGI process with multiple requests uses the same database. Queue filters/counts currently scan requests and the request view includes up to 250 recent audit events. Evaluate capacity on realistic history before broad rollout.

A submission stores exact native strings in a deterministic UTF-8 manifest, a unique request UUID and a unique index of native UUIDs. The hash covers the entire manifest, including dependencies and reason. Revision 1 is immutable. Changed intent uses fresh proposals and a fresh human review. The approval window ends at the earliest native expiry. The BFF receives a bounded projection. In a batch, select each new user with its dependent memberships. All selected prerequisites must succeed before a dependent can start.

The owner decision, its idempotency record, the JWS replay ID and its audit event share a transaction. A repeated identical decision can return advanced execution state. Different input with the same key conflicts. An execution receipt signs the SHA-256 of the canonical manifest using Ed25519. Both issuer and worker check role/tenant enrollment. The Sites subject is a stable account identifier enrolled by the administrator. The corporate SSH identity remains specific to the SSHSIG path.

A claim reserves an eligible item for 90 seconds. A start consumes that attempt atomically. After two minutes without a result, a started attempt becomes uncertain when next observed. In v1, unstarted expired claims can be reassigned while the proposal is valid. The v2 listener never retries an ambiguous dispatch. State is refreshed on reads and claims. An approved request that outlives its execution window retains the human decision and skips unused items. Failure skips dependents, and an uncertain dependency blocks them pending reconciliation. The v2 batch stops at the first interruption.

The executor uses the same `approvals.sqlite3` and primary key as the SSHSIG CLI. Its auxiliary tables track result acknowledgments and password custody. A crash between the broker start and local reservation can leave an uncertain attempt with no local entry. Once reserved locally, an ambiguous provider result still consumes the native UUID. The v2 broker checks queued events once at startup and marks interrupted dispatches uncertain. Authorized reporting sends journaled outcomes through their original route. Operators verify an uncertain effect and reconcile the original attempt. A successful item in a partial batch remains consumed.

The broker application appends audit events for submissions, decisions, execution transitions and operator reconciliation. Local filesystem permissions protect the store. Database administrators and restored backups are part of the trust boundary. Back up both stores consistently, use a single live copy of each, and reconcile with Google before resuming a restored executor.
