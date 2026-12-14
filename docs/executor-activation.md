# Execute one approved directory batch

This optional MCP service is disabled by default. The Workspace reader can submit and inspect directory requests. To use `execute_directory_batch`, enroll an operator using the shared HTTP connector or a dedicated connection. Workday approval alone leaves a request waiting.

## Authorization and use

Treat access to this service as delegated execution authority for any eligible request within the installed profile. Use a trusted client that requires explicit operator confirmation of **one exact batch** before calling the tool. Disable automatic tool approval, retries, background tasks and polling. The server authenticates the operator connection and verifies each Workday receipt. It cannot verify that the client displayed a confirmation dialog. Keep the privileged executor identity, credentials and journal separate from the producer and BFF. Never give a remote agent Docker access, credentials, pickup access or a host shell.

1. Submit one directory request containing up to 30 native proposals. For [onboarding](chatgpt-onboarding.md), keep one person per request and confirm group identities and inherited access independently. Read the original request once with `get_directory_approval`. Verify the Workday owner, digest, expiry and exact selected items including their dependencies.
2. Ask the host operator to authorize those writes as a batch, including any deletions. Call `execute_directory_batch` once. Copy the request UUID, digest and all approved proposal UUIDs. These synthetic arguments illustrate a two-item selection.

```json
{
  "target": {
    "request_id": "abec9caf-69f6-469d-ba7f-c7066c4139df",
    "manifest_sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    "selected_item_ids": [
      "c88d8ce1-709a-4118-a1ef-ceced2d7f530",
      "5f331b0c-4923-4570-a213-05b8989e2fff"
    ]
  }
}
```

3. Verify each result in Workday and Google. For new accounts check stable ID, primary address, name, OU, privileges, required password change and intended memberships. Leave [private pickup](pickup-link.md), reporting and verified handoff with the designated custodian and host operator. This MCP exposes no pickup action.

The approved selection may exclude items. The tool requires the entire selected set and derives all actions from the original manifest. It executes dependencies first, using manifest order among ready items. The broker reserves the next item only if the already successful attempts match this invocation exactly and all other selected items remain unstarted. Every step requires a verified signed receipt, confirmed start and shared local UUID reservation. For each new account the executor waits ten seconds once before claiming its first dependent membership. It checks the signed deadline before and after this pause and never polls or retries. Dependent memberships require the new user's stable ID from the creation response to match a fresh read by address. Direct or inherited membership, a changed account or propagation delay stops the batch.

## Results and recovery

The response includes the request UUID, status, stage, attempted items with proposal and attempt IDs, confirmed successful UUIDs in `completed`, and all UUIDs lacking confirmed success in `remaining`. The latter may include a write that reached Google. The batch has no rollback.

- `succeeded` indicates all selected writes were acknowledged.
- `not_claimed` indicates this call obtained no initial reservation. Verify the original selection and history.
- `stopped` indicates an unsuccessful check or interruption. Check the reported stage, such as `capability_check`, `preflight` or `verification`. An unstarted lease lasts up to 90 seconds.
- `failed` or `uncertain` stops further work. An error at `execution_or_reporting` can follow a successful Google write.

A timeout or disconnect does **not** establish that the executor stopped. Never retry automatically. Inspect the original request, journal and Google state and [reconcile by attempt ID](workday-operations.md#recovery). A fresh call cannot resume a partially executed request. Review any outstanding work separately and exclude completed or unresolved effects. The original 30-minute deadline still applies.

### Diagnostics

Read-only diagnosis and preflight with existing access require no extra permission. A stopped batch returns a fixed `reason_code` and `diagnostic_recorded`. Look for `user_not_found`, `missing_created_user_id`, `user_identity_mismatch`, `user_inactive_or_privileged`, `membership_exists`, `membership_inconclusive`, or the corresponding read failure. Treat `execution_or_reporting_unconfirmed` and `provider_unconfirmed` as ambiguous. Diagnostic failure never authorizes a repeat.

The executor appends these codes to `batch_failures` in its existing `approvals.sqlite3` journal. On the host use a read-only SQLite connection and bind the request or attempt UUID below. The table is created on the first recorded failure. Earlier attempts have no retrospective codes. An attempt ID is available only after a verified claim. If the journal is unavailable or invalid, the response flags the diagnostic as unrecorded.

```sql
SELECT at, request_id, attempt_id, proposal_id, status, stage, reason_code
FROM batch_failures
WHERE request_id = :id OR attempt_id = :id
ORDER BY rowid;
```

### Membership-only recovery

For an existing account submit a fresh request with one to three outstanding additions. Use distinct stable group IDs, the same exact internal primary address, role `MEMBER`, default delivery and no dependencies. Reconfirm the account and each group, address aliases, and direct and inherited access. Workday approval and separate host confirmation still apply. The restricted executor pins the active non-admin account’s stable Google ID before the first addition and checks it again by primary address before each write. A changed identity or existing access stops the batch. There is no account creation, propagation delay or password pickup in this path.

## Host installation

Upgrade the broker first and forward the executor-only `POST /api/approvals/v1/claims/batch` route. Older brokers cannot service this tool. There is no fallback to claiming unrelated work. Preserve the existing protected trust, journal and custody mounts from the [manual deployment](workday-production-status.md#controlled-execution-and-handoff). Keep the general poller and competing runners off.

Choose an authority level before enabling access.

- **Onboarding by default.** The split provisioning and membership profiles support a selected root-OU internal user creation with up to three dependent ordinary memberships, or the membership-only recovery described above. An unsupported selection stops before any write.
- **All directory actions by explicit enrollment.** Provision a separate protected volume containing the exact `WRITE_SCOPES` OAuth profile described in the [operator runbook](workday-operations.md#installation-and-enrollment). Set `ACTIVATION_FULL_VOLUME` to its name. Include `-f deploy/pilot/activation-full.yaml` immediately after the base Compose file in all commands. This override requires Compose support for `!override`, replaces the two restricted mounts and selects full mode. Check the rendered configuration before enabling it. This mode supports all native user, group, membership, alias, OU and domain operations, subject to tenant, protected-account and Google permission checks. It includes destructive actions. The client cannot change profile mode.

Build from the reviewed checkout on the host. This command creates a separate image and starts no services.

```sh
docker compose -f deploy/pilot/activation.yaml --profile stdio build operator
```

Record and pin the verified image ID before enabling access. The [Compose file](../deploy/pilot/activation.yaml) defaults to live external volumes. For an isolated deployment override every mounted volume name with synthetic resources and a test broker. For offline protocol tests use the image without any volumes or network. The automated suite uses temporary databases and an injected provider.

### Existing ChatGPT connector

For a single-operator HTTP connector, layer [compose.batch.yaml](../compose.batch.yaml) after `compose.yaml` and `compose.approvals.yaml`. Set `GAMCP_BATCH_OPERATOR_EMAIL` explicitly to the enrolled Access user and `GAMCP_BATCH_IMAGE` to the reviewed activation image. This option uses only the restricted onboarding profiles. Start `directory-executor` and recreate `gamcp` using the matching server image. Leave the tunnel and existing hostname in place.

The same authenticated connection now has execution authority. Review its tool permissions and require confirmation on every batch call. The connector forwards the original signed assertion to the executor on a private network. Both services check the operator identity. The executor has no published port. The connector never receives the privileged Google profiles, executor token, pickup key or journal. Local reader stdio is unchanged. To disable, first reconcile any active attempt, remove this override, recreate the connector and stop the private executor. Preserve all external volumes.

### Dedicated operator connection

As an alternative to the shared connector, choose one transport.

- **Local stdio** — In a trusted host operator account, configure a fixed MCP launch command with the absolute path to the reviewed file. The operator's OS session authorizes this connection. Keep the command and Compose configuration under administrator control.

```sh
docker compose -f /home/mdgadmin/projects/gam-mcp/deploy/pilot/activation.yaml run --rm -T --no-deps operator
```

- **Remote Streamable HTTP** — Create a dedicated Cloudflare Access application with a unique audience, separate from the producer. Restrict sign-in to the authorized operator. Route the dedicated HTTPS hostname to loopback port 8768, preserving the host and signed Access assertion. Disable caching, payload logging and HTTP retries. Set `ACTIVATION_HOST` to the exact hostname, `ACTIVATION_ISSUER` to the HTTPS Access team origin, `ACTIVATION_AUDIENCE` to the dedicated application audience and `ACTIVATION_OPERATOR_EMAIL` to the enrolled identity. Use a protected host environment. Start the listener only after deployment authorization.

```sh
docker compose -f deploy/pilot/activation.yaml --profile http up -d --no-build remote
```

Connect the operator client to `https://<activation-host>/mcp`. Verify that unsigned requests and producer identities fail, and that the operator sees only `execute_directory_batch` via `tools/list`. Never invoke a write as a health check. Close the stdio connection or stop the remote service to disable access after checking for active attempts. Keep the journal and external volumes intact.
