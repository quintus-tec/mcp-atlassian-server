# DEV-6625 Atlassian fork lock validation

## 1. Summary

Level P for verification of the resolved image dependencies, with targeted runtime compatibility checks. Ready with caveats. The runtime inventory passed, and the converter, transport, schema, OAuth proxy, and WPAD-related tests passed.

## 2. Affected endpoints

The Atlassian MCP uses the refreshed dependencies. Confluence tools that convert Markdown use the converter's current import path. The existing config and tool interfaces are preserved.

## 3. Evidence per scenario

- The Linux Python 3.13 runtime export includes the WPAD extra and covers amd64 and arm64. pip-audit 2.10.1 inspected 107 package/version pins and found zero vulnerabilities without suppressions.
- Dependency installation from the frozen lock succeeded.
- 764 selected transport, schema, OAuth proxy, WPAD, and content conversion tests passed, with deprecation and mocked coroutine warnings. The CLI help command and Ruff checks passed.

## 4. Bugs fixed

The refreshed filelock release resolved after coordinated developer package upgrades. The updated Markdown converter removes orjson from the runtime. The updated converter moved the Markdown-to-HTML function, and the server imports it at its current path. Before that source change, the regression was reproduced as an import failure during test collection.

## 5. Problems needing decision

None.

## 6. Pending

Authenticated Atlassian operations against dev are pending the consumer deployment.

## 7. Conclusion

The lock and affected local scenarios passed. The exercised Confluence conversions preserve their expected output.

## 8. Post-merge criteria

- [ ] Confirm the consumer image uses the reviewed fork commit, runs the dependency-audit job, and retains its tool schema and authenticated dev behavior.
