# DEV-6625 Atlassian fork lock validation

## 1. Summary

Level P for the resolved image dependencies and the HTTP request-body limit, with targeted runtime compatibility checks. Ready with caveats. The MCP library upgrade (1.28.1 to 1.30.0) changes server behaviour, listed in section 2.

## 2. Affected endpoints

The Atlassian MCP uses the refreshed dependencies. Tool names and input schemas are unchanged. Confluence tools that convert Markdown use the converter's current import path.

Behaviour changes against `main`:

- **Request body limit.** `/mcp` (streamable HTTP) and the SSE message endpoint refuse bodies above 24 MiB with `413 Request body too large`, before the tool runs. `main` had no limit. An inline base64 attachment fits up to about 17.9 MiB of file; several attachments in one call share that budget. The library's own default is 4 MiB (about 3 MiB of file), which the server overrides. OAuth endpoints keep 4 MiB.
- **Declared attachment maximum not reached.** `ATTACHMENT_MAX_BYTES` stays 50 MiB per file, but an inline upload above about 17.9 MiB no longer reaches the tool. The pod (384 MiB in production, 320 MiB in dev) cannot hold 50 MiB safely with this library: the measured peak was 443 MiB.
- **Idle sessions.** A stateful session idle for 30 minutes expires; its next request gets 404 and the client must initialize again.
- **Session cap.** At most 10,000 concurrent stateful sessions; new ones are refused while the cap is reached.

## 3. Evidence per scenario

- The Linux Python 3.13 runtime export includes the WPAD extra and covers amd64 and arm64. pip-audit 2.10.1 inspected 107 package/version pins and found zero vulnerabilities without suppressions. The zero applies to Python 3.13, the image's version; older supported Pythons still resolve some vulnerable versions.
- Dependency installation from the frozen lock succeeded.
- 764 selected transport, schema, OAuth proxy, WPAD, and content conversion tests passed, with deprecation and mocked coroutine warnings. The CLI help command and Ruff checks passed.
- Regression tests post through the real HTTP app: a 10 MiB file reaches `confluence_upload_attachment` with all its bytes, a body above 24 MiB gets 413, and SSE follows the same limit.
- Real CLI server on streamable HTTP, stateless, against a local fake Confluence: files of 3.5, 5 and 17.5 MiB were uploaded completely; 18.5 MiB got 413. Without `-vv`, idle RSS was 123 MiB and the peaks were 145, 154 and 234 MiB.
- Memory per upload without the limit, same setup: about 6.3 MiB of peak RSS per MiB of file (35 MiB: 345 MiB; 50 MiB: 443 MiB). `main` peaked at 371 MiB for 50 MiB.

## 4. Bugs fixed

The refreshed filelock release resolved after coordinated developer package upgrades. The updated Markdown converter removes orjson from the runtime. The updated converter moved the Markdown-to-HTML function, and the server imports it at its current path. Before that source change, the regression was reproduced as an import failure during test collection.

The new MCP library's 4 MiB default refused inline attachments above about 3 MiB. The server now sets its own limit; the regression tests failed with 413 before the change.

## 5. Problems needing decision

None.

## 6. Pending

- Authenticated Atlassian operations against dev are pending the consumer deployment.
- The limit is per request: concurrent large uploads add up, and two at the maximum take about 350 MiB.
- The image starts the server with `-vv`. At that level the FastMCP debug log prints every tool argument, and a 5 MiB upload peaked at 438 MiB, on `main` as well. The limit does not protect the pod while the deployment keeps that flag; the fix is in `quintus-tec/mcp-servers`, `servers/atlassian/Dockerfile`.

## 7. Conclusion

The lock and affected local scenarios passed. The exercised Confluence conversions preserve their expected output. Caveats: the behaviour changes in section 2 and the debug log level in section 6.

## 8. Post-merge criteria

- [ ] Confirm the consumer image uses the reviewed fork commit, runs the dependency-audit job, and retains its tool schema and authenticated dev behavior.
