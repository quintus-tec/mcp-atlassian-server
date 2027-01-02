"""Cloud search returns no total; the tool must say so instead of inventing one."""

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastmcp import Client, FastMCP
from requests import PreparedRequest, Response, Session

from mcp_atlassian.jira import JiraFetcher
from mcp_atlassian.jira.config import JiraConfig
from mcp_atlassian.servers.jira import jira_mcp

FIXTURE = (
    Path(__file__).parents[2] / "fixtures" / "jira_cloud_search_without_total.json"
)


@pytest.mark.anyio
@pytest.mark.parametrize("use_display_names", [False, True])
async def test_paginated_cloud_search_reports_total_as_unavailable(
    use_display_names: bool,
) -> None:
    fixture = json.loads(FIXTURE.read_text())
    replies = fixture["pages"]
    arguments = {**fixture["request"], "use_display_names": use_display_names}
    tokens_sent: list[str | None] = []
    fetcher = JiraFetcher(
        JiraConfig(url="https://fixture.atlassian.net", auth_type="external"),
        probe_authentication=False,
    )
    server = FastMCP("cloud-search")
    server.mount(jira_mcp, namespace="jira")

    def reply(request: PreparedRequest, **_: Any) -> Response:
        assert request.body is not None
        response = Response()
        response.status_code = 200
        response.headers["Content-Type"] = "application/json"
        response._content = json.dumps(replies[len(tokens_sent)]).encode()
        tokens_sent.append(json.loads(request.body).get("nextPageToken"))
        return response

    pages: list[dict[str, Any]] = []
    with (
        patch("mcp_atlassian.servers.jira.get_jira_fetcher", return_value=fetcher),
        patch.object(Session, "send", side_effect=reply),
    ):
        async with Client(server) as client:
            token: dict[str, str] = {}
            for _ in replies:
                result = await client.call_tool("jira_search", {**arguments, **token})
                pages.append(json.loads(result.content[0].text))
                token = {"page_token": pages[-1].get("next_page_token", "")}

    assert tokens_sent == [None, replies[0]["nextPageToken"]]
    assert [issue["key"] for page in pages for issue in page["issues"]] == [
        "TEST-1",
        "TEST-2",
    ]
    assert "next_page_token" not in pages[-1]
    assert [(page["total"], page["total_disponivel"]) for page in pages] == [
        (None, False),
        (None, False),
    ]
