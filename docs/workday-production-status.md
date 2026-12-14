# GAMCP and Workday production status

## Production deployment, 14 December 2026 SGT

The authorized rollout completed with **Workday v24, environment revision 8**, and **GAMCP runtime `hub-1bf4cf6d86a1`**. The `google-workspace.directory@1` registration is enabled. The production GAMCP producer uses Approval Hub v2 for new requests. Read-only checks verified the deployment and registration. The rollout made no live submissions or Google writes. There were no old execution grants to carry forward. A future provider write still needs its own authorization and independent verification.

[Start one person's onboarding](chatgpt-onboarding.md) and review it in the [registered workflows queue](https://ihsan-dash.buildsyour.app/#approvals/workflows/v2/). The private review link is `https://ihsan-dash.buildsyour.app/#approvals/workflows/v2/<request UUID>`. See the [integration guide](https://ihsan-dash.buildsyour.app/approval-integrations) for other workflows.

## Current authorization

Follow the [permission boundary](workday-operations.md#permission-boundary). The rollout grants no standing permission to submit or execute directory changes. **Approve only** saves the decision without dispatch. **Approve & Execute** records the decision and separately authorizes the host for the exact eligible selection. **Execute** adds that authorization later to an eligible, unexpired approval. No extra chat instruction is needed. Keep polling and scheduling off.

The restricted path supports one internal root-OU creation with up to three ordinary `MEMBER` additions, or one to three additions for the same existing internal account. Use a fresh request per person. Verify the actual results and handle [v2 recovery](approval-hub-v2.md#recovery-and-rollback) by original ID. Keep existing v1 requests on v1. The manually authorized legacy `execute_directory_batch` tool cannot act on v2.

---

## Historical deployment and pilot evidence

Everything below records earlier deployments, authorizations and procedures. Preserve it for audit and recovery. The old image references, manual execution commands and prior decisions do not apply to new v2 work.

The following readiness snapshot is from 12 December 2026 UTC. Both Google profiles are installed. Read-only checks passed for all four proposed accounts and all four target groups. The first account-only production write succeeded and was independently verified. One-time administrator pickup and verified recipient handoff are complete. No membership write has been tested. See the timestamped status below. The previous single-membership pilot is retired.

## Browser pickup update, 12 December 2026

At that point the production broker used `gamcp-production:pickup-4dbc612ac389`. The producer and manual runner were unchanged. The existing tailnet HTTPS route serves `gamcp-browser:dec12-v2` from the private pickup Compose project. The network-disabled custody process shares the existing journal and key. Reporting and verified handoff remain manual. The previous static launcher configuration is saved as `compose.static.yaml` in the deployment directory.

All 43 isolated tests passed. Browser tests with synthetic data covered mobile and desktop widths, one-time decryption and rejection of repeated pickup. The live page and encrypted sample exchange were verified separately. The deployment host was denied by the live identity check as expected. A signed-in custodian device still needs to run the sample to verify the complete live path. No production pickup was performed during deployment.

## Historical v1 deployment, 12 December 2026

The v1 single-operator HTTP connector could prepare, submit and inspect requests, then relay [one approved batch](executor-activation.md) to the private executor after separate operator authorization. A manual runner handled individually authorized onboarding items. The custodian could use [browser pickup](pickup-link.md) or the manual terminal command.

- On 12 December the production broker and MCP producer were running image `gamcp-production:fcb07a54b136` with restart policy `unless-stopped`. The production tunnel was running. No source differences under `src/` were found between that revision and the checked branch. No Workday or broker redeployment was required. The reported Workday version is v23, environment revision 7.
- The connected ChatGPT app exposed preparation, submission and status tools. A live status read matched the original successful request, item ID, manifest digest and final custody event. Four synthetic preparation results from that app passed offline validation in the pinned runner image with the expected requester and dependency structure. No synthetic request was submitted. The earlier production submission used the GAMCP producer. A separate live submission from the ChatGPT app was not performed in this check.
- All 35 isolated tests passed again with Node available, including the full synthetic onboarding flow and signature interoperability. Compose validation passed. The installed membership profile completed read-only membership checks covering direct and nested access on all four intended group IDs for the account without group assignments. Each returned absent. A real membership insert still needs its first authorized trial. No other user was processed.

## Historical authorization, 12 December 2026

**Hold further production writes.** The operator separately authorized one production execution for the approved account-only request. That authority was consumed. Do not repeat the creation. Keep scheduling and general polling off. The original administrator remains selected. On Marcomm Station, `~/.config/gamcp-production/onboarding-review.json` and the adjacent `onboarding-review-notes.json` are owner-only (0600). The notes identify the unchanged draft by SHA-256 and record the operator's timing and custody decisions. These files have no execution authority. Keep personnel details and group IDs out of this public repository.

### Verified scope and open decisions

- Before the first creation, a search of 76 current users, seven recently deleted user records and 36 groups found no proposed address in the checked primary addresses or aliases. A partial name match was a different person. The proposed root OU matches current accounts. Recheck immediately before submission.
- Four requested addresses resolve to four groups. One address is an alias. Use the stable parent IDs and include the canonical addresses and aliases in the private review. One team group is a child of a division group which is itself a member of both broad distribution groups. A current direct team member who lacked direct broad memberships tested positive in both [nested membership checks](https://developers.google.com/workspace/admin/directory/reference/rest/v1/members/hasMember). Membership does not establish delivery or posting rules. The team also confers division membership.
- The source requests four accounts and nine group inclusions. Recommend five direct additions and verification of four inherited inclusions. If direct membership is required in all nine cases, add the broad groups first and the nested team last. No groups are requested for one account. Do not remove any membership. Use ordinary MEMBER and default delivery.
- The owner requested same-day activation for all four accounts, ahead of their reporting dates. No automatic activation is scheduled. Account access and group mail could begin early. San will collect each password once in a private terminal and hand it over in person after verifying identity. The 24-hour pickup window starts at reservation. It does not establish a Google password expiration time.
- The first request covers the account without memberships. Confirm the other three addresses, name splits, OU, group plan and handoff readiness before submitting them. No other onboarding request has been submitted.

### First account-only request

- At 04:20 UTC on 12 December the production tenant and user lookup passed again. Directory and alias checks were clear. The private draft matched its recorded digest. The proposal contains one root OU creation with a required password change at first login. It has no memberships or dependencies. The exact canonical submission is stored under the private operator directory in `onboarding-submissions/<request UUID>.json` with mode 0600.
- The production broker recorded one `submitted` event at 04:20:35 UTC. Producer readback and a read-only broker database check matched the private manifest SHA-256 and native UUID. At 04:20:48 UTC revision 1 was pending with no selection, execution `not_started`, zero broker attempts and zero local reservations or attempts. The native validity window ends at 04:50:22 UTC on 12 December. Check current state by the original request ID before any further action.
- At 04:23:03.451241 UTC the broker accepted the enrolled Workday owner's approval. The corresponding audit event was recorded at 04:23:03.451312 UTC. Producer readback and an independent read-only broker database query matched the original private submission digest, revision and single selected native UUID. The reconstructed decision fingerprint matched the stored decision, which linked to one BFF attestation by principal and idempotency key. The audit contained one producer submission followed by one approval from the enrolled owner. The broker verifies the signed attestation on receipt and does not retain the raw token for independent verification.
- At 04:23:59 UTC this was the only approved request waiting. The item was `not_started`. There were zero broker attempts, local reservations, local attempts or password pickup records. No executor service or timer was present in either systemd scope.
- The operator gave separate permission for this single creation. Before execution the directory address and aliases were still clear, the local ledger was empty, and only the intended approval was waiting. The pinned manual runner claimed the item at 04:25:07 UTC, confirmed start and reserved its UUID locally. The broker recorded success at 04:25:11 UTC. The ledger and broker agreed on one successful attempt, acknowledged result and the original native item. No other request was executed. No polling or timer was enabled.
- Google recorded creation at 04:25:10 UTC. Independent Directory reads by address and stable ID matched the approved name, primary address and root OU. The account was active, unarchived, neither administrator nor delegated administrator, and required a password change at first login. Group lookup returned zero groups. The Google Admin audit showed one matching `CREATE_USER` event for the selected administrator at 04:25:13.637 UTC in the checked interval. This confirms the provisioning grant worked for this operation. Membership insert permission remains untested.
- At 04:25:26 UTC the local journal passed integrity checks and both custody events (`reserved`, then `ready`) had been acknowledged by the production broker. The temporary runner exited.
- The broker recorded one administrator pickup at 04:27:56.392727 UTC on 12 December. Producer readback and the broker audit showed the same sequence of custody events for the original successful attempt. At 04:28:17 UTC the local journal showed `retrieved` with its encrypted password field cleared, all three reports acknowledged and no outstanding results or custody events. Integrity checks passed. The one-time pickup is consumed.
- San confirmed verified recipient handoff. At 04:30:26.585134 UTC the production broker recorded one handoff event for the original attempt. The local status was `handed_off`, the encrypted password field remained empty, all four custody reports were acknowledged and zero reports were pending. ChatGPT read back the same event. Exactly one successful execution was recorded. The case is closed.
- No other account or membership is covered by this authorization. For subsequent requests, confirm the private plan, refresh the directory checks and obtain separate submission, Workday decision and execution authorization.

### Pickup key recovery

At 04:20 UTC an offline, network-disabled process encrypted the live pickup key file using Fernet with a new independent wrapping key. It mounted the source read-only with no journal or Google profile. Two separate root-only Docker volumes hold the encrypted file (`gamcp-custody-recovery`, `key.json.fernet`) and wrapping key (`gamcp-custody-wrap`, `recovery.key`). Directory modes are 0700 and file modes are 0400. Neither volume is attached to a service. A second offline process restored into temporary memory, verified byte equality and tested encryption and decryption using a random challenge. The original key was unchanged.

This protects against loss of the live key volume on this host. Loss of the host or Docker storage can destroy both recovery components. Docker administrators can access both. Keep both volumes out of cleanup operations. No off-host copy was made.

For an authorized recovery, stop execution and custody access. Preserve the current key volume and journal. Mount both recovery volumes read-only in a network-disabled, unlogged container using the pinned image. Read the wrapping key as bytes and use `Fernet(wrapping_key).decrypt(ciphertext)` in memory. Validate the recovered JSON and its `pickup_key` using Fernet. Write exclusively into a fresh empty volume as `key.json`, owner/group `0:48063`, mode 0440, directory mode 0750 with the same owner and group. Check readability as UID 48063 and verify a synthetic round trip. Compare with the original if available. Confirm the key matches the journal before switching mounts under separate authorization. Never print the key, initialize a replacement over the original, or restore an old journal to repeat a pickup.

### Deployed manual runner

On 12 December the manual [onboarding project](../deploy/pilot/onboarding.yaml) was built on Marcomm Station. Local image `gamcp-onboarding:local` has ID `sha256:17e07ef3a2aa99f1d3b2354f3c5e3c990af71561ebfd16211b3607ea5225badd`. It uses the previous pilot image and non-login UID/GID 48063, pinned broker trust and the same persistent UUID ledger. Each command is manual. Both services have container logging disabled. Custody runs without networking or OAuth mounts. The runner is restricted to one exact item of a fully approved single-person request containing one root-OU creation and zero to three distinct dependent ordinary memberships. It checks the receipt, request ID, digest, native item ID, address, operation and applicable group ID. It exposes no polling command.

The separate `gamcp-users-oauth` and `gamcp-onboarding-key` volumes were initialized offline. Key permissions and encryption round trip passed. Never rerun [initialization](../deploy/pilot/prepare_custody.py) on populated volumes. The separate local backup is described above. Losing it requires normal password reset for pending pickups. Docker administrators remain within the trust boundary. Both OAuth volumes were empty at staging. The authorized imports below left the private host source files intact.

All 35 isolated tests passed, including client reuse, separate scope checks and preservation of the existing profile. Coverage includes the full four-item synthetic request, distinct OAuth scopes, account-only operation, wrong targets, elevated roles, partial decisions, duplicate execution, uncertain outcomes, one-time pickup and handoff reporting. The built image loaded a synthetic user profile as the dedicated identity in temporary storage and refused replacement. The isolated tests alone do not establish live insert permission.

### Authorization and preflight

**Shared-client consent succeeded. Do not repeat consent for this setup.** On 12 December 2026 the operator used the helper at `f92171f7f9967e5ac2bdf93a1f003cbbf046f4d4`. At 04:04 UTC the dedicated client had only a membership profile. Google recorded the new [user administration grant](https://developers.google.com/workspace/admin/directory/reference/rest/v1/users/insert) at 04:06:51.374 UTC. The host saved the user profile at 04:10:41 UTC. Independent verification through the read-only Reports and Directory profiles matched one event in the checked consent window, the selected active super administrator's email and stable ID, tenant, client and exact scope set. No matching denial or revocation appeared in the checked interval.

At 04:14 UTC both owner-only 0600 files passed validation. The host refreshed each credential separately in memory and checked Google's live token metadata. Both refreshes succeeded without modifying either profile. They use the same dedicated desktop client and two distinct refresh credentials.

| Profile | Exact granted scopes under `https://www.googleapis.com/auth/` |
|---|---|
| Membership | `admin.directory.group.member` and `admin.directory.customer.readonly` |
| User provisioning | `admin.directory.user` and `admin.directory.customer.readonly` |

Neither token supplied a subject in its metadata. The independent audit check establishes the administrator's authorization of the client during the consent window. It cannot cryptographically identify an individual access token. The user scope permits more than creation, including deletion. The manual runner limits user changes to creation. At that stage no live provider write had been tested. The first creation is documented above.

#### Observed after operator authorization

- At 04:17 UTC on 12 December, the pinned image validated the account, client and exact scope sets offline. With networking disabled, the importer installed the membership profile in `gamcp-executor-oauth` and the provisioning profile in `gamcp-users-oauth`. Both destinations matched the source JSON and had owner/group `0:48063` and mode 0440. No scope changes or new consent.
- Four temporary runner invocations under UID/GID 48063 returned `read_only_checks_passed`. The provisioning profile verified the tenant and received the expected user lookup HTTP 404 for each address. A separate temporary process with only the installed membership profile mounted verified the tenant and read all four direct membership lists by stable group ID. No proposed address appeared. Independent directory reads confirmed the alias, nesting and stable IDs. The original administrator was still active with super administrator privileges.
- Offline validation passed for all four creations and nine possible membership additions. The payloads require a password change at first login. New user IDs and per-user nested membership checks must wait for creation and propagation. Successful reads cannot prove Google will accept an insert.
- Before and after these checks the broker held only the two historical requests and zero attempts. Local reservations and attempts remained at zero. SQLite integrity passed and there were zero pickup records. The executor configuration pointed at the production broker and its receipt keys parsed. No executor service or timer was present in either systemd scope. No temporary runner remained. These preflight checks made no claim, submission or Google directory write. They did not poll or generate a password.

#### Recovery reference only

The current profiles are already installed. For future re-enrollment use the same administrator and separate files. The helper rejects a partial or combined three-scope token. If consent needs to be replaced, review the existing grants first. Keep the stored profiles protected and do not overwrite them.

In a private terminal use one loopback forward to port 18769 as described below. Run the offline check first.

```sh
cd "$HOME/projects/gam-mcp"
umask 077
read -r -p 'Approved administrator primary address: ' PILOT_ACCOUNT
export PILOT_ACCOUNT
uv run --locked python -m deploy.pilot.consent --user-creation --reuse-membership-client
```

Only after permission for the new grant, use the following interactive command. The optional audit verification is described below. It requires a fresh authorization event for the exact user scope set on this client. Keep the consent window exclusive to this enrollment. The default without the flag requires a direct subject.

```sh
uv run --locked python -m deploy.pilot.consent --user-creation --reuse-membership-client --authorize --verify-via-audit --port 18769
```

#### Offline installation reference and read-only preflight

**Do not repeat the completed imports.** For a future authorized installation into empty volumes, set `PILOT_ACCOUNT` to the verified administrator address in the private shell. Verify the pinned image and install each profile once. For the shared client, pass the membership desktop JSON to both imports. If a separate user client was chosen, use `user-consent` as the last argument to the second call instead. Skip any already installed profile after verifying its identity and scope set. The importer refuses replacement.

```sh
cd "$HOME/projects/gam-mcp"
read -r -p 'Approved administrator primary address: ' PILOT_ACCOUNT
export PILOT_ACCOUNT
IMAGE=sha256:17e07ef3a2aa99f1d3b2354f3c5e3c990af71561ebfd16211b3607ea5225badd
test "$(docker image inspect gamcp-onboarding:local --format '{{.Id}}')" = "$IMAGE" || exit 1
install_onboarding_profile() {
  docker run --rm --network none --read-only --user 0:0 \
    --security-opt no-new-privileges -e PILOT_ACCOUNT \
    --mount "type=bind,src=$HOME/.config/gamcp-production/$1/oauth2.txt,dst=/consent/oauth2.txt,readonly" \
    --mount "type=bind,src=$HOME/.config/gamcp-production/$4/client_secrets.json,dst=/consent/client_secrets.json,readonly" \
    -v "$2:/oauth" \
    --entrypoint /app/.venv/bin/python "$IMAGE" -m deploy.pilot.import_profile "$3"
}
install_onboarding_profile membership-consent gamcp-executor-oauth install membership-consent
install_onboarding_profile user-consent gamcp-users-oauth install-user membership-consent
```

Use the confirmed private email for read-only preflight without separate permission. The new-account check expects a verified tenant and a Google user lookup returning 404. Independently rule out group aliases, deleted accounts and pending provisioning.

```sh
onboarding_command() { docker compose -f deploy/pilot/onboarding.yaml run --rm "$@"; }
onboarding_command --no-deps -T runner preflight "${EMAIL:?}"
```

### Controlled execution and handoff

**Historical v1 procedure.** For v2 use the [current onboarding guide](chatgpt-onboarding.md) and [v2 reporting and recovery procedure](approval-hub-v2.md#recovery-and-rollback). Keep custody and verified handoff separate from execution.

Start in the checkout on Marcomm Station. Confirm the deployed image before using the manual services. Set shell variables from the private, verified request and independent Google readback for this person only. Copy values individually. Never evaluate command text supplied in a request.

```sh
cd "$HOME/projects/gam-mcp"
onboarding_command() {
  test "$(docker image inspect gamcp-onboarding:local --format '{{.Id}}')" = sha256:17e07ef3a2aa99f1d3b2354f3c5e3c990af71561ebfd16211b3607ea5225badd || return 1
  docker compose -f deploy/pilot/onboarding.yaml run --rm --no-deps "$@"
}
```

1. Use `prepare_directory_change` separately for each confirmed change. Submit one person per `submit_directory_approval` with user creation first. Pass the exact native strings including the final newline. Every membership must have just that creation UUID in `depends_on`. Do not put a password in the manifest. Record the submission UUID, manifest SHA-256 and native UUIDs privately.
2. San reviews the entire request in production Workday. Check `get_directory_approval` for the exact signed decision, hash, owner, selection, remaining time and execution status. Ensure this is the only eligible request. A mismatch can reserve another item until its claim expires. Do not claim as a diagnostic.
3. **Only after separate execution authorization**, run once for the approved creation. Verify the result in Workday and read the Google account back. Check the primary address, name, OU, stable ID, no administrative privileges and forced password change. Wait for [Google propagation](https://developers.google.com/workspace/admin/directory/reference/rest/v1/users/insert). Do not repeat an uncertain write.

```sh
onboarding_command runner execute-one "${REQUEST_ID:?}" "${MANIFEST_SHA256:?}" "${CREATE_ID:?}" "${EMAIL:?}"
```

4. Skip this step for an account without memberships. For each authorized membership in reviewed order, set the stable user ID from readback and the group and native membership IDs from the approved request. Verify group identity and direct and nested membership. Stop on any mismatch or inherited access. Run only the preflight unless execution of this item is authorized. Verify each result and the final intended access independently.

```sh
onboarding_command runner preflight "${EMAIL:?}" --user-id "${USER_ID:?}" --group-id "${GROUP_ID:?}"
onboarding_command runner execute-one "${REQUEST_ID:?}" "${MANIFEST_SHA256:?}" "${MEMBER_ID:?}" "${EMAIL:?}" --user-id "${USER_ID:?}" --group-id "${GROUP_ID:?}"
```

5. Only the designated authenticated custodian may run pickup in an unrecorded terminal, within 24 hours of reservation. The command displays the password once. Never use chat, logs, screen capture or agent tools for pickup. The report action sends pending journaled outcomes and audit events without claiming work. After pickup report the pending handoff. Confirm handoff only after actual delivery to the verified recipient, then report again. Verify the Workday audit sequence. A lost display or expired pickup requires a normal reset.

```sh
onboarding_command custody pickup "${CREATE_ID:?}"
onboarding_command runner report
# Pause for the actual verified handoff.
onboarding_command custody confirm-handoff "${CREATE_ID:?}"
onboarding_command runner report
```

6. For uncertain results follow Recovery below. After verified evidence and separate reconciliation authority, use `onboarding_command runner reconcile "$ATTEMPT_UUID" "$OUTCOME" "$EVIDENCE_ID"`. For a lost acknowledgment alone use `onboarding_command runner report`. Never repeat creation to finish an expired batch. Obtain fresh membership-only approvals for outstanding memberships after checking Google.

## Historical evidence for the original pilot

- Workday reported production v23, environment revision 7, source `80fa4a9e355a5cfaa20d4a05337921090b9791f7`, with authenticated list reads working. Production uses `https://gamcp-approvals.darulghufran.org`. The running production broker's enrolled owner matched Workday's verified production subject. The preview uses its own subject and separate state.
- On Marcomm Station, the broker and producer are running image `gamcp-production:fcb07a54b136` (image ID `sha256:3cb4304c09682642e642bac18ad3779b6385ded187cfad46d2e99466c510e63d`) from commit `fcb07a54b1362340e4a4ef17d0c3cd6469895592`. These deployments predate this readiness update.
- Before staging, the checked deployment inventory, service units, timers, local executor paths, containers, volumes and operator handoff identified no existing privileged executor or shared journal. The production broker had zero attempts. No executor system or user unit, timer, matching cron job or executor container was found on `mdg-marcomm`. No other authorized executor host was identified. This finding covers available records and Marcomm Station. If a legacy installation surfaces, freeze both paths and reconcile its original journal before using this one.
- **Production signed rejection passed.** The synthetic membership test was submitted at 01:38:21 UTC, revision 1, with expiry at 02:08:16 UTC. The broker accepted the owner's rejection at 02:01:16.434696 UTC on 12 December 2026. Producer API readback and a separate read-only SQLite query matched the enrolled owner and original SHA-256 manifest digest. One decision was linked to one attestation by principal and idempotency key. The audit sequence was `submitted` then one `rejected` event at 02:01:16.434780 UTC by that owner. Selection was empty, request and item were `not_started` and there were zero attempts. The deployed broker verifies the Workday HS256 attestation including the owner, issuer, audience, time window, method, path and request body before recording a decision. This evidence establishes broker acceptance. The raw attestation is not retained for independent signature replay. Executor receipt processing against a live claim and Google writes remain untested.
- **Production approval and expiry verified.** The broker also contained a single-item membership request submitted at 02:30:37 UTC and approved at 02:32:05 UTC by the enrolled owner. A read-only database check verified the original manifest digest, requested group, member, ordinary role, selection, one linked attestation and one approval event. Validity ended at 03:00:26 UTC. The broker recorded the item as skipped at 03:00:52 UTC. The historical decision remains approved. Request and item execution are both `skipped`. The broker had zero attempts across both requests. The executor ledger had zero reservations and attempts. No live request is eligible.
- **Target changed after approval.** The earlier read-only checks at 01:48 and 02:02 UTC found an active non-administrator. The Google admin log shows an `ASSIGN_ROLE` event for that user at 02:40:00 UTC, after the approval. At 03:19 UTC the Directory API by stable ID and primary address, plus the GAMCP record, showed [super administrator status](https://developers.google.com/workspace/admin/directory/reference/rest/v1/users) on the same active user. The selected OAuth administrator is a different account. Group ID and address still match the draft. There are two direct members and the target is neither a direct nor a nested member. This privilege change requires renewed review. It is independent of the skipped membership request.
- Two existing GAM profiles share one installed OAuth client and an active Workspace super administrator identity. The directory token is limited to directory reads and the reporting token to audit and usage reads. Neither supplies the pilot grant. At that stage Google had recorded the operator’s separate grant and the executor had no enrolled profile. Live directory reads found 76 users and 36 groups. Names and aliases identified no dedicated test pair. The project group is operational. Its message history, resource access and distribution effects have not been established.
- No production Workday defect has been observed. Polling and its timer are off. The broker and producer remain independent of the staged executor.

## Historical preparation on Marcomm Station

The recommended host is Marcomm Station because it owns the broker and the available replay state. Its Docker administrators are within the trust boundary. The dedicated non-login Linux account `gamcp-executor` (UID/GID 48063) is scoped to the new pilot image. The [manual Compose project](../deploy/pilot/compose.yaml) has no default service, daemon or timer. The image's default operation is local inspection. It uses a read-only root filesystem and read-only trust and OAuth mounts.

The staged pilot image is `gamcp-membership-pilot:local` with ID `sha256:8adfd375b50d6483e9eaacbe2d256a9f7d71e89575c12cacb30bb0bbdd4acacb`. Check that ID before any future use. No executor process was activated.

The offline setup copied only executor credentials, the enrolled subject and the derived public receipt key into root-owned executor configuration. It pinned the SHA-256 fingerprint of the public key against the operator handoff. Configuration is mode 0440. The attempted-write journal is on its own persistent volume. The pilot has no password custody key. The four external Docker volumes are `gamcp-executor-trust`, `gamcp-executor-state`, `gamcp-executor-oauth` and `gamcp-executor-backup`. The [initializer](../deploy/pilot/prepare.py) is for empty volumes only. It requires the trusted broker configuration mounted read-only at `/broker`, the four fresh volumes at `/trust`, `/state`, `/oauth` and `/backup`, and the independently verified DER SubjectPublicKeyInfo digest in `EXPECTED_SPKI_SHA256`. Never reinitialize a live ledger.

The network-disabled inspection verified account identity, trust and the journal schema. The executor token and enrolled subject matched the broker. A temporary restore of the initial backup matched the empty ledger and passed SQLite integrity checks. At that stage 27 isolated tests passed, including an idempotent signed rejection with one audit event, no claim and no subsequent approval. They included receipt verification, rejection of mismatched pilot inputs, simulated membership creation, replay, recovery and Node signature interoperability. Tests covered a reused client, a changed client, missing or excess scopes, an incorrect account, and existing or ambiguous membership. A network-disabled import into temporary filesystems installed a synthetic profile at 0440 as root with group 48063 and refused replacement. At 03:20 UTC the external OAuth volume was still empty and both system and user executor services and timers were absent and inactive.

## Historical single-membership pilot

1. The personal rejection and audit check are complete. Do not resubmit that test. Keep the executor and all scheduling off.
2. The superseded draft on the host at `~/.config/gamcp-production/membership-review.json` (0600) is **retired**. It contains the stable user ID, group email, native change fields and locally derived HTTP request. San originally confirmed one `member.create` with the group ID as parent, the user's primary email, role `MEMBER` and default delivery. Do not reuse the retired target. This older workflow does not handle user creation.
3. The original enrollment used the existing active Workspace super administrator. No additional administrator role is indicated. The administrator's existing read tokens cannot authorize an insert. On Marcomm Station, the installed desktop client JSON passed the offline checks for private permissions and a distinct client ID. The existing read profile matched the chosen administrator. The operator subsequently ran the helper on port 18769. The grant and local verification have different outcomes, described below. The administrator's [membership scope](https://developers.google.com/workspace/admin/directory/reference/rest/v1/members/insert) permits membership management across groups allowed to that identity. The pilot limits the actual operation to a single reviewed addition. The [customer read scope](https://developers.google.com/workspace/admin/directory/reference/rest/v1/customers/get) supports the tenant check. The general executor's broader scope policy is unchanged.
4. **Completed enrollment on the host.** On 12 December San ran the opt-in audit path of the helper at `44c3221881c394e515191bbf6ddb87cf9a082949` on port 18769. Google omitted the subject from its token metadata. The helper verified the tenant and matched a fresh authorization event, then saved the profile at 03:07:07 UTC. An independent Reports query confirmed a second event at 03:04:51.504 UTC with the same dedicated client, exact scopes, enrolled actor email and stable subject. The customer ID matched the directory reader. No matching denial or revocation was found through the check. Local validation confirmed a regular owner-only 0600 file in the private 0700 directory, the dedicated client, expected token endpoint, refresh material, matching account metadata and exactly the two pilot scopes. The two existing read profiles still use their original shared OAuth client. The saved credential has not been refreshed by the executor. Audit evidence correlates a grant to the administrator without cryptographically identifying an individual token.

### Consent history and recovery only

Skip this section for the current saved profile. Do not rerun consent. The old port 8769 helper was still waiting at the last check. Cancel only that obsolete session in its original terminal. Keep authorization URLs and credentials private.

San reported that GAM 7.56.00 rejects the membership scope during OAuth creation. Use the [dedicated consent helper](../deploy/pilot/consent.py) with Google's [InstalledAppFlow](https://google-auth-oauthlib.readthedocs.io/en/latest/reference/google_auth_oauthlib.flow.html) instead. Its dependency is locked in the host development group and excluded from production images. The helper requests exactly these scopes, disables incremental authorization and uses PKCE.

   - `https://www.googleapis.com/auth/admin.directory.group.member`
   - `https://www.googleapis.com/auth/admin.directory.customer.readonly`

The simulation exercised the OAuth library's URL generation, callback and token exchange with synthetic responses. Tests covered scope and identity mismatches, refresh, file protection and overwrite refusal. The resulting synthetic GAM profile passed the existing staged importer on temporary filesystems with networking disabled. The local audit checks also reject conflicting identities, stale or ambiguous events, a different tenant and broader scopes.

On 12 December a second SSH forward failed on the browser machine with `Address already in use` for port 8769. On Marcomm Station, VS Code already had two loopback connections to the original helper. The accepted connection was idle while another had data queued. The Mac listener's identity was not independently checked. The revised helper limits idle connections to two seconds and continues waiting after unrelated requests. A synthetic local test reproduced the connection order, rejected a wrong OAuth state and accepted the matching callback on an alternate port. The scope set remains unchanged.

**First consent attempt on 12 December 2026.** The remote callback reached the helper at revision `1f8d7864e94319cebb43ecfae7343dd50ba5df07`. Token exchange, refresh token presence, client and scope checks passed before the helper reported “Google did not confirm the enrolled administrator subject.” The old message did not distinguish an omitted subject from a conflicting subject or email. The separate SSH connection refusal does not explain the identity failure. The process exited without saving a profile. No token response was retained.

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

If the token omits `sub`, the opt-in path checks the Google customer with the new token and uses the separate reporting profile for a read-only lookup. It requires exactly one matching authorization for this client across the tenant, with the enrolled email and stable ID, matching customer ID and exact scopes. The event must fall within the current attempt, starting no earlier than 60 seconds before callback and ending five seconds after token exchange. It allows up to five minutes for reporting delay. A conflicting identity, denial, revocation, ambiguous authorization or missing evidence stops enrollment. No historical grant can be reused. Audit correlation establishes who authorized the client within the window. It cannot cryptographically bind that event to a particular access token. The second consent attempt completed this path successfully.

Check the terminal for success. The helper checks the granted scope set and [Google access token metadata](https://github.com/googleapis/google-auth-library-nodejs/blob/main/src/auth/oauth2client.ts) against the dedicated client and the existing administrator's Google subject. It requires a refresh token. It stores only the matched account metadata in the GAM decoded identity field and leaves the ID token null. It requests no OpenID, email, profile or broader group scope. If verification fails, stop and review the grant in Google before retrying. A failed local check cannot undo a grant already accepted in the browser. Never substitute a typed account for verified identity or expand the scopes.

A successful run publishes `$GAMCFGDIR/oauth2.txt` atomically with mode 0600 and refuses replacement. This does not import the profile, start an executor or submit a proposal.

### Membership-only recovery path

5. After authorization for offline installation, import the confirmed original profile once. Read-only diagnostics and preflight require no additional permission. Obtain separate permission for executor writes. The importer requires the selected client, the specified account and both approved scopes. The consent helper enforces exact equality even though the general GAMCP client also accepts standard identity scopes. Protect the source credential and remove the temporary copy after successful enrollment under the operator's credential policy.

```sh
cd "$HOME/projects/gam-mcp"
export GAMCFGDIR="$HOME/.config/gamcp-production/membership-consent"
read -r -p 'Approved Google administrator email: ' PILOT_ACCOUNT
export PILOT_ACCOUNT
docker run --rm --network none --read-only --user 0:0 \
  --security-opt no-new-privileges -e PILOT_ACCOUNT \
  -v "$GAMCFGDIR:/consent:ro" -v gamcp-executor-oauth:/oauth \
  --entrypoint /app/.venv/bin/python gamcp-membership-pilot:local /app/import_profile.py install
```

Use the updated private draft after renewed target confirmation. Read-only preflight requires no additional permission. Verify the stable IDs, primary addresses and administrator flags with the read profile before proceeding.

```sh
export GROUP_ID="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["change"]["parent"])' "$HOME/.config/gamcp-production/membership-review.json")"
export MEMBER_EMAIL="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["change"]["values"]["email"])' "$HOME/.config/gamcp-production/membership-review.json")"
docker compose -f deploy/pilot/compose.yaml run --rm executor preflight "${GROUP_ID:?}" "${MEMBER_EMAIL:?}"
```

6. Preflight performs only customer and [membership](https://developers.google.com/workspace/admin/directory/reference/rest/v1/members/hasMember) GETs. It requires an explicit negative membership result. The runner repeats these checks before claiming. Check granted scopes and role evidence separately. Only a controlled write can establish effective insert success. After successful preflight, recheck account status, role, group and membership against the confirmed draft. Repeat those reads immediately before execution and stop on any change. The pilot OAuth scopes cannot read user privilege flags, so use the independent directory reader. Prepare one fresh 30-minute native proposal via `prepare_directory_change`, then submit with `submit_directory_approval`. San reviews and approves the exact item in production Workday. Retain the original request UUID and digest. Verify signed approval and ensure it is the only eligible request.
7. **Only after San explicitly authorizes execution**, run the following once with values from the reviewed request. The manual runner uses the existing claim, receipt, start and replay protections. It refuses a returned claim for any different request, manifest, group, member, role or batch before start. An unrelated claim can remain reserved for up to 90 seconds. The general poll command is never a health check.

```sh
docker compose -f deploy/pilot/compose.yaml run --rm executor execute-approved-member \
  "${GROUP_ID:?}" "${MEMBER_EMAIL:?}" "${REQUEST_ID:?}" "${MANIFEST_SHA256:?}"
```

8. Read the exact request and member role back from Workday and Google. Compare the admin audit event and journal. Any subsequent removal requires a separate decision.

## Historical pilot recovery

At 04:31:17 UTC on 12 December 2026, with the runner stopped and no actionable work, concurrent read transactions established a common cutoff for SQLite online backups. The files are `broker-20261212T043117Z.sqlite3` in `gamcp-production-backups` and `executor-20261212T043117Z.sqlite3` in `gamcp-executor-backup`. Both files are root-only mode 0400. A separate network-disabled restore to temporary memory passed integrity checks and matched the manifest, consumed native UUID, successful attempt, cleared password field and all four custody states. The restored queue had no pending or waiting requests. These same-host snapshots cover the first completed case only. They cannot recover a lost host or later changes.

Stop execution before taking a consistent SQLite online backup of both the broker and executor journals into separately protected storage. Record their common cutoff. Verify integrity and restore into scratch volumes first. The initial local backup predates the pilot and cannot recover later writes. Keep one live executor ledger at `/var/lib/gamcp-admin/approvals.sqlite3` across any future SSHSIG and Workday executors. Reconcile any prior ledger and every possibly consumed UUID before permitting a restored process to run.

If a claim times out before start, confirm its state with the broker. If start or the provider call may have succeeded, inspect the attempt, journal, Google membership and Google admin audit event. Preserve an uncertain outcome until verified. Use [the reconciliation procedure](workday-operations.md#recovery) on the original attempt with a non-secret evidence ID. A lost result acknowledgment calls for resending only the journaled result. Never repeat the membership insert for an ambiguous outcome. Rebuild or restore protected trust independently and verify the broker key pin after recovery.

The membership image contains the recovery CLI. After separate operator authorization for reconciliation, use this from the repository root with the original attempt UUID, a verified outcome (`succeeded` or `failed`) and an evidence reference. This path records the result without claiming work or calling Google.

```sh
docker compose -f deploy/pilot/compose.yaml run --rm \
  --entrypoint /app/.venv/bin/gamcp-workday-executor executor \
  reconcile "${ATTEMPT_UUID:?}" "${OUTCOME:?}" "${EVIDENCE_ID:?}"
```
