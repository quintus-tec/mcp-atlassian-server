# DEV-5248 Jira Cloud project creation validation

## 1. Summary

**L3** covers selected-site OAuth authorization, tenant isolation, the Agent
Service contract and concurrent Jira writes. Verdict **ready with caveats**.
All 12 controlled scenarios below passed. The changed-file and related test
selection passed 514 tests across seven files. The fork CI runs the full suite.
Changed-file Ruff formatting and lint passed. The pinned mypy hook fails before
checking this change, as described in §6.

The immutable implementation is
[`abe4092e4425213db7f8b198c857c9d635620aa4`](https://github.com/quintus-tec/mcp-atlassian-server/commit/abe4092e4425213db7f8b198c857c9d635620aa4).
It descends from the deployed source pin `cd7b6c3e3a6ff08b8d9bb4b0e0e1b1f460e6ff1b`.

## 2. Affected endpoints

| Endpoint | Contract |
| --- | --- |
| `POST /mcp` initialize and tools/list | Existing transport initializes. Only opted-in, selected Jira Cloud OAuth requests discover the project tools. |
| `POST /mcp` tools/call | The two new operations use the selected bearer and cloud ID. The preview returns confirmation text. The write honors read-only mode. |
| Jira Cloud `GET /rest/api/3/serverInfo` and `GET /rest/api/3/user` | Resolve the canonical site and exact active lead via the selected cloud gateway. |
| Jira Cloud `POST /rest/api/3/project` | Submit the confirmed business-project payload once with redirects and transport replays disabled. |
| `GET /healthz` and legacy MCP discovery | Verify the existing health endpoint and Jira and Confluence tools after the change. |

## 3. Evidence per scenario

The fork served real streamable HTTP on loopback. The simulated Jira gateway
intercepted Requests only at the urllib3 HTTP boundary. All site names, user
names and project values shown below belong to that fixture.

| # | Request and scenario | Observed result |
| --- | --- | --- |
| 1 | `GET /healthz`, then MCP initialize | HTTP 200 and `{"status":"ok"}`. MCP returned server identity and protocol version. |
| 2 | MCP tools/list with and without the marker, bearer or Cloud ID | Only the selected opt-in context returned both new tools. Legacy Jira and Confluence tools stayed visible when configured. |
| 3 | MCP tools/call by name without selected credentials, with mismatched resolved site, or in read-only mode | Denied calls before any Jira write. Read-only mode still allowed preview. |
| 4 | Preview `Project Contract`, `PC`, active fixture lead | `structuredContent` held exactly one `text` field with the site, name, key, lead and template. Requests reached only the selected fixture cloud. The boundary recorded zero POSTs. |
| 5 | Preview with an inactive lead or with Markdown punctuation in the name and lead | Inactive lead returned an MCP error. Markdown punctuation remained literal in the card text and the transmitted mutation fields were unchanged. |
| 6 | Create with blank name, invalid key, missing or mismatched lead, or unsafe site origin | Validation failed and the HTTP boundary recorded zero POSTs. |
| 7 | Create `Project Contract`, `PC`, active fixture lead | One JSON POST sent `name`, `key`, `leadAccountId`, `projectTypeKey=business` and the business project-management template. Jira 201 returned `PC` and `https://fixture.atlassian.net/browse/PC`. |
| 8 | Duplicate key, duplicate name and two parallel calls with the same fields | Each invocation attempted at most one write. Jira kept the first result and returned a conflict to the replay. No alternative name or key was generated. |
| 9 | Jira 401 expired, 401 missing scope, 403 permission denied or 429 rate limited | Each write attempted once. Stable error codes and sanitized messages distinguished expired authorization, missing scope, permission denial and rate limit. |
| 10 | Timeout, 307, 503, 201 missing key, and 201 wrong key | At most one transport POST per invocation with write retries enabled globally. Every result was `outcome_unknown` and asked the user to check the same key and name before retrying. |
| 11 | WPAD first proxy refused a single-attempt project POST | The configured first proxy was used once. Existing ordinary requests retained WPAD failover. |
| 12 | Agent Service connector toolkit, approval round trip and configured-agent binding | Hydration used the selected grant's cloud ID. The connector showed the approval text, retained the same arguments, refused a rejected or consumed approval and blocked an action-only binding. The boundary recorded exactly one approved POST and returned a project URL. |

`execute_request` is unavailable for the fork. The loopback health and MCP
smoke used the real server, HTTP client and router, plus the real Agent Service
toolkit and confirmation code. The selected pytest files were
`test_projects.py`, `test_client_oauth.py`, `test_jira_server.py`,
`test_main_server.py`, `test_mcp_protocol.py`, `test_dependencies.py` and
`test_proxy.py`. The mutation check failed 30 new behavior cases after
restoring the base implementation. The three ordinary-context tests passed by
design because they also protect existing tool discovery and deny unknown tools.

## 4. Bugs fixed

- The approval UI treats confirmation text as Markdown. The preview now emits
  a list with escaped dynamic text so Jira values cannot change the rendered
  card structure. The literal-punctuation regression test failed before this
  change and passed afterward.
- PAC supports its own proxy retry loop in addition to the urllib3 retry
  policy. The project POST disables both. The PAC regression exercised an
  initial proxy failure with a second proxy available.

## 5. Problems needing decision

None. The existing pinned mypy failure has no bearing on the scoped release.

## 6. Pending

- The pinned mypy 1.8 hook stops on a Python 3.12 type alias in
  `deprecated/classic.py` while the repo targets Python 3.10. The same failure
  reproduced when the hook checked untouched `jira/users.py`. Other pinned
  changed-file checks passed.
- The existing protocol suite reported a Starlette `TestClient` deprecation
  warning for its httpx dependency. The new mounted scenarios ran without
  service warnings or errors outside expected denials.
- The signed-in live chat card for this connector and a real Jira Cloud write
  require an authorized sandbox OAuth grant. The loopback MCP server and Agent
  Service confirmed the contract with a controlled Jira gateway. There is no
  feature screenshot from the live browser.

## 7. Conclusion

The selected Cloud site resolves the lead before writing and returns the key
and verified link. The tested transport and Agent Service paths showed no
extra Jira writes. The controlled gateway covered all new tool behaviors.

## 8. Post-merge criteria

Merge the [fork](https://github.com/quintus-tec/mcp-atlassian-server/pull/4)
first, then the [Atlassian image](https://github.com/quintus-tec/mcp-servers/pull/63)
and the [catalogue](https://github.com/quintus-tec/llm-chat-service/pull/1436).
The wrapper pin must be reachable from fork main. If the fork merge rewrites
its commits, pin the reviewed merged SHA before merging the wrapper.

With the approved Jira sandbox OAuth app and an authorized administrator,
consent to the documented scopes and use an active lead. Check the selected
site, project name, key, lead and template in both browser chat variants.
Approve the new project and verify the returned link opens the exact key.
Repeat the approved key or name once to verify Jira returns a conflict without
adding a second project.

Atlassian contract references.
[Create project](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-projects/#api-rest-api-3-project-post),
[Get user](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-users/#api-rest-api-3-user-get),
[Server info](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-server-info/#api-rest-api-3-serverinfo-get).
