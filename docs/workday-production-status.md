# GAMCP and Workday production readiness

Updated 12 December 2026 UTC. The first Google write is on hold. San confirmed the exact membership draft for later Workday approval and chose an existing administrator with a dedicated OAuth client. Google consent, approval of a live proposal and execution each remain separate decisions. This repository is public. Keep personal identifiers, live request links, OAuth files, tokens, private keys and private group membership details in the operator environment.

## Evidence

- Workday reported production v23, environment revision 7, source `80fa4a9e355a5cfaa20d4a05337921090b9791f7`, with authenticated list reads working. Production uses `https://gamcp-approvals.darulghufran.org`. The running production broker's enrolled owner matched Workday's verified production subject. The preview uses its own subject and separate state.
- On Marcomm Station, the broker and producer are running image `gamcp-production:fcb07a54b136` (image ID `sha256:3cb4304c09682642e642bac18ad3779b6385ded187cfad46d2e99466c510e63d`) from commit `fcb07a54b1362340e4a4ef17d0c3cd6469895592`. These deployments predate this readiness update.
- Before staging, the checked deployment inventory, service units, timers, local executor paths, containers, volumes and operator handoff identified no existing privileged executor or shared journal. The production broker had zero attempts. No executor system or user unit, timer, matching cron job or executor container was found on `mdg-marcomm`. No other authorized executor host was identified. This finding covers available records and Marcomm Station. If a legacy installation surfaces, freeze both paths and reconcile its original journal before using this one.
- **Production signed rejection passed.** The synthetic membership test was submitted at 01:38:21 UTC, revision 1, with expiry at 02:08:16 UTC. The broker accepted the owner's rejection at 02:01:16.434696 UTC on 12 December 2026. Producer API readback and a separate read-only SQLite query matched the enrolled owner and original SHA-256 manifest digest. One decision was linked to one attestation by principal and idempotency key. The audit sequence was `submitted` then one `rejected` event at 02:01:16.434780 UTC by that owner. Selection was empty, request and item were `not_started` and there were zero attempts. The deployed broker verifies the Workday HS256 attestation including the owner, issuer, audience, time window, method, path and request body before recording a decision. This evidence establishes broker acceptance. The raw attestation is not retained for independent signature replay. Production approval, executor receipt processing and Google writes remain untested.
- Two existing GAM profiles share one installed OAuth client and an active Workspace super administrator identity. The directory token is limited to directory reads and the reporting token to audit and usage reads. Neither supplies the pilot grant. Google recorded the operator’s separate grant, but the executor still has no enrolled profile. Live directory reads found 76 users and 36 groups. Names and aliases identified no dedicated test pair. The candidate user is active, non-admin and has previously signed in. The candidate project group has two direct members. Both direct and derived membership checks were negative. On 12 December at 01:48 and 02:02 UTC the account, stable group ID, two direct members and absence of direct and nested membership were rechecked. One intervening group GET timed out. Repeating the full read sequence succeeded with unchanged IDs and membership. The group is operational. Its message history, resource access and distribution effects have not been established.
- No production Workday defect has been observed. Polling and its timer are off. The broker and producer remain independent of the staged executor.

## Prepared on Marcomm Station

The recommended host is Marcomm Station because it owns the broker and the available replay state. Its Docker administrators are within the trust boundary. The dedicated non-login Linux account `gamcp-executor` (UID/GID 48063) is scoped to the new pilot image. The [manual Compose project](../deploy/pilot/compose.yaml) has no default service, daemon or timer. The image's default operation is local inspection. It uses a read-only root filesystem and read-only trust and OAuth mounts.

The staged pilot image is `gamcp-membership-pilot:local` with ID `sha256:8adfd375b50d6483e9eaacbe2d256a9f7d71e89575c12cacb30bb0bbdd4acacb`. Check that ID before any future use. No executor process was activated.

The offline setup copied only executor credentials, the enrolled subject and the derived public receipt key into root-owned executor configuration. It pinned the SHA-256 fingerprint of the public key against the operator handoff. Configuration is mode 0440. The attempted-write journal is on its own persistent volume. The pilot has no password custody key. The four external Docker volumes are `gamcp-executor-trust`, `gamcp-executor-state`, `gamcp-executor-oauth` and `gamcp-executor-backup`. The [initializer](../deploy/pilot/prepare.py) is for empty volumes only. It requires the trusted broker configuration mounted read-only at `/broker`, the four fresh volumes at `/trust`, `/state`, `/oauth` and `/backup`, and the independently verified DER SubjectPublicKeyInfo digest in `EXPECTED_SPKI_SHA256`. Never reinitialize a live ledger.

The network-disabled inspection verified account identity, trust and the journal schema. The executor token and enrolled subject matched the broker. A temporary restore of the initial backup matched the empty ledger and passed SQLite integrity checks. The OAuth volume is empty. All 27 isolated tests passed, including an idempotent signed rejection with one audit event, no claim and no subsequent approval. They included receipt verification, rejection of mismatched pilot inputs, simulated membership creation, replay, recovery and Node signature interoperability. Tests covered a reused client, a changed client, missing or excess scopes, an incorrect account, and existing or ambiguous membership. A network-disabled import into temporary filesystems installed a synthetic profile at 0440 as root with group 48063 and refused replacement. No production credentials were installed in the OAuth volume.

## Decisions and next steps

1. The personal rejection and audit check are complete. Do not resubmit that test. Keep the executor and all scheduling off.
2. Review the exact draft on the host in `~/.config/gamcp-production/membership-review.json` (0600). It contains the stable user ID, group email, native change fields and locally derived HTTP request. There is no timed proposal or live request for this pair. The change is one `member.create` with the group ID as parent, the user's primary email, role `MEMBER` and default delivery. San reviewed the potential for group mail and resource access and confirmed this exact scope for later Workday approval. The private draft and derived request matched that choice on recheck. Hold for fresh review if the target, role or delivery changes. User creation and password custody are outside this test.
3. San selected the existing active Workspace super administrator. No additional administrator role is indicated. The administrator's existing read tokens cannot authorize an insert. On Marcomm Station, the installed desktop client JSON passed the offline checks for private permissions and a distinct client ID. The existing read profile matched the chosen administrator. The operator subsequently ran the helper on port 18769. The grant and local verification have different outcomes, described below. The administrator's [membership scope](https://developers.google.com/workspace/admin/directory/reference/rest/v1/members/insert) permits membership management across groups allowed to that identity. The pilot limits the actual operation to a single reviewed addition. The [customer read scope](https://developers.google.com/workspace/admin/directory/reference/rest/v1/customers/get) supports the tenant check. The general executor's broader scope policy is unchanged.
4. San reported that GAM 7.56.00 rejects the membership scope during OAuth creation. Use the [dedicated consent helper](../deploy/pilot/consent.py) with Google's [InstalledAppFlow](https://google-auth-oauthlib.readthedocs.io/en/latest/reference/google_auth_oauthlib.flow.html) instead. Its dependency is locked in the host development group and excluded from production images. The helper requests exactly these scopes, disables incremental authorization and uses PKCE.

   - `https://www.googleapis.com/auth/admin.directory.group.member`
   - `https://www.googleapis.com/auth/admin.directory.customer.readonly`

The simulation exercised the OAuth library's URL generation, callback and token exchange with synthetic responses. Tests covered scope and identity mismatches, refresh, file protection and overwrite refusal. The resulting synthetic GAM profile passed the existing staged importer on temporary filesystems with networking disabled. The local audit checks also reject conflicting identities, stale or ambiguous events, a different tenant and broader scopes.

On 12 December a second SSH forward failed on the browser machine with `Address already in use` for port 8769. On Marcomm Station, VS Code already had two loopback connections to the original helper. The accepted connection was idle while another had data queued. The Mac listener's identity was not independently checked. The revised helper limits idle connections to two seconds and continues waiting after unrelated requests. A synthetic local test reproduced the connection order, rejected a wrong OAuth state and accepted the matching callback on an alternate port. The scope set remains unchanged.

**Live consent on 12 December 2026.** The remote callback reached the helper at revision `1f8d7864e94319cebb43ecfae7343dd50ba5df07`. Token exchange, refresh token presence, client and scope checks passed before the helper reported “Google did not confirm the enrolled administrator subject.” The old message did not distinguish an omitted subject from a conflicting subject or email. The separate SSH connection refusal does not explain the identity failure. The process exited without saving a profile. No token response was retained.

Using the existing read-only Reports profile, an operator check found one [Google OAuth authorization event](https://developers.google.com/workspace/admin/reports/v1/appendix/activity/token) at 03:00:02.023 UTC. The client ID, exact two scopes, actor email and stable profile ID matched enrollment. The event customer ID also matched the directory reader’s tenant. No matching denial or revocation appeared in the checked interval starting at 02:30 UTC. The new matcher accepted the historical event in its own time window and excluded it from a later one. The event cannot recover a lost refresh token. No new grant was initiated by the agent.

For a remote browser use **one** loopback forward. An existing VS Code Remote connection with the same local and remote port in the Ports panel is sufficient. Otherwise run the following in a private terminal on the browser machine before starting the helper. Skip forwarding for a browser running on Marcomm Station.

```sh
ssh -o ExitOnForwardFailure=yes -L 127.0.0.1:8769:127.0.0.1:8769 mdgadmin@mdg-marcomm
```

If the local port is busy, inspect it on macOS with `lsof -nP -iTCP:8769 -sTCP:LISTEN`. Leave unrelated listeners alone. If necessary use an unused port on both sides, for example `ssh -o ExitOnForwardFailure=yes -L 127.0.0.1:18769:127.0.0.1:18769 mdgadmin@mdg-marcomm`, and append `--port 18769` to the helper. A change of port requires a fresh authorization URL. Never edit a callback or transfer it between machines. Before restarting, check the original terminal and whether a profile was saved. If the browser already accepted a grant, review it in Google before repeating consent.

In that private shell on Marcomm Station, run the offline check first. The dedicated desktop JSON must be at `$GAMCFGDIR/client_secrets.json` (0600) in a private directory (0700). The default command makes no Google request.

```sh
cd "$HOME/projects/gam-mcp"
umask 077
export GAMCFGDIR="$HOME/.config/gamcp-production/membership-consent"
read -r -p 'Approved Google administrator email: ' PILOT_ACCOUNT
export PILOT_ACCOUNT
uv run --locked python -m deploy.pilot.consent
```

**Only after explicit authorization for the Google grant**, continue in the same terminal. Open the private URL printed by the helper in the browser within five minutes. Confirm the chosen administrator and both permissions before consenting. Keep the URL, codes and credentials out of chat and recordings.

```sh
uv run --locked python -m deploy.pilot.consent --authorize
```

**Optional audit verification for this pilot.** Only if San accepts grant correlation as a fallback for an absent subject, run the following command **instead of** the previous authorization command, using the existing port 18769 tunnel. Keep the dedicated client exclusive to this one consent session. The default policy still requires the direct subject. Do not run both commands.

```sh
uv run --locked python -m deploy.pilot.consent --authorize --port 18769 --verify-via-audit
```

If the token omits `sub`, the opt-in path checks the Google customer with the new token and uses the separate reporting profile for a read-only lookup. It requires exactly one matching authorization for this client across the tenant, with the enrolled email and stable ID, matching customer ID and exact scopes. The event must fall within the current attempt, starting no earlier than 60 seconds before callback and ending five seconds after token exchange. It allows up to five minutes for reporting delay. A conflicting identity, denial, revocation, ambiguous authorization or missing evidence stops enrollment. No historical grant can be reused. Audit correlation establishes who authorized the client within the window. It cannot cryptographically bind that event to a particular access token. This opt-in path has been tested with synthetic tokens and historical read-only evidence. End-to-end enrollment with a new live token remains unverified.

Check the terminal for success. The helper checks the granted scope set and [Google access token metadata](https://github.com/googleapis/google-auth-library-nodejs/blob/main/src/auth/oauth2client.ts) against the dedicated client and the existing administrator's Google subject. It requires a refresh token. It stores only the matched account metadata in the GAM decoded identity field and leaves the ID token null. It requests no OpenID, email, profile or broader group scope. If verification fails, stop and review the grant in Google before retrying. A failed local check cannot undo a grant already accepted in the browser. Never substitute a typed account for verified identity or expand the scopes.

A successful run publishes `$GAMCFGDIR/oauth2.txt` atomically with mode 0600 and refuses replacement. This does not import the profile, start an executor or submit a proposal.

5. After consent, import the profile once. Obtain separate permission before running any executor command, including the read-only preflight. The importer requires the selected client, the specified account and both approved scopes. The consent helper enforces exact equality even though the general GAMCP client also accepts standard identity scopes. Protect the source credential and remove the temporary copy after successful enrollment under the operator's credential policy.

```sh
docker run --rm --network none --read-only --user 0:0 \
  --security-opt no-new-privileges -e PILOT_ACCOUNT \
  -v "$GAMCFGDIR:/consent:ro" -v gamcp-executor-oauth:/oauth \
  --entrypoint /app/.venv/bin/python gamcp-membership-pilot:local /app/import_profile.py install
```

Once authorized, use the values from the private draft after rechecking the stable IDs and primary addresses with the read profile.

```sh
export GROUP_ID="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["change"]["parent"])' "$HOME/.config/gamcp-production/membership-review.json")"
export MEMBER_EMAIL="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["change"]["values"]["email"])' "$HOME/.config/gamcp-production/membership-review.json")"
docker compose -f deploy/pilot/compose.yaml run --rm executor preflight "${GROUP_ID:?}" "${MEMBER_EMAIL:?}"
```

6. Preflight performs only customer and [membership](https://developers.google.com/workspace/admin/directory/reference/rest/v1/members/hasMember) GETs. It requires an explicit negative membership result. The runner repeats these checks before claiming. Check granted scopes and role evidence separately. Only a controlled write can establish effective insert success. After authorized consent and successful preflight, recheck account status, role, group and membership against the confirmed draft. Prepare one fresh 30-minute native proposal via `prepare_directory_change`, then submit with `submit_directory_approval`. San reviews and approves the exact item in production Workday. Retain the original request UUID and digest. Verify signed approval and ensure it is the only eligible request.
7. **Only after San explicitly authorizes execution**, run the following once with values from the reviewed request. The manual runner uses the existing claim, receipt, start and replay protections. It refuses a returned claim for any different request, manifest, group, member, role or batch before start. An unrelated claim can remain reserved for up to 90 seconds. The general poll command is never a health check.

```sh
docker compose -f deploy/pilot/compose.yaml run --rm executor execute-approved-member \
  "${GROUP_ID:?}" "${MEMBER_EMAIL:?}" "${REQUEST_ID:?}" "${MANIFEST_SHA256:?}"
```

8. Read the exact request and member role back from Workday and Google. Compare the admin audit event and journal. Any subsequent removal requires a separate decision.

## Recovery

Stop execution before taking a consistent SQLite online backup of both the broker and executor journals into separately protected storage. Record their common cutoff. Verify integrity and restore into scratch volumes first. The initial local backup predates the pilot and cannot recover later writes. Keep one live executor ledger at `/var/lib/gamcp-admin/approvals.sqlite3` across any future SSHSIG and Workday executors. Reconcile any prior ledger and every possibly consumed UUID before permitting a restored process to run.

If a claim times out before start, confirm its state with the broker. If start or the provider call may have succeeded, inspect the attempt, journal, Google membership and Google admin audit event. Preserve an uncertain outcome until verified. Use [the reconciliation procedure](workday-operations.md#recovery) on the original attempt with a non-secret evidence ID. A lost result acknowledgment calls for resending only the journaled result. Never repeat the membership insert for an ambiguous outcome. Rebuild or restore protected trust independently and verify the broker key pin after recovery.

The staged image contains the recovery CLI. After separate operator authorization for reconciliation, use this from the repository root with the original attempt UUID, a verified outcome (`succeeded` or `failed`) and an evidence reference. This path records the result without claiming work or calling Google.

```sh
docker compose -f deploy/pilot/compose.yaml run --rm \
  --entrypoint /app/.venv/bin/gamcp-workday-executor executor \
  reconcile "${ATTEMPT_UUID:?}" "${OUTCOME:?}" "${EVIDENCE_ID:?}"
```
