# Create Jira Cloud projects through the deployed Atlassian MCP

## Acceptance criteria

- [ ] The deployed Atlassian server fork adds one creation tool and one read-only preview to the existing Jira namespace. Existing Jira and Confluence tools, transport, auth middleware, health probe and deployment routing retain their contracts.
- [ ] Listing and invocation of the two new tools require the opt-in marker and a selected-cloud OAuth context. The direct-call check must reject missing request identity before client resolution so a configured global client cannot substitute for the selected account. Creation also honors the upstream write guard. Missing opt-in, Cloud ID, bearer or insufficient permissions prevent creation. Existing PAT and Data Center tools retain their behavior.
- [ ] The preview requires a nonblank name, a Jira key matching `^[A-Z][A-Z0-9]{1,9}$` and an active lead resolved by exact account ID in the selected Jira site. No write occurs during preview. Caller-supplied URLs and guessed identities are rejected as inputs. Preview names the site and agreed values.
- [ ] The action repeats server-side validation, obtains a verified HTTPS Jira Cloud site origin from that site's REST v3 `serverInfo.baseUrl` before mutation, then submits at most one `POST /rest/api/3/project` per invocation. It sends the confirmed values as `name`, `key`, `leadAccountId`, and sets `projectTypeKey=business` and `projectTemplateKey=com.atlassian.jira-core-project-templates:jira-core-simplified-project-management`. The browser link is `<verified origin>/browse/<returned key>`; the returned key must match the submitted key.
- [ ] Jira's uniqueness rules prevent duplicates for retries and concurrent calls using the same key or name. Preserve the same name and key through any replay. Jira's duplicate response is a conflict. Transport timeout, ambiguous upstream response, or missing/mismatched success key yields an unknown-outcome error directing the user to check the same key and name first. No automatic retry of POST and no alternative key or name generated. No existing project is claimed as created.
- [ ] Contract tests cover 201, conflicts, lost response, malformed success, invalid fields or lead, unauthorized, rate limit, tenant/link validation, preview read-only and tools/list registration. The selected suite and changed-file lint pass.

## Architecture

The raw MCP action is `jira_create_project(name, project_key, lead_account_id)`. Its read-only preview is `jira_create_project_summary` with the same required arguments. The connector uses `jira_get_user_profile` to resolve a Jira account from an email or ID. If the name is ambiguous, ask for the email or exact Jira identity. The preview resolves the active account's display name, shows the chosen site, project name, key, lead and default template, and returns the existing confirmation-text payload `{text: string}` on success and an MCP tool error on failure. Jira creation returns `{success: true, key, url}` or `{success: false, error, message}`. Errors are `invalid_input`, `unauthorized`, `conflict`, `rate_limited`, or `outcome_unknown`. The selected connection supplies the bearer token and cloud ID. The explicit integration marker is `X-Quintus-Jira-Project-Creation: 1`; it expresses opt-in, while Jira enforces access.

Extend the deployed `quintus-tec/mcp-atlassian-server` fork on its default branch at the existing [cd7b6c3 pin](https://github.com/quintus-tec/mcp-atlassian-server/tree/cd7b6c3e3a6ff08b8d9bb4b0e0e1b1f460e6ff1b). Register the tools in `src/mcp_atlassian/servers/jira.py` and keep project REST handling with `ProjectsMixin` in `src/mcp_atlassian/jira/projects.py`. Use `get_jira_fetcher`, `check_write_access` and the authenticated client session. Verify configured mutation retries at the transport boundary and prevent them for this POST without changing retry policy for other tools. Authority for Jira uniqueness and request fields resides with Jira. Keep all credentials scoped to the incoming request. Map failures to stable error categories and short messages the agent can relay in the chat language and avoid raw upstream bodies, auth values and email leakage. Scope and consent are managed by the connector. Approval capture belongs to agent-service.

References: [Create project](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-projects/#api-rest-api-3-project-post), [project key and name validation](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-project-key-and-name-validation/), [server info](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-server-info/).

## UI impact

- `/chat/:chatId` and `/chat/a/:assistantId/:chatId` (indirect). The existing confirmation card shows project details. The chat returns the key and link or the cause of failure.

Visual reference: the existing per-call approval card used by Quintus Apps publish and rollback.

## Decisions to confirm

- Assumption. Unspecified type uses the Jira Cloud business project-management template because the ticket asks for a project with no type choice. An explicit different type needs a subsequent product decision.
- Assumption. A pre-existing name or key is a conflict, including after an uncertain outcome. This avoids falsely attributing an existing project to the current request.

## Inherited security debt

- The inherited `jira_get_user_profile` exception path in `src/mcp_atlassian/servers/jira.py` can log the supplied lookup identifier. The new preview and action log only safe categories. Existing profile logging should be sanitized in a focused follow-up.

## Spec review

Fresh-subagent review on 2026-12-08. Applied deployed fork ownership, the exact preview envelope, safe failure behavior, and selected-account checks before client resolution. The service marker gates discovery and tool invocation by connector context. The client captures approval and Jira authorizes the mutation.
