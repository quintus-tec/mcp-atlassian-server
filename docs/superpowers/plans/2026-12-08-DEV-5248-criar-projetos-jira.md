# Jira Cloud project tools Implementation Plan

**Execution:** inline — 5 tasks in 3 phases

**Goal:** Add a read-only project proposal and a single authorized Jira project creation call.

**Architecture:** Keep project validation and REST logic in ProjectsMixin. Bind tool context to the selected Cloud OAuth connector before resolving a client.

**Tech Stack:** Python, uv, FastMCP, Requests, atlassian-python-api and pytest.

**Spec:** [Reviewed specification](../specs/2026-12-08-DEV-5248-criar-projetos-jira-spec.md)

## Required resources

- `tool` `uv` through `uv --version` (phases 1–3).
- `registry` PyPI through `uv sync --frozen --all-extras --dev` (phase 1).

External: Atlassian Cloud test site, OAuth app with the scope set from the catalogue spec, authorized test user with Administer Jira and Browse users and groups, plus an active project lead. The report's §8 covers authorized sandbox validation after merge. Contract tests fake Jira only at its HTTP boundary.

## Global constraints

- Verify selected-site Cloud bearer authorization and the opt-in header before tool access. Include `write` and Jira toolset tags and reuse the write guard. Use the same three required arguments for preview and write.
- A preview returns the exact `{"text":"…"}` envelope. Validation errors on preview are MCP tool errors, never success-looking text. The create action uses the success/error contract in the spec.
- Use an authenticated HTTPS gateway derived from the cloud ID. Only use the verified site origin to build the response link. Keep project uniqueness with Jira, and hold the same confirmed key and name on replay.
- Keep existing write redirect and retry settings for unrelated tools. For project POST, retain authenticated request-local SSRF, proxy, timeout and token handling, apply zero retries at the HTTP adapter/dispatch boundary and disable POST redirects.

## Phase 1: Setup and request logic

### Task 1: Install the fork development environment

- [x] Run `timeout 300 uv sync --frozen --all-extras --dev`. Expect dependencies resolved from the existing lock.
- [x] Run `uv run mcp-atlassian --help` and confirm the upstream CLI entry point.

### Task 2: Build the Jira REST operation and read-only proposal

Files: `src/mcp_atlassian/jira/projects.py`, `src/mcp_atlassian/jira/client.py` if a request-local transport helper is required, and `tests/unit/jira/test_projects.py`.

Interfaces: `ProjectsMixin.project_creation_summary(name: str, project_key: str, lead_account_id: str) -> str`; `ProjectsMixin.create_project(name: str, project_key: str, lead_account_id: str) -> dict[str, bool | str]`.

- [x] Add `test_project_creation_summary_uses_selected_site_and_active_lead`, `test_create_project_posts_confirmed_payload_once` and `test_create_project_validates_before_post`. Assert selected-cloud `GET serverInfo`, `GET user?accountId=…`, missing/blank/inactive/mismatched lead or unsafe site origin causing zero POSTs, the exact business project body, and success link `https://example.atlassian.net/browse/EX`.
- [x] Run `uv run pytest -q tests/unit/jira/test_projects.py -k 'project_creation_summary or create_project'`. Expect failures on the new behavior.
- [x] Implement the two mixin methods. Use Jira Cloud REST v3, a shared project input validation path and the selected account's active user response. Normalize display input consistently and render it as plain confirmation text. Validate an HTTPS Jira Cloud site host and exact returned project key. Verify against Atlassian's Create project, Get user and Server info contracts linked from the spec.
- [x] Add `test_create_project_replay_and_failures_are_safe` for occupied key/name, racing calls, 401/403, 429, timeout, malformed 201, and 5xx with a single transport POST per invocation and no retry under `ATLASSIAN_RETRY_INCLUDE_WRITES=true`. Use the pinned retry implementation in `utils/http.py` and a session adapter mock or local controlled HTTP fixture. Check the client does not use a second key or set global retry state. Keep the fork's scope/expired distinction in sanitized messages.
- [x] Run the selected project and client tests in one invocation with `uv run pytest -q tests/unit/jira/test_projects.py tests/unit/jira/test_client_oauth.py`. Commit the REST implementation and tests.

## Phase 2: MCP registration

### Task 3: Register and authorize the action and its preview

Files: `src/mcp_atlassian/servers/jira.py`, `src/mcp_atlassian/servers/main.py`, `tests/unit/servers/test_jira_server.py`, `tests/unit/servers/test_main_server.py`, `docs/tools/jira-links-versions.mdx`.

Interfaces: `async def create_project(ctx: Context, name: str, project_key: str, lead_account_id: str)` and `async def create_project_summary(ctx: Context, name: str, project_key: str, lead_account_id: str)`; the Jira mount adds the `jira_` prefix.

- [x] Add tests `test_project_tools_require_explicit_cloud_oauth_context` and `test_project_preview_is_text_and_never_mutates`. Assert matching argument schemas, exact preview `text` shape, missing/mismatched selected account refusal, hidden project tools in non-opt-in discovery, legacy tools retained, direct-call enforcement, and write denial under global read-only mode.
- [x] Run `uv run pytest -q tests/unit/servers/test_jira_server.py tests/unit/servers/test_main_server.py -k 'project_tools or project_preview'`. Expect new assertions to fail before registration.
- [x] Register the tools using existing Jira descriptors and mounted server filters. Check the context from `get_http_request` and the existing middleware-owned authentication state, requiring a request bearer and Cloud ID before resolving the client and matching the resolved OAuth target. Reject requests that could fall back to global credentials, are Data Center, or use a different site. Keep the input and preview contract portable across the selected Agent Service client.
- [x] Run the same selected tests and run Ruff and mypy using pre-commit for changed Python files. Document the new tools, requests, errors, confirmation responsibilities and scope in the existing Jira tools reference. Commit the feature.
- [x] Verify the shared signed-in Jira Projetos connector at desktop and mobile sizes. Exercise OAuth initiation and the SSO relay. The live chat write depends on sandbox consent and is tracked in report §8.

## Phase 3: Validation and handoff

### Task 4: Validate the mounted tool contract

- [x] Boot the fork from the worktree with the existing streamable HTTP entry point. Check `GET /healthz`, MCP initialize/tools/list for ordinary and opt-in connection contexts, preview `tools/call` for no write, and creation `tools/call` against a test HTTP boundary for success, conflict and denial. Verify legacy Jira read and Confluence tools remain discoverable under their supported contexts.
- [x] Exercise the real connector and approval transport for regular chat and configured-agent bindings with a controlled Jira HTTP boundary while sandbox credentials are pending. Record the authorized live write in report §8.
- [x] Verify the shared connector in the signed-in browser and confirm the declined consent callback. The live regular-chat and configured-agent approval cards remain post-merge checks in report §8.

### Task 5: Record the immutable source ref

- [x] Push the implementation to this PR branch in the developer stage. Record the reviewed source SHA for the mcp-servers pin and the three-PR merge order. Ensure the SHA reaches fork main at deploy time, or repin to the verified merged SHA before deploying the wrapper.
- [x] Commit the validation report with selected suite, transport, test evidence and any external verification still pending. The fork CI runs the full suite.
