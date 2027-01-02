# DEV-905 validation — Jira search total

## 1. Summary

- Level: L3 — cross-service contract (agents read the output of `jira_search`).
- Scope: Cloud search results report `total: null` and `total_disponivel: false`; Server/DC keeps
  Jira's total with `total_disponivel: true`; `jira_search` explains paginated scans. All tools that
  serialize a search result (board, sprint, project, epic issues) carry the same two fields.
- Code review: see the subsection below.
- Scenarios: 6/6 passed in process; the live Cloud scan did not run (§6).
- Verdict: `ready with caveats`.
- Assumption: total is reported as unavailable rather than estimated — Atlassian's approximate count
  needs a second request and is not exact, and the ticket asks for a trustworthy total.

### Code review

General review, 2 `low` findings, both applied:

- An empty or invalid API payload kept the default `total=0` and was published as a real count; the
  default is now `None`.
- The real-API test docstring still said Cloud returns `total = -1`.

## 2. Affected endpoints

- `jira_search` (direct): Cloud branch no longer sets a total; description changed.
- `jira_get_project_issues`, board, sprint and epic issue tools (indirect): same result model.

## 3. Evidence per scenario

| Scenario and expected result | Request | Response | Result |
|---|---|---|---|
| Acid test: two Cloud pages without total, raw field names | `jira_search` through an MCP client, `limit=1`, then `page_token` | `TEST-1`, `TEST-2`; token forwarded unchanged; `total: null`, `total_disponivel: false` | PASS |
| Same with `use_display_names=true` | same | same | PASS |
| API total present (Server/DC, agile endpoints) is kept | model and `SearchMixin` tests | `total: 34`, `total_disponivel: true` | PASS |
| Negative total from the API is not a count | model test | `total: null` | PASS |
| Server/DC response without total | `SearchMixin` test | `total: null` | PASS |
| Failed project search does not publish a zero | `get_project_issues` with a failing search | `total_disponivel: false` | PASS |

Acid test replay (`/home/quintus-dev/quintus/.runs/DEV-905/test_jira_search_total.py`, artifact
`repro/jira-cloud-search.json`): before, `MCP totals: [-1, -1]`; after, `MCP totals: [None, None]`,
2 passed.

The regression test fails with the source changes reverted (`mutation-check.sh`:
`FAILS_WITHOUT_CHANGE`). Impacted test files: 163 passed. `pre-commit` on the changed files passes
under Python 3.10, the CI version (under the host's 3.13 the mypy hook fails inside a third-party
package).

Real server process (stdio, this branch, read-only): the listed `jira_search` description contains
the pagination guidance. The search itself returned Atlassian's `404: Site temporarily unavailable`.

## 4. Bugs fixed

- Cloud search published `total: -1`. Cause: `jira/search.py` set the sentinel and
  `models/jira/search.py` turned a missing total into it. Covered by
  `tests/unit/servers/test_jira_search_total.py`.
- `get_project_issues` returned `total=0` after a swallowed error, which the new flag would have
  presented as a real count. Covered in `tests/unit/jira/test_projects.py`.

## 5. Problems needing decision

None.

## 6. Pending

- Não validado: live Jira Cloud scan (all pages with 2 s between them, two identical scans returning
  the same keys, project under active update). The only dev Jira credential found
  (`onboarding-service` dev variables) points to a site Atlassian reports as temporarily
  unavailable.
- Não validado: live Server/DC search; no Server/DC instance in dev.
- Out of scope: the cause of the historic invalid `next_page_token` is unknown; the connector only
  forwards Atlassian's token (backlog triage of the ticket).

## 7. Conclusion

The narrowed ticket scope (unavailable total, documented pagination) is met in process. The live
Cloud behaviour above is unverified.

## 8. Post-merge criteria

n/a
