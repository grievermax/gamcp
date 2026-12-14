# Ghufran GAMCP

GAMCP runs on Marcomm Station. It provides Google Workspace inventory, directory detail and relationship lookups, troubleshooting reports, and single-change directory proposals. The original GAM inventory tools return up to 100 rows with a `truncated` flag.

## Connect

The [directory batch executor](docs/executor-activation.md) is opt-in. A single-operator HTTP connector can expose `execute_directory_batch` alongside the reader tools. Its operator can execute an approved selection, even if the connector name still says “Read”. Local GAMCP stdio does not expose this tool.

- **Codex on Marcomm Station** uses the `ghufran-gamcp` stdio registration under `mdgadmin`.
- **ChatGPT web** requires a custom MCP server connection. In ChatGPT Plugins, select **Add custom MCP server**, enter the HTTPS MCP URL below, and choose **OAuth** with **Dynamic Client Registration (DCR)**. Connect with the account allowed by Cloudflare Access, then select the connected plugin in a new chat. [ChatGPT connection guide](https://developers.openai.com/api/docs/guides/custom-mcp-server)
- **Remote MCP clients** use Streamable HTTP at `https://gamcp.darulghufran.org/mcp` and sign in through Cloudflare Managed OAuth.

## Operate on Marcomm Station

GAM7 is installed under `/home/mdgadmin/.local/opt/gam7`. Directory read credentials are stored under `/home/mdgadmin/.config/gam7-ghufran`. The separate report profile uses `/home/mdgadmin/.config/gam7-ghufran-reports`. The deployment environment and Cloudflare Tunnel credentials are stored under `/home/mdgadmin/.config/gamcp`.

From this checkout, use these commands to check the containers and the audit log.

```sh
docker compose --env-file /home/mdgadmin/.config/gamcp/deployment.env ps
docker compose --env-file /home/mdgadmin/.config/gamcp/deployment.env logs gamcp
```

The connector uses an outbound Cloudflare Tunnel. Both `cloudflared` and the MCP application validate the Access assertion. The application checks the audience, issuer, token expiry, signature, and allowed email before routing the request to MCP.

## Reports and approval

For production onboarding, use the [ChatGPT and Workday guide](docs/chatgpt-onboarding.md). The SSH signature procedure below is the independent legacy path.

Authorize the report profile with the Google Reports API audit and usage read-only scopes. Restart GAMCP and refresh tools in ChatGPT after consent. Audit and usage tools use Google's page tokens and preserve delayed-data warnings. [Workspace Reports API scopes](https://developers.google.com/workspace/admin/reports/auth)

The MCP server can prepare one expiring proposal for a user, group, membership, email alias, organizational unit, domain, or domain alias. The proposal contains the target, operation, and exact requested fields. Review the `approval_json` returned by the tool with `gamcp-admin proposal.json`. Save the JSON exactly as returned, including the final newline.

The approver signs the reviewed proposal on their own machine using an SSH signing key. The private key stays with the approver.

```sh
ssh-keygen -Y sign -f /path/to/approval-key -n ghufran-gamcp-directory proposal.json
```

The separate administrator executor uses credentials and an audit database under `/var/lib/gamcp-admin`. Deploy it under a dedicated Linux account, with a root-owned `/etc/gamcp-admin/allowed_signers` containing the approver's public key. The write OAuth profile at `/var/lib/gamcp-admin/gam` needs Directory user, group, organizational-unit, and domain scopes, plus customer read-only for tenant verification. Run `gamcp-admin proposal.json --signature proposal.json.sig` as the executor account. It verifies the signature and tenant and consumes each proposal once. A result requiring verification is recorded as `check_google` in the audit database. New user passwords are entered in the executor terminal.

## Local development

Use `uv sync --locked` to install the dependencies. Set `GAM_EXECUTABLE_PATH` and `GAM_CFG_DIR` to the local GAM executable and its read-only OAuth profile, then run `uv run gamcp` for stdio.

Based on [GAMCP](https://github.com/ktibbs9417/gamcp), which uses [GAM7](https://github.com/GAM-team/GAM). See the [MIT license](./LICENSE).

## Workday approvals

New production requests use [Approval Hub v2](docs/approval-hub-v2.md). In [Workday](https://ihsan-dash.buildsyour.app/#approvals/workflows/v2/), **Approve only** saves the decision. **Approve & Execute** or a later **Execute** explicitly authorizes the restricted host executor for the exact eligible selection. Dispatch uses an authenticated push. Polling stays off. Existing v1 records stay on v1. See the [architecture](architecture.md), [operator runbook](docs/workday-operations.md), and [agent guidance](AGENTS.md).
