"""One synchronous call to a tool on an MCP server, over streamable HTTP."""

import asyncio
import json

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import McpError
from mcp.types import CallToolResult, TextContent

TIMEOUT = 60


class Refused(Exception):
    """The app or the context layer refused a tool call, with its reason."""


async def ask(url: str, name: str, arguments: dict, auth: httpx.Auth | None):
    """Open a session, call one tool and close the session again."""
    async with (
        httpx.AsyncClient(auth=auth, timeout=TIMEOUT) as http,
        streamable_http_client(url, http_client=http) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        return await session.call_tool(name, arguments)


def first_mcp_error(error: BaseException) -> McpError | None:
    """The MCP error inside an error, or the groups of errors anyio raises."""
    if isinstance(error, McpError):
        return error
    for inner in getattr(error, "exceptions", ()):
        if found := first_mcp_error(inner):
            return found
    return None


def same_form(text: str) -> str:
    """JSON text in one fixed form, so every route gives the model the same text."""
    try:
        return json.dumps(json.loads(text))
    except json.JSONDecodeError:
        return text


def call_tool(
    url: str, name: str, arguments: dict, auth: httpx.Auth | None = None
) -> str:
    """Call a tool and return its text. A result marked as an error raises Refused;
    an MCP error, such as the Gateway's Policy refusing, is raised as McpError. Each
    call runs on an event loop of its own, leaving the thread's own loop alone."""
    loop = asyncio.new_event_loop()
    try:
        result: CallToolResult = loop.run_until_complete(
            ask(url, name, arguments, auth)
        )
    except Exception as error:
        raise first_mcp_error(error) or error from error
    finally:
        loop.close()
    text = "".join(c.text for c in result.content if isinstance(c, TextContent))
    if result.isError:
        raise Refused(text)
    return same_form(text)
