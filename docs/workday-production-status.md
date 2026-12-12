# GAMCP and Workday production readiness

Updated 12 December 2026 UTC. The first Google write is on hold. San owns the pilot target, Google consent and execution decisions. This repository is public. Keep personal identifiers, live request links, OAuth files, tokens, private keys and private group membership details in the operator environment.

## Evidence

- Workday reported production v23, environment revision 7, source `80fa4a9e355a5cfaa20d4a05337921090b9791f7`, with authenticated list reads working. Production uses `https://gamcp-approvals.darulghufran.org`. The running production broker's enrolled owner matched Workday's verified production subject. The preview uses its own subject and separate state.
- On Marcomm Station, the broker and producer are running image `gamcp-production:fcb07a54b136` (image ID `sha256:3cb4304c09682642e642bac18ad3779b6385ded187cfad46d2e99466c510e63d`) from commit `fcb07a54b1362340e4a4ef17d0c3cd6469895592`. These deployments predate this readiness update.
- Before staging, the checked deployment inventory, service units, timers, local executor paths, containers, volumes and operator handoff identified no existing privileged executor or shared journal. The production broker had zero attempts. No other authorized executor host was identified. This finding covers available records and Marcomm Station. If a legacy installation surfaces, freeze both paths and reconcile its original journal before using this one.
- The production rejection test was submitted at 01:38:21 UTC, revision 1, for a fictional membership with an invalid destination. Expiry is 02:08:16 UTC. At the initial check the decision was pending, selection empty and execution unstarted. Confirm the rejection, enrolled actor, original manifest hash, audit event and zero attempts from readback. The owner makes the decision in Workday.
- Two existing GAM profiles share one installed OAuth client and an active Workspace super administrator identity. The directory token is limited to directory reads and the reporting token to audit and usage reads. Neither supplies the pilot grant. No write identity has been enrolled. Live directory reads found 76 users and 36 groups. Names and aliases identified no dedicated test pair. The candidate user is active, non-admin and has previously signed in. The candidate project group has two direct members. Both direct and derived membership checks were negative. These are operational resources pending San's explicit selection. Prefer a designated test user and a group with no sensitive data, access entitlements or broad distribution.
- No production Workday defect has been observed. Polling and its timer are off. The broker and producer remain independent of the staged executor.

## Prepared on Marcomm Station

The recommended host is Marcomm Station because it owns the broker and the available replay state. Its Docker administrators are within the trust boundary. The dedicated non-login Linux account `gamcp-executor` (UID/GID 48063) is scoped to the new pilot image. The [manual Compose project](../deploy/pilot/compose.yaml) has no default service, daemon or timer. The image's default operation is local inspection. It uses a read-only root filesystem and read-only trust and OAuth mounts.

The offline setup copied only executor credentials, the enrolled subject and the derived public receipt key into root-owned executor configuration. It pinned the SHA-256 fingerprint of the public key against the operator handoff. Configuration is mode 0440. The attempted-write journal is on its own persistent volume. The pilot has no password custody key. The four external Docker volumes are `gamcp-executor-trust`, `gamcp-executor-state`, `gamcp-executor-oauth` and `gamcp-executor-backup`. The [initializer](../deploy/pilot/prepare.py) is for empty volumes only. It requires the trusted broker configuration mounted read-only at `/broker`, the four fresh volumes at `/trust`, `/state`, `/oauth` and `/backup`, and the independently verified DER SubjectPublicKeyInfo digest in `EXPECTED_SPKI_SHA256`. Never reinitialize a live ledger.

The network-disabled inspection verified account identity, trust and the journal schema. The executor token and enrolled subject matched the broker. A temporary restore of the initial backup matched the empty ledger and passed SQLite integrity checks. The OAuth volume is empty. The 15 isolated tests included receipt verification, rejection of mismatched pilot inputs, simulated membership creation, replay, recovery and Node signature interoperability. A separate offline check accepted the synthetic two-scope profile and rejected missing or extra scopes and an incorrect account.

## Decisions and next steps

1. San rejects the labelled synthetic request. Verify readback before soliciting any real approval.
2. San identifies or explicitly designates the test pair. Recheck the user's stable ID, primary email, suspension and administrator flags, the group's ID, purpose and access implications, direct members and derived membership. The proposed change is one `member.create` for the selected primary email with role `MEMBER` and the stable group ID as parent. The pilot accepts no delivery override. User creation and password custody are outside this test.
3. Choose an existing delegated administrator with permission to read the tenant and manage the selected group's membership. Check applicable Google Admin role assignments, inherited roles and group restrictions. The currently observed super administrator is an alternative only with San's express authorization. Use a dedicated OAuth profile. The pilot uses Google's [membership scope](https://developers.google.com/workspace/admin/directory/reference/rest/v1/members/insert) and [customer read scope](https://developers.google.com/workspace/admin/directory/reference/rest/v1/customers/get). The general executor's broader scope policy remains in place for its separate use.
4. After explicit approval for the grant, install the approved desktop OAuth client JSON as `client_secrets.json` in the prepared private consent directory. Prefer a distinct desktop client if using the same administrator as the existing read profiles. GAM 7.56.00 selected the isolated configuration successfully. Use the following in a private terminal with the approved account. Keep codes and tokens in the operator session.

```sh
umask 077
export GAMCFGDIR="$HOME/.config/gamcp-production/membership-consent"
read -r -p 'Approved Google administrator email: ' PILOT_ACCOUNT
export PILOT_ACCOUNT
"$HOME/.local/opt/gam7/gam" oauth create admin "$PILOT_ACCOUNT" scopes "https://www.googleapis.com/auth/admin.directory.group.member,https://www.googleapis.com/auth/admin.directory.customer.readonly"
```

5. After consent, import the profile once and check read access. The importer requires the specified account and both approved scopes. Acceptable identity scopes are defined in the existing GAMCP client. Protect the source credential and remove the temporary copy after successful enrollment under the operator's credential policy.

```sh
docker run --rm --network none --read-only --user 0:0 \
  --security-opt no-new-privileges -e PILOT_ACCOUNT \
  -v "$GAMCFGDIR:/consent:ro" -v gamcp-executor-oauth:/oauth \
  --entrypoint /app/.venv/bin/python gamcp-membership-pilot:local /app/import_profile.py
docker compose -f deploy/pilot/compose.yaml run --rm executor preflight "${GROUP_ID:?set the verified group ID}"
```

6. Preflight performs only customer and membership GETs. Check granted scopes and role evidence separately. Only a controlled write can establish effective insert success. With San's chosen targets and consent, prepare one fresh native proposal via `prepare_directory_change`, then submit with `submit_directory_approval`. San reviews and approves the exact item in production Workday. Retain the original request UUID and digest. Verify signed approval and ensure it is the only eligible request.
7. **Only after San explicitly authorizes execution**, run the following once with values from the reviewed request. The manual runner uses the existing claim, receipt, start and replay protections. It refuses a returned claim for any different request, manifest, group, member, role or batch before start. An unrelated claim can remain reserved for up to 90 seconds. The general poll command is never a health check.

```sh
docker compose -f deploy/pilot/compose.yaml run --rm executor execute-approved-member \
  "${GROUP_ID:?}" "${MEMBER_EMAIL:?}" "${REQUEST_ID:?}" "${MANIFEST_SHA256:?}"
```

8. Read the exact request and member role back from Workday and Google. Compare the admin audit event and journal. Any subsequent removal requires a separate decision.

## Recovery

Stop execution before taking a consistent SQLite online backup of both the broker and executor journals into separately protected storage. Record their common cutoff. Verify integrity and restore into scratch volumes first. The initial local backup predates the pilot and cannot recover later writes. Keep one live executor ledger at `/var/lib/gamcp-admin/approvals.sqlite3` across any future SSHSIG and Workday executors. Reconcile any prior ledger and every possibly consumed UUID before permitting a restored process to run.

If a claim times out before start, confirm its state with the broker. If start or the provider call may have succeeded, inspect the attempt, journal, Google membership and Google admin audit event. Preserve an uncertain outcome until verified. Use [the reconciliation procedure](workday-operations.md#recovery) on the original attempt with a non-secret evidence ID. A lost result acknowledgment calls for resending only the journaled result. Never repeat the membership insert for an ambiguous outcome. Rebuild or restore protected trust independently and verify the broker key pin after recovery.
