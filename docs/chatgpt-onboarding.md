# Production onboarding from ChatGPT

Use **Ghufran Workspace GAM (Read)** in a private chat. Its production tools can prepare a directory change, submit it to Workday and read back the decision and audit trail. The owner decides in Workday. A separately authorized operator runs the [manual executor on Marcomm Station](workday-production-status.md#controlled-execution-and-handoff). Approval alone leaves the request waiting. Keep polling and its timer off.

## Existing connector with batch execution enabled

When the connector lists `execute_directory_batch`, the operator can authorize the exact Workday selection in one call. Follow the [batch procedure](executor-activation.md). Show the user all selected changes and get separate host authorization before invoking the tool. Keep the manual runner off during a batch. The full-approval requirement below applies to the manual runner. For a batch use the complete Workday-selected subset, including dependencies. Stop on any interruption and reconcile the original request.

## Membership-only recovery

Read-only diagnostics and preflight using existing access need no extra permission. If the account already exists, reconcile any uncertain attempts and check the exact primary address, stable user ID, active non-admin status and direct and inherited group access. With permission to submit, prepare a fresh membership-only request for one person. Include only one to three outstanding distinct stable group IDs with `member.create`, the same internal primary email, ordinary `MEMBER` role, default delivery and empty dependencies. Omit user creation. Review this new request in Workday and obtain separate host authorization for the selected batch. Use the batch tool for this recovery. Never reuse the original creation or a stale membership proposal.

## Prompt for the next request

Provide the person's exact name split, primary address, OU and desired group addresses privately. Paste the following with that information.

> Use Ghufran Workspace GAM (Read) to prepare one production Workday onboarding request. Check address conflicts, group IDs, aliases and nested access. Show the exact account, direct memberships and inherited access for my review. Flag anything you cannot verify. Wait for my confirmation before submitting. Use one account first and attach up to three ordinary group additions, each dependent on the creation. Keep default delivery. Exclude any already completed account. Give me the production review link, expiry, request UUID, manifest SHA-256 and ordered item IDs. After my Workday decision, read the original request back. Keep execution and password pickup with the authorized host operator. Never put a password in the request or chat.

## Submission contract

1. Use one person per request. Verify current addresses and aliases, including groups, and have the operator check recently deleted accounts if unavailable in ChatGPT. Resolve each requested group address or alias to its canonical address and stable Google ID. Confirm any indirect access and delivery implications. The runner stops if the person already belongs to the group directly or indirectly.
2. Start the 30-minute window only when the owner and operator are ready. Use the same authenticated connector for preparation and submission. Call `prepare_directory_change` once per item. Only the following onboarding forms are supported by the deployed manual runner.

| Order | Resource | Operation | Parent | Exact values |
|---|---|---|---|---|
| First | `user` | `create` | Omit | `primaryEmail`, `givenName`, `familyName`, `orgUnitPath` set to `/` |
| Next, zero to three times | `member` | `create` | Distinct stable group ID | `email` equal to the primary address and `role` set to `MEMBER` |

3. Call `submit_directory_approval` once with a fresh request UUID, a short reason and ordered items. Include the requested group names and canonical addresses in the reason so the reviewer can match them to IDs. Keep each returned `approval_json` string unchanged including its final newline. Use `depends_on: []` for the user and `depends_on: ["<creation proposal UUID>"]` for each membership. Keep the original request UUID and inputs private. After any timeout call `get_directory_approval` with that UUID before considering an identical retry.
4. Return the link `https://ihsan-dash.buildsyour.app/#approvals/workflows/<request UUID>` and the earliest expiry. Review the full set in production Workday. Partial approval cannot run on this executor. Recheck the request digest, item IDs, selection and status. The host operator can look up the original by UUID. Never send credentials or a password to the operator through chat.
5. Verify the exact request before execution. After separate execution authorization the host operator runs the approved items in order. Complete and verify one person's request before submitting the next. Check Google readback, the Workday outcome and the audit trail. Stop on a mismatch, expiry, duplicate, failed or uncertain result. Reconcile by original ID. If creation succeeded, never submit that creation again to finish memberships.
6. The named custodian picks up the initial password once using [private browser pickup](pickup-link.md) or an unrecorded private terminal within 24 hours of reservation, then verifies the recipient's identity and delivers it in person. Report pickup and confirmed delivery separately. The final audit event confirms handoff. Password change at first sign-in is required.

For current evidence and recovery see [production status](workday-production-status.md). A successful creation does not establish group insert permission. Check the first authorized addition independently.
