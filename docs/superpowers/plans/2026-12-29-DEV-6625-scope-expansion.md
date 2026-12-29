# DEV-6625 Atlassian fork lock remediation

**Execution:** inline

## Phase 1: Refresh and verify the deployable lock

### Task 1: Resolve vulnerable runtime dependencies

- [x] Update vulnerable pins and coupled packages within the existing FastMCP and MCP ranges.
- [x] Use the maintained Markdown converter release that no longer depends on orjson and adapt to the relocated function.
- [x] Audit the Linux Python 3.13 runtime inventory with WPAD enabled. Check Confluence rendering, MCP transport, auth integration and proxy behavior.
