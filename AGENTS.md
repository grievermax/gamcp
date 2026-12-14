# Working on Ghufran GAMCP

GAMCP runs the read-oriented Google Workspace MCP server and prepares canonical directory change proposals. The optional Workday integration has separate broker, producer and executor entry points. Start with [the architecture](architecture.md) and [the operator runbook](docs/workday-operations.md).

- For production onboarding follow the [ChatGPT guide](docs/chatgpt-onboarding.md) and [current deployment record](docs/workday-production-status.md). Use a fresh request for one person at a time. A Workday decision and authorization for host execution are separate. Never use polling to check readiness.
- Perform scoped read-only diagnostics and preflight checks with existing access without asking for additional permission. This includes Directory and audit reads, status, non-secret journal lookups, and executor `inspect` and `preflight`. Never claim, submit, start, report, reconcile, change credentials or configuration, or consume a password as a diagnostic. Keep explicit authorization for writes.
- Make GAMCP changes in this repository. Treat the two Workday handoff documents as interface specifications. The owner coordinates changes to either Workday Site with its agent.
- Preserve the exact native proposal bytes, UUID and 30-minute validity limit. Keep the legacy SSHSIG CLI and the Workday receipt verifier independently authenticated and share the executor's native UUID ledger across both.
- Derive review fields and provider calls from the same validated native artifact. Changes to an executable field require a matching review projection and regression case.
- Maintain separate BFF, producer and executor identities. A service-side claim only reserves an item. A confirmed start plus local durable reservation and a verified receipt precede each external write.
- Reconcile ambiguous outcomes by request or attempt ID. Test with an injected provider and temporary databases. Google writes, production changes, credential changes and Site deployments are separate operator actions.
- Keep plaintext temporary passwords within the privileged executor and the authenticated custodian's unrecorded terminal. Use synthetic data in tests.

Run the suite from the repository root with Node and Python available:

```sh
uv sync --locked
uv run --locked python -m unittest discover -s tests -v
```

The independent HMAC/Ed25519 interoperability test uses Node's standard library and reports a skip if Node is absent.
