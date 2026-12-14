# Operating the Workday GAMCP integration

## Permission boundary

Perform scoped read-only diagnostics and preflight checks with existing access without asking for separate permission. This includes Google Directory and audit GETs, broker status, non-secret journal lookups, service health, executor `inspect` and `preflight`. Never poll for readiness. Never use a claim, executor activation, reporting, reconciliation, pickup or a live provider write as a diagnostic.

Keep explicit authorization for writes, including submissions, configuration, deployment, credentials and reconciliation. Each directory write through this integration requires Workday approval and separate host execution authorization for the exact item or selected batch. Custodian-only access still applies to password pickup.

## Current production path

The [14 December 2026 SGT deployment](workday-production-status.md) enabled Approval Hub v2 for new GAMCP submissions. Follow [ChatGPT onboarding](chatgpt-onboarding.md) for one person at a time. The enrolled operator opens the [registered workflows queue](https://ihsan-dash.buildsyour.app/#approvals/workflows/v2/) or the private link `https://ihsan-dash.buildsyour.app/#approvals/workflows/v2/<request UUID>`.

**Approve only** records the decision without dispatch. **Approve & Execute** explicitly grants host execution for the exact eligible selection as a separate authorization alongside approval. **Execute** supplies that authorization later for a previously approved selection within the original validity window. These Workday controls require no additional chat instruction. The authenticated push listener uses two restricted profiles. Keep polling, timers and automatic retries off.

Execution covers one internal root-OU account with zero to three ordinary `MEMBER` additions, or one to three such additions for a single existing internal account. Keep pickup with the authorized custodian. See [private pickup](pickup-link.md), the [operator and integration guide](approval-hub-v2.md) and the [Workday registration guide](https://ihsan-dash.buildsyour.app/approval-integrations).

Keep existing v1 records on v1. The separately authorized [legacy batch tool](executor-activation.md) and manual runner cannot execute v2 requests. Never resubmit a request on a different route.

## Installation and enrollment

The following configuration describes the base broker and legacy v1 clients. Use the [v2 configuration and host enrollment](approval-hub-v2.md#authority-and-rollout) for the current production path. A new installation defaults to v1 until explicitly configured.

Install this revision into dedicated, administrator-managed environments on the broker and executor hosts. The examples use `/opt/ghufran-gamcp/bin` for installed console scripts. Give each service its own non-login OS account and local state directory. Keep code and configuration protected from the MCP producer. The executor's existing fixed state directory is `/var/lib/gamcp-admin`. Both executor modes must point at this same directory and the same native approval database.

Use your secret manager to provision the following JSON configurations. Fields are literal JSON keys. Each token or HMAC secret must be independently generated with at least 32 random bytes, encoded for transport. PEM strings carry their embedded newlines. The broker supports Ed25519 PKCS#8 PEM private keys and the executor pins Ed25519 SubjectPublicKeyInfo PEM public keys.

| Configuration | Required keys |
|---|---|
| Broker, e.g. `/etc/gamcp-broker/config.json` | `database` (absolute local SQLite file, e.g. `/var/lib/gamcp-broker/hub.sqlite3`), `producer_token`, `bff_token`, `executor_token`, `bff_signing_key`, `owner_subject`, `kid`, `receipt_private_key` |
| MCP, e.g. `/etc/gamcp-producer/config.json` | `origin` (final HTTPS origin with no path or trailing slash), `producer_token` |
| Executor, fixed `/etc/gamcp-admin/workday.json` | `origin`, `executor_token`, `owner_subject`, `trusted_keys` (JSON object mapping key ID to PEM public key), `pickup_key` (Fernet URL-safe base64 encoding of 32 random bytes) |

Use root-owned configuration directories without group or world write permission. Use mode 0640 for a root-owned file whose dedicated service group needs read access, or 0600 for an owner-only broker/producer file. The executor requires root ownership for its configuration and directory. Keep executor journal and profile under its dedicated account with directory mode 0700. Use an unrecorded private TTY for password custody and explicitly enroll the human credential custodian through the host's OS access policy. Password pickup is delegated to that operator, who must verify the user's identity and hand off through the organization's authorized channel. This release supplies one-time custodian pickup, with downstream recipient handoff performed by that custodian.

Separately validate the executor's Google OAuth profile at `/var/lib/gamcp-admin/gam/oauth2.txt`, its Directory user/group/organizational-unit/domain write scopes and customer read scope, and the delegated administrator's privileges for the intended OUs and group types. The executor checks the profile, tenant and protected-admin rules locally. Use an isolated tenant/profile for integration validation with matching test tenant policy in an isolated build. The production policy is fixed to `darulghufran.org`.

Start the broker under its service account:

```sh
/opt/ghufran-gamcp/bin/gamcp-approval-broker --config /etc/gamcp-broker/config.json --port 8766
```

Configure a dedicated final HTTPS origin to forward to loopback port 8766 with the original path, request body, Authorization, Idempotency-Key and X-Workday-Human-Attestation headers. Disable response caching and body/header logging for these routes. The BFF rejects redirects. Keep Google credentials and password custody keys off the broker. For signing key rotation, distribute the next public key to executors first, change the broker's active `kid` and private key, then retire the old pin after outstanding grants expire. Revoke a compromised key by removing its worker pin immediately, stopping polling and examining outstanding attempts. Stop both executor modes before restoring or moving the shared journal. Retain the pickup key securely until pending encrypted pickups expire.

Enable the opt-in MCP producer in its service environment with `GAMCP_APPROVAL_PRODUCER_CONFIG`. The project includes a Compose override that mounts only its credential file. On an authorized rollout:

```sh
export GAMCP_APPROVAL_PRODUCER_FILE=/etc/gamcp-producer/config.json
docker compose --env-file /home/mdgadmin/.config/gamcp/deployment.env \
  -f compose.yaml -f compose.approvals.yaml up -d --build gamcp
```

## Submitting and executing

1. Call `prepare_directory_change` once per operation. To create a user, use `resource=user`, `operation=create` and the required `primaryEmail`, `givenName`, `familyName`, and `orgUnitPath` set to `/`. For group membership use `resource=member`, `operation=create`, the stable group ID in `parent` and the member's primary `email` and `role` set to `MEMBER` in `values`. Keep default delivery.
2. Call `submit_directory_approval` with a freshly allocated request UUID, a reason, and `items`. Each item contains the original `approval_json` string including its final newline and `depends_on`, an array of native proposal UUIDs. For a new user and membership, use `[]` on creation and `[userProposalId]` on each dependent membership. For membership-only requests use `[]` on each item. Never put credentials in a proposal or reason. Retain the submission UUID. After a timeout call `get_directory_approval(request_id)` before considering a retry with the same ID and unchanged inputs.
3. Review the derived fields and dependency-closed selection in Workday. Only an explicit execution choice on an eligible v2 request queues a host dispatch. Inspect the saved outcome by request ID after a reported result. Do not poll or use a claim as a readiness check.
4. Verify user creation with `get_directory_record(resource="user",identifier=primaryEmail)`. Verify a member and role with `list_directory_relationships(relationship="group_members",identifier=groupId)`, following all pages. For successful creation, use [private custodian pickup](pickup-link.md) or an authorized unrecorded terminal. In a legacy v1 installation, supply the **native user proposal UUID** to the pickup command under the approved custodian's restricted OS authorization.

```sh
/opt/ghufran-gamcp/bin/gamcp-workday-executor pickup USER_PROPOSAL_UUID
```

The executor generates 24 random bytes, encrypts the temporary password and reserves its pickup record before the Google create call. Confirmed creation releases the record, and Google receives `changePasswordAtNextLogin=true`. Pickup expires 24 hours after reservation. A successful pickup commits consumption before displaying once on the controlling terminal. Lost display or expiry requires the normal password reset process. Ambiguous creation holds the credential pending operator verification. Safe custody states in `password_pickup.status` are `reserved`, `ready`, `retrieved`, `expired` and `failed`.

## Recovery

Inspect `get_directory_approval` with the original request UUID, the item's `execution.reference` and the broker's audit history. Check local `workday_attempts` and `approvals` by attempt and native UUID. Retrieve only IDs, outcomes, timestamps and custody status for diagnosis. Never redispatch an ambiguous v2 event. A started or uncertain attempt stays consumed. For an ambiguous start, lost provider response, worker crash or restored database, establish whether Google applied the exact operation. Compare user ID, primary email, OU, group, role and operation timestamps as applicable. Use the Workspace admin audit events and directory readback. An empty read or a timeout alone is insufficient evidence for a failed write.

Once the original attempt is uncertain and the authorized operator has verified its outcome, obtain explicit reconciliation authorization and record the relevant non-secret audit/reference ID. For **v2**, use the [v2 reporting and reconciliation commands](approval-hub-v2.md#recovery-and-rollback). For **legacy v1 only**, use the actual outcome with the original v1 executor.

```sh
/opt/ghufran-gamcp/bin/gamcp-workday-executor reconcile ATTEMPT_UUID succeeded EVIDENCE_ID
```

The other accepted outcome is `failed`. Reconciliation records evidence on the broker, updates an existing local journal entry and releases an unexpired reserved password only on verified success. It makes no Google write. After a lost acknowledgment, inspect the original attempt before considering an authorized retry of the same reconciliation. If the record lacks a local password reservation, or if the retrieval period has elapsed, use the organization's normal account recovery procedure. When provider evidence remains ambiguous, leave the attempt uncertain. A new approval requires fresh intent and fresh native bytes. Automatic rollback is outside this workflow.

## Workday handoff and validation

The [v2 guide](approval-hub-v2.md#authority-and-rollout) covers the dedicated v2 settings. For legacy v1, after isolated validation, give the Workday owner the final origin and references to two independently transferred secrets for `WORKDAY_APPROVAL_API_URL`, `WORKDAY_APPROVAL_API_TOKEN` (broker `bff_token`) and `WORKDAY_APPROVAL_BFF_SIGNING_KEY` (broker `bff_signing_key`). Confirm the stable Sites user ID used for `owner_subject` through the owner identity path. The Workday side supplies its existing owner/CSRF controls. The owner initiates changes to the preview and production Sites. Coordinate the WhatsApp cutover separately so existing requests continue to have exactly one authoritative execution route.

In isolation, run the Python suite with Node on PATH. Test real BFF list/detail/decision/CSRF, scoped service identities, stale revisions, replay, partial selection, claims, crash recovery, key revocation, expiry and secret-free responses. Validate delegated Google permissions, one-time pickup custody, backups and evidence-based reconciliation before a production pilot. The checked-in commands and examples provision no live accounts or credentials by themselves.

See [the isolated connection-test handoff](isolated-workday-handoff.md) for the test origin and owner enrollment. In executor-enabled deployments, record a completed, verified recipient handoff with `gamcp-workday-executor confirm-handoff USER_PROPOSAL_UUID`. Use the authorized reporting path for the original request version to publish custody changes as audit events. Pickup alone leaves handoff pending.
