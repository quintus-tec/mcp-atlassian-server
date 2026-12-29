"""Request-body limit of the HTTP transports.

The MCP SDK refuses bodies above 4 MiB by default, which is too small for the
inline base64 attachments this server accepts.
"""

import base64
import json
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from mcp_atlassian.servers import confluence as confluence_server
from mcp_atlassian.servers.main import main_mcp

_MIB = 1024 * 1024
_LIMIT = 24 * _MIB


@pytest.fixture
def uploaded(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Record the size of every inline upload that reaches Confluence."""
    monkeypatch.setenv("CONFLUENCE_URL", "https://fixture.atlassian.net/wiki")
    monkeypatch.setenv("CONFLUENCE_USERNAME", "fixture@example.com")
    monkeypatch.setenv("CONFLUENCE_API_TOKEN", "fixture-token")
    monkeypatch.setenv("ALLOW_GLOBAL_CRED_FALLBACK", "true")
    monkeypatch.setenv("TOOLSETS", "all")
    monkeypatch.delenv("READ_ONLY_MODE", raising=False)
    monkeypatch.delenv("ENABLED_TOOLS", raising=False)
    sizes: list[int] = []

    def upload(*, content: bytes, **kwargs: object) -> dict[str, bool]:
        sizes.append(len(content))
        return {"success": True}

    fetcher = MagicMock()
    fetcher.upload_attachment_from_content.side_effect = upload
    monkeypatch.setattr(
        confluence_server,
        "get_confluence_fetcher",
        AsyncMock(return_value=fetcher),
    )
    return sizes


async def _post(transport: str, path: str, body: bytes) -> httpx.Response:
    app = main_mcp.http_app(
        transport=transport,
        json_response=True,
        stateless_http=transport == "streamable-http",
    )
    async with (
        app.lifespan(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client,
    ):
        return await client.post(
            path,
            content=body,
            headers={
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
        )


@pytest.mark.anyio
async def test_inline_attachment_above_sdk_default_reaches_tool(
    uploaded: list[int],
) -> None:
    content_base64 = base64.b64encode(bytes(10 * _MIB)).decode("ascii")
    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "confluence_upload_attachment",
                "arguments": {
                    "content_id": "1",
                    "filename": "report.pdf",
                    "content_base64": content_base64,
                },
            },
        }
    ).encode()

    response = await _post("streamable-http", "/mcp", body)

    assert response.status_code == 200
    assert uploaded == [10 * _MIB]


@pytest.mark.anyio
async def test_body_above_limit_is_refused(uploaded: list[int]) -> None:
    response = await _post("streamable-http", "/mcp", b" " * (_LIMIT + 1))

    assert response.status_code == 413


@pytest.mark.anyio
@pytest.mark.parametrize(("size", "refused"), [(10 * _MIB, False), (_LIMIT + 1, True)])
async def test_sse_messages_share_the_limit(
    uploaded: list[int], size: int, refused: bool
) -> None:
    path = "/messages/?session_id=00000000000000000000000000000000"

    response = await _post("sse", path, b" " * size)

    assert (response.status_code == 413) is refused
