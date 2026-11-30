# 01 — Connectivity Evidence (Desktop vs QCA)

All timestamps local (UTC+08) unless marked Z/UTC. Captured 2026-11-17 00:50–01:20.

## Environment

- Qoder Desktop **0.5.11**, commit `643f372fe5e69c997ce9564ee882d5a7350296bd`,
  darwin/arm64, build 2026-11-13T11:54:06Z.
- Python 3.14.7, Node 24.4.1, git 2.39.5, uv 0.12.5.
- Market state at capture: **Mon 2026-11-16 12:17 ET**, US regular session open.

## A. Moomoo MCP — Desktop

### What is configured

`~/.qoder/settings.json`:

```json
"mcpServers": {
  "moomoo": {
    "url": "https://mcp.moomoo.com/mcp",
    "qoder_url": "https://mcp.qoder.com/api/v1/mcp/servers/mcp_srv_...",
    "type": "http"
  }
}
```

Desktop connector registry
(`~/Library/Application Support/com.qoder.app.stable/extensions/registry.v1.json`):

```json
{
  "kind": "connector",
  "id": "moomoo",
  "name": "moomoo OpenAPI",
  "version": "1.0.0",
  "installedAt": "2026-11-16T16:49:56.406Z",   // = 2026-11-17 00:49:56 +08
  "runtime": { "managedMcp": true, "configurationRequired": false }
}
"bindings": [{ "agentId": "agent:default", "enabled": true }]
```

**So: the connector is installed, enabled, and bound to the default agent.**

### Why tools were still invisible in this session

Agent runtime log (`~/.qoder/logs/runs/2026-11-16T23-30-32-814+08-00-ne1w5a-p31299/qodercli.log`):

```
2026-11-16T23:30:34.816+08:00 INFO [mcp-manager] user MCP config loaded count=0 connected=0 authRequired=0 failed=0
```

and repeatedly:

```
[MCP InstructionsDelta] Connected servers: 0, with instructions: (none)
```

Timeline explains it:

| Time | Event |
|---|---|
| 23:30:32 | Agent worker starts, loads MCP config → **0 servers** |
| 00:49:56 | `moomoo` connector installed + bound |
| 01:04 | This session runs inside the 23:30 worker |

**Cause: config was installed after the agent process started.** It is a
staleness problem, not a misconfiguration.

### Endpoint reachability and auth challenge

Unauthenticated MCP `initialize` probe:

```
POST https://mcp.moomoo.com/mcp
HTTP/2 401
date: Mon, 16 Nov 2026 17:13:58 GMT
server: fgw_web_conn/1.2.0
www-authenticate: Bearer resource_metadata="https://mcp.moomoo.com/.well-known/oauth-protected-resource"

{"error":"invalid_token","error_description":"missing Bearer token",
 "authorization_url":"https://webapi.moomoo.com/oauth2/authorize/confirm",
 "refresh_token_url":"https://webapi.moomoo.com/oauth2/token",
 "resource_metadata_url":"https://mcp.moomoo.com/.well-known/oauth-protected-resource"}
```

DNS/TLS: `remote_ip=101.33.100.129`, TLS handshake 59 ms, total 76 ms.

**Interpretation:** the server is up and speaks MCP over streamable HTTP. It
requires an OAuth 2.0 Bearer token issued through moomoo's consent page. Nothing
is wrong with the network path. The missing piece is the OAuth consent.

### Evidence from this session

| Check | Command | Result |
|---|---|---|
| Tool discovery | `mcp_list(keyword="moomoo")` | `{"tools":[],"total":0}` |
| Process MCP load | grep of agent log | `count=0 connected=0` |
| Endpoint probe | `curl POST initialize` | HTTP 401 + OAuth metadata |
| Local OpenD gateway | `lsof -iTCP:11111` | nothing listening (no fallback gateway) |
| Token env var | `printenv MOOMOO_MCP_TOKEN` | not set |

## B. QCA (Qoder Cloud Agent) — separate runtime

### What exists

`~/Library/Application Support/com.qoder.app.stable/qoder-data.v1.json` lists
exactly one runtime:

```json
{
  "id": "runtime:qoder",
  "provider": "qoder",
  "name": "Built-in local CLI",
  "kind": "builtin",
  "placement": "local",
  "enabled": true,
  "status": "ready"
}
```

`runtimeRegistrations` contains only that local runtime. **No Cloud Agent
runtime is registered, enabled, or authenticated.**

Desktop internals expose the capability (`experimentalCloudAgent`,
`cloudAgentCreate/List/SetEnabled`, `cloudConfigurationListResources`) and the
SDK enforces `requires PAT authentication via accessToken()`. So the feature
exists in the build but is not provisioned on this machine.

### Evidence

| Check | Result |
|---|---|
| Runtime registry | only `runtime:qoder` (local, builtin) |
| Cloud environment registered | none (`cloudEnvironmentId: null`) |
| `$QCA_PAT` | not set |
| Agent runs from cloud | none observed (`placement: local`) |

**Conclusion:** Desktop works; QCA does not exist yet in this workspace. These
must be verified separately, as they are separate control planes.

## C. Moomoo skills and QCA plugin

- **Moomoo skills:** none installed. The plugin manifest
  (`~/.qoder/plugins/installed_plugins_v2.json`) contains only Qoder Context,
  Memory, Presentations, Excel, and Word. There is no official Moomoo skill
  package on this machine, so there is no skill-provided tooling or prompts.
  We created our own minimal, documented skill instead:
  `skills/moomoo-preflight/SKILL.md`.
- **QCA plugin:** none installed. Cloud Agent support is built into the Desktop
  binary/SDK (`experimentalCloudAgent`, `cloudAgent*` IPC endpoints), not a
  separately installable plugin. It requires PAT authentication and a cloud
  environment, neither of which exists here.

## D. What "verified" will look like

- Desktop: a fresh chat exposes `mcp__moomoo__*` tools, and a quote call returns
  a timestamp within the last 60 s during RTH.
- QCA: a cloud-run job returns a run id + audit line that did **not** originate
  from this laptop's process tree.

Until both are true, market data and account facts remain UNVERIFIED, and
`trading_enabled` stays `false`.
