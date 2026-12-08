# DEV-5248 Jira Cloud project creation validation

## 1. Summary

**L3** covers selected-site OAuth authorization, tenant isolation, the Agent
Service contract and concurrent Jira writes. Verdict **ready with caveats**.
All 17 scenario groups below passed. The changed-file and related test
selection passed 520 tests across seven files. The fork CI runs the full suite.
Changed-file Ruff formatting and lint passed. The pinned mypy hook fails before
checking this change, as described in §6.

The immutable implementation is
[`39dd0ca59e1fbe83aa2e5f4d87bca948107ed758`](https://github.com/quintus-tec/mcp-atlassian-server/commit/39dd0ca59e1fbe83aa2e5f4d87bca948107ed758).
It descends from the deployed source pin `cd7b6c3e3a6ff08b8d9bb4b0e0e1b1f460e6ff1b`.
Code review found two high-priority issues in transport failure sanitization
and duplicate classification, plus a circuit-breaker failure contract gap.
All three findings were applied and revalidated. This validate run fixed
the Jira tool count expectation from 63 to 65. The selected-header gate now
lists both project tools with the full headers before it checks that omitting
one required header hides and denies them.

## 2. Affected endpoints

| Endpoint | Contract |
| --- | --- |
| `POST /mcp` initialize and tools/list | Existing transport initializes. Only opted-in, selected Jira Cloud OAuth requests discover the project tools. |
| `POST /mcp` tools/call | The two new operations use the selected bearer and cloud ID. The preview returns confirmation text. The write honors read-only mode. |
| Jira Cloud `GET /rest/api/3/serverInfo` and `GET /rest/api/3/user` | Resolve the canonical site and exact active lead via the selected cloud gateway. |
| Jira Cloud `POST /rest/api/3/project` | Submit the confirmed business-project payload once with redirects and transport replays disabled. |
| `GET /healthz` and legacy MCP discovery | Verify the existing health endpoint and Jira and Confluence tools after the change. |
| Shared connector initiation and SSO callback | Verify connector discovery, requested scopes and decline handling through the signed-in application. |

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
| 13 | Jira 307 with a private query value in a rejected Location on the validation GET and write POST | Validation reported that no project was submitted. The POST reported uncertain outcome with the instruction to check the same key and name. Neither path exposed the private value or redirected. |
| 14 | Duplicate-key HTTP 400 with a Portuguese profile | The POST requested an English validation response using Jira's documented headers, then returned conflict. The underlying session retained its original language. |
| 15 | WPAD setup failed before a write with a private query value in the configured PAC URL | The error was sanitized and the boundary recorded no POST. The PAC URL stayed redacted in the logs. |
| 16 | Circuit breaker opened before preview or between successful validation and the project POST | Both paths returned a safe temporary-refusal message. The circuit breaker prevented the affected GET or POST from reaching Jira. |
| 17 | Signed-in connector catalogue at 1280×800 and 390×844, OAuth initiation, and declined consent | The Jira Projetos card was visible. Initiation returned HTTP 200, then the SSO relay redirected with the expected scopes (HTTP 302). The denial callback redirected to the app (HTTP 302). |

`execute_request` is unavailable for the fork. The loopback health and MCP
smoke used the real server, HTTP client and router, plus the real Agent Service
toolkit and confirmation code. The selected pytest files were
`test_projects.py`, `test_client_oauth.py`, `test_jira_server.py`,
`test_main_server.py`, `test_mcp_protocol.py`, `test_dependencies.py` and
`test_proxy.py`. The mutation check failed 30 new behavior cases after
restoring the base implementation. The three ordinary-context tests passed by
design because they also protect existing tool discovery and deny unknown tools.
All six review regressions also failed on the pre-review implementation and
passed after the fixes. The build-equivalent wrapper checkout passed streamable
HTTP smoke and the Agent Service approval fixture with exactly one approved POST.

## 4. Bugs fixed

- The approval UI treats confirmation text as Markdown. The preview now emits
  a list with escaped dynamic text so Jira values cannot change the rendered
  card structure. The literal-punctuation regression test failed before this
  change and passed afterward.
- PAC supports its own proxy retry loop in addition to the urllib3 retry
  policy. The project POST disables both. The PAC regression exercised an
  initial proxy failure with a second proxy available.
- Review found that Requests invokes response hooks even when it will not
  follow a redirect. Both project paths now retain the redirect guard and
  sanitize errors before they reach MCP logging. WPAD setup failures and
  circuit-breaker refusals also return safe messages.
- Jira defaults to the user's or site's locale. The project POST asks Jira
  for an English validation response so duplicate errors are classified
  consistently. Other requests retain their language settings.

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
- The signed-in catalogue and OAuth decline were verified with browser
  evidence. The signed-in regular-chat and configured-agent approval cards
  and a real Jira Cloud write still require an authorized sandbox grant.
  The loopback MCP server and Agent Service confirmed the contract with a
  controlled Jira gateway.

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
[Server info](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-server-info/#api-rest-api-3-serverinfo-get),
[Special headers](https://developer.atlassian.com/cloud/jira/platform/rest/v3/intro/#special-headers).
