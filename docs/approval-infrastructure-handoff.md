# Approval service infrastructure handoff

## What this checkout provides

The preview uses a generic review model and memory-only mock client. Workday also has a dormant BFF that can read an external approval service and attest an authenticated human decision. This handoff describes infrastructure still needed to activate that path. It is not evidence of a deployed broker, provisioned credentials or a working GAMCP executor.

The existing WhatsApp path remains available when the new API origin is not configured. Do not enable the new path merely to hide connection errors, and do not point it at an unverified service.

A successful read connection is distinct from decision readiness. The BFF can report a readable service while owner/CSRF decision prerequisites are unavailable. Even a ready local connection does not prove the upstream human-attestation verification path, executor availability or Google write authorization. Validate each boundary before activation.

## Site configuration names

No values are provided or provisioned here.

| Environment name | Purpose |
|---|---|
| `WORKDAY_OWNER_EMAIL` | Existing owner authorization input for the Workday browser boundary |
| `WORKDAY_APPROVALS_KEY` | Existing owner-bound CSRF signing secret |
| `WORKDAY_APPROVAL_API_URL` | Future external service's final HTTPS origin only |
| `WORKDAY_APPROVAL_API_TOKEN` | Dedicated BFF service credential; read and human-decision scope only |
| `WORKDAY_APPROVAL_BFF_SIGNING_KEY` | Separate BFF-to-service human-attestation secret |

The new token and signing key must be independently generated secrets. The signing key cannot equal the API token or CSRF secret. The implementation requires at least 32 characters and rejects incomplete configuration. Do not expose them to the browser, ordinary producer/executor clients, logs, exported review JSON or URLs. This path does not require distributing a Site-wide bypass credential.

## Build the external approval service

Deploy a dedicated API under a stable HTTPS origin. Use one authoritative transactional store for immutable manifests/revisions, decisions, item execution claims, consumed attempts, idempotency records, attestation replay records and append-only audit events. Select and validate the Cloudflare storage/transaction strategy before implementation; do not introduce a second independently writable Workday approval ledger.

The first integration must implement the three upstream routes in `approval-api-contract.md` and return its strict read model. Add separately authenticated producer registration/submission routes and executor polling/claim/start/result routes. These routes are not implemented by the Site BFF.

Register principals with explicit scopes and tenant/workflow bindings. The BFF principal can read the permitted review queue and attest decisions. Producers can submit/read permitted proposals but cannot approve. Executors can claim/start/report only their assigned integration's items. Neither gets the human-decision capability. Do not assume a specific identity provider or WorkOS product feature without validating support in the deployment environment.

Verify `X-Workday-Human-Attestation` exactly as documented: fixed HS256/type, known issuer/audience, approved stable human subject mapping, 60-second window, unique attestation ID and SHA-256 of the actual received body plus fixed method/path. Require the BFF service credential independently. A producer-supplied `approved_by`, email, role or copied header is not authority.

Saving a decision, its idempotency result and replay event must have a defined transactional boundary. An identical retry returns the original receipt; different content under the same decision key conflicts. The service must not interpret an expired browser session or a repeated attestation as permission for a new approval.

## Registry and review integrity

Add an administrative registry for versioned workflow schemas, labels, field mappings, allowed producers/executors, tenant/approver policy, expiry limits and execution constraints. This is controlled registration, not an agent writable list of arbitrary URLs.

Store exact bounded native artifact bytes, or immutable service-owned artifact handles, with recomputed SHA-256 digests. Derive review fields from the validated manifest/artifacts. Reject any mismatch between a supplied display projection and executable content. Do not fetch producer-provided artifact URLs, callback URLs, scripts or HTML. Do not put passwords in review fields.

An unknown workflow is acceptable only after legitimate registration and only if its declared fields are supported by the generic renderer. Unknown field formats must block approval. The broker's registry must separately require every execution-relevant field and derive its projection from the immutable executable manifest. The BFF's generic shape validation permits an empty field list and cannot prove that a native action has been fully disclosed. Test incomplete and misleading projections at the broker boundary. Prove renderer extensibility by registering an unrelated mock workflow without modifying Workday application source.

## Executor protocol and signed receipts

Issue an asymmetric, independently verifiable approval receipt bound to the immutable manifest hash, content revision, tenant, integration, intended executor audience, verified human subject, exact selected items, policy version and expiry. Its key is separate from the BFF HS256 attestation secret. Pin algorithms and trusted issuer keys; document rotation and revocation. The cryptographic implementation requires cross-language vectors before activation.

Executor polling is the first transport. Use separate `claim` and `start` operations:

1. `claim` reserves a permitted approved item for one executor and a bounded lease. It does not permit an external write.
2. `start` verifies the exact claimant, approval, expiry and dependency results, then atomically consumes execution permission.
3. The executor durably records its attempt before calling the provider and submits an idempotent result.

An expired claim is eligible again only if the authoritative record proves `start` never succeeded. Once execution may have begun, a lost response or process crash produces an uncertain state requiring reconciliation. A new lease, webhook or manual refresh cannot automatically repeat the write. Maintain the executor's durable attempt journal; do not promise exactly-once external effects across databases that have no shared transaction.

Batch selection must be dependency-closed. Track each item's outcome and derive aggregate status. A successful user creation followed by a failed membership addition is partial success, not a reason to create the user again. Automatic rollback requires its own explicit policy and approval.

Return lifecycle-consistent review records: pending or rejected/cancelled/expired decisions cannot contain executed items; unselected items cannot execute; an executed dependent item requires successful predecessors; and aggregate success cannot conceal a failed or uncertain selected item. Preserve an approved decision if its unused execution permission later expires, with the affected items marked skipped. Cancellation in this v1 read model is permitted before execution; a cancellation request after `start` must not rewrite an in-flight action into a terminal no-execution state.

## GAMCP integration work still required

The audited source at `grievermax/gamcp`, commit `5abebb97284cde6a5fbdd81f588db5b7d03396ed`, verifies SSHSIG over exact sorted compact Python JSON plus a final newline. It has a local CLI executor and one change per proposal. A Workday receipt is not accepted by that executor today.

Implement a deliberate receipt-verification adapter/path in the privileged executor. Keep Google authorization and local policy there. Preserve the original canonical bytes and per-proposal UUID; preserve the 30-minute maximum validity window. An expired native proposal requires a fresh proposal and human review. No adapter may silently extend it or regenerate a different proposal under existing consent.

The configured Sites owner identity and GAMCP's corporate SSH signer are different identities. Explicitly enroll the stable Sites user ID to the permitted tenant approval role. Treat the new service attestation as a distinct assurance path. Never upload San's personal SSH private key or label the service receipt as his personal SSH signature.

The existing create-user executor prompts interactively for a password; it does not generate or distribute one. Add a reviewed executor-side flow that generates the password, reserves an authorized one-time retrieval/delivery path before account creation, and records safe delivery status separately. Keep plaintext out of Workday, agents, proposals, callbacks and logs. Do not fake a terminal to bypass the existing boundary.

Deployment availability, installed executor version, root-owned trust configuration, tenant binding, effective Google write scopes and delegated administrator privileges remain independent validation gates. An approved Workday record cannot supply missing Google permissions.

## Migration and rollout gates

Preserve existing WhatsApp approvals until the new service is verified. A compatibility facade may migrate their intake/read/decision behavior, but each approval must have one authoritative execution route. Drain or explicitly map in-flight and uncertain requests before cutover. Preserve historical identifiers and evidence; never let an old sender and a new executor consume the same approval.

Before changing production configuration, prove:

- The read model, immutable content revision, expiry and decision-selection contract agree with the Site BFF.
- Only the verified owner through the BFF can decide; forged identity headers, CSRF attempts, producer tokens and executor tokens fail.
- Attestation replay, decision replay, concurrent claims and lost responses cannot duplicate a decision or write.
- A crash after `start` and a provider timeout remain uncertain and are never automatically requeued.
- Unsupported fields, hash mismatches, wrong tenant/audience/key and stale revisions fail closed.
- Partial batches preserve successful items and block dependent actions appropriately.
- Secrets stay out of browser responses, logs, caches and preview data; approval routes are not cached by the PWA.
- The unrelated adapter registration test works without Workday source edits.
- GAMCP is validated in an isolated environment before any narrowly scoped production pilot.

Provision infrastructure and credentials separately, run these gates, then configure the Site's final API origin and dedicated credentials. Enabling the new path and any production deployment are separate actions; no part of the preview claims those steps are complete.

## Source references

- Shared contract: `lib/approval-hub/types.ts`; strict validation: `lib/approval-hub/validation.ts`.
- Browser client: `lib/approval-hub/client.ts`; BFF: `lib/approval-hub/service.ts`.
- Mock/fixtures: `lib/approval-hub/mock-client.ts`, `lib/approval-hub/fixtures.ts`.
- [GAMCP proposal source](https://github.com/grievermax/gamcp/blob/5abebb97284cde6a5fbdd81f588db5b7d03396ed/src/gamcp/changes.py).
- [GAMCP executor source](https://github.com/grievermax/gamcp/blob/5abebb97284cde6a5fbdd81f588db5b7d03396ed/src/gamcp/approval.py).
- [RFC 7515: JWS](https://www.rfc-editor.org/rfc/rfc7515.html), [RFC 8725: JWT verification](https://www.rfc-editor.org/rfc/rfc8725.html), [RFC 8785: JSON canonicalization](https://www.rfc-editor.org/rfc/rfc8785.html).
