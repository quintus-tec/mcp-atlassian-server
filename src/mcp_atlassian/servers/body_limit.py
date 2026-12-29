"""Request-body limit of the HTTP transports.

The MCP SDK caps request bodies at 4 MiB and FastMCP neither sets nor exposes
that parameter, so inline base64 attachments above about 3 MiB got a 413.

The limit is bounded by memory, not by ``ATTACHMENT_MAX_BYTES``: an inline
upload peaks at about 6.3 bytes of RSS per file byte, so 24 MiB (a file of
about 17.9 MiB) costs about 115 MiB, which fits a 384 MiB pod and 50 MiB files
do not. DEBUG logging dumps tool arguments and costs far more than that.
"""

from functools import partial
from typing import Any

from fastmcp.server import http as fastmcp_http
from mcp.server.transport_security import RequestBodyLimitMiddleware

MAX_REQUEST_BODY_BYTES = 24 * 1024 * 1024


class _SessionManager(fastmcp_http.FastMCPStreamableHTTPSessionManager):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.asgi_app = RequestBodyLimitMiddleware(
            self._handle_request, MAX_REQUEST_BODY_BYTES
        )


def apply_request_body_limit() -> None:
    """Make FastMCP build its HTTP transports with our request-body limit."""
    fastmcp_http.FastMCPStreamableHTTPSessionManager = _SessionManager  # type: ignore[misc]
    fastmcp_http.SseServerTransport = partial(  # type: ignore[assignment,misc]
        fastmcp_http.SseServerTransport,
        max_request_body_size=MAX_REQUEST_BODY_BYTES,
    )
