# Production onboarding from ChatGPT

Use **Ghufran Workspace GAM (Read)** in a private chat. The production producer submits new requests to [Workday's registered workflows queue](https://ihsan-dash.buildsyour.app/#approvals/workflows/v2/) through Approval Hub v2. Provide the person's name split, internal primary address, OU and intended groups. No special prompt or extra execution instruction in chat is required.

The enrolled operator reviews the exact selection in Workday. Each selected membership for a new account requires its creation to be selected too.

| Workday control | Effect |
|---|---|
| **Approve only** | Saves the decision. The request waits without dispatch. |
| **Approve & Execute** | Saves approval and explicitly authorizes the host to execute the selected eligible items in one action. |
| **Execute** | Separately authorizes the exact previously approved selection while it remains eligible and unexpired. |

The broker sends one authenticated push after execution authorization. A queued authorization does not prove success. Never poll for readiness, invoke a second executor or repeat an ambiguous write. The [production record](workday-production-status.md) describes the rollout. The [integration guide](https://ihsan-dash.buildsyour.app/approval-integrations) covers registration for other workflows.

## Prepare one person

Use scoped read-only diagnostics and preflight with existing access. Check current and recently deleted accounts, addresses and aliases. Resolve each group to its canonical address and stable Google ID. Check direct and inherited access, flag uncertainties and explain any delivery implications. Present the exact plan privately and obtain explicit submission authorization.

For a new internal account, prepare one root-OU creation and up to three ordinary additions to distinct groups. For an existing active internal non-admin account, verify its stable ID and prepare only one to three outstanding memberships for the same person. Resolve any uncertain earlier attempts first. Never repeat an account creation to finish memberships.

## Submission contract

1. Start the 30-minute window when the reviewer is ready. Use the same authenticated connector for preparation and submission. Call `prepare_directory_change` once per item.

| Item | Resource | Operation | Parent | Exact values |
|---|---|---|---|---|
| New account, first if needed | `user` | `create` | Omit | `primaryEmail`, `givenName`, `familyName`, `orgUnitPath` set to `/` |
| Each direct addition | `member` | `create` | Distinct stable group ID | `email` equal to the primary address and `role` set to `MEMBER`. Keep default delivery. |

2. Call `submit_directory_approval` once with a fresh request UUID, a short reason and ordered items. Include group names and canonical addresses in the reason. Preserve each `approval_json` string exactly, including its final newline. Use `depends_on: []` for account creation and existing-account memberships. For a new account, use `depends_on: ["<creation proposal UUID>"]` on each membership. Keep inputs private. After a timeout, read the original request with `get_directory_approval(request_id)` before considering an identical retry.
3. Return the private link `https://ihsan-dash.buildsyour.app/#approvals/workflows/v2/<request UUID>`, earliest expiry, request UUID, manifest SHA-256 and ordered item IDs. Verify the review and selection before choosing a Workday control. If execution is unavailable, check eligibility, dependencies, expiry and any existing authorization. Never reroute the request.
4. After a reported outcome, check the original request, audit trail and Google Directory readback. Verify the stable account ID, primary address, OU, privileges and intended direct and inherited access. Complete and verify one person before submitting the next. Stop on a mismatch, expiry, duplicate, failure or uncertain result. [Reconcile by original request or attempt ID](approval-hub-v2.md#recovery-and-rollback).
5. For a successful creation, the named custodian collects the initial password once via [private browser pickup](pickup-link.md) or an unrecorded private terminal within 24 hours of reservation. Verify the recipient's identity before in-person delivery. Report pickup and confirmed handoff separately through the authorized v2 reporting path. Password change at first sign-in is required. Keep passwords out of proposals, logs and chat.

## Existing v1 records

Keep existing v1 records on their original route. Use authorized v1 access for historical readback. The legacy `execute_directory_batch` tool requires separate manual authorization and cannot act on a v2 request. A prior grant never authorizes new work.
