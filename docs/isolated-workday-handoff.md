# Workday isolated connection test

Use `https://gamcp-approvals-test.darulghufran.org` as the origin. The dedicated Cloudflare Tunnel forwards to the isolated Compose project's broker on an internal Docker network. The broker has no host port, outbound network route, Google credentials, executor identity or receipt-signing key. The isolated application registers the three Workday BFF routes only. An approval can record a selected set of synthetic items. There is no executor service or route that can issue a Google write grant.

SQLite lives on a disposable tmpfs under `/state`. Restarting the broker clears this queue and seeds a fresh synthetic 30-minute proposal. The test config and tunnel credentials are stored separately from the queue. The existing Google MCP, Workday Sites and production executor are outside this deployment.

## Operator handoff

The two owner-readable secret files on Marcomm Station map to Workday server-side configuration as follows. Each contains one raw value with no trailing newline. Transfer through the owner's approved secret channel. Keep these files off shared drives, Git and chat.

| Owner-side reference under `~/.config/gamcp-isolated/workday/` | Workday destination |
|---|---|
| `bff_token` | `WORKDAY_APPROVAL_API_TOKEN` |
| `bff_signing_key` | `WORKDAY_APPROVAL_BFF_SIGNING_KEY` |

The Workday owner initiates Site-side configuration. A remote Site cannot dereference a Marcomm filesystem path.

1. Workday supplies the stable owner subject from its verified owner session through the agreed operator channel. The issuer is exactly `san-workday:appgprj_6b179211c9988191bedc476234d95af8` and the audience is `workday-approval-service`. The broker matches `sub` exactly. Neither an email address nor an unverified token is enrollment evidence.
2. While enrollment is pending, authenticated list/detail reads work and decisions return HTTP 403. On Marcomm Station, run the following as the operator who owns the isolated configuration. The prompt accepts the verified subject. Restarting only the isolated broker discards its previous test state and creates a new pending request.

   ```sh
   uv run --locked python scripts/enroll-isolated-owner.py
   export GAMCP_ISOLATED_DIR="$HOME/.config/gamcp-isolated"
   docker compose -f compose.isolated.yaml restart broker
   ```

3. Read the queue in Workday and review the synthetic user. Approve or reject in the authenticated owner session. Check that detail readback preserves the UUID, manifest hash and selected items. An approval stays waiting for execution in this test. A new synthetic request can be added after expiry with `docker compose -f compose.isolated.yaml exec broker /app/.venv/bin/python -m gamcp.hub.isolated --seed` using the same exported directory.
4. The decision requires the BFF bearer and a fresh HS256 JWS of type `workday-human-decision+jwt` in `X-Workday-Human-Attestation`. The broker validates `iat`, `exp` (maximum 60 seconds), `jti`, the SHA-256 of the exact body, method `POST` and path `/api/approvals/v1/human-decisions`. An idempotent retry uses the original decision key.
5. Once testing is complete, the isolated project can be stopped with `docker compose -f compose.isolated.yaml down`. Retire its dedicated DNS record, tunnel and secrets when the origin is decommissioned. Production enrollment and deployment require their own credentials and state.

## Custody in the review

The immutable user-create review describes one-time administrator pickup followed by verified recipient handoff. In executor-enabled environments, subsequent pickup and handoff are distinct custody audit events. After delivering through the approved channel and verifying the recipient, the administrator records completion using `gamcp-workday-executor confirm-handoff USER_PROPOSAL_UUID`. The poller forwards committed custody events in order. They carry a proposal ID and status label only. The isolated test stops at the decision, so it produces no passwords or custody outcomes.
