"""The Gateway route: every tool as an MCP tool on the AgentCore Gateway, signed
with the AWS CLI's credentials."""

import os
from collections.abc import Generator
from typing import Any

import boto3
import httpx
from botocore.auth import SigV4Auth as BotocoreSigV4Auth
from botocore.awsrequest import AWSRequest
from mcp.shared.exceptions import McpError

from agent.mcp_call import call_tool as call_mcp_tool

SERVICE = "bedrock-agentcore"


class GatewayRefused(Exception):
    """The Gateway itself refused a tool call, such as by its Policy."""


class SigV4Auth(httpx.Auth):
    """Sign each request with AWS Signature Version 4, as boto3 signs its own."""

    requires_request_body = True

    def __init__(self, session: boto3.Session, service: str = SERVICE) -> None:
        self.credentials = session.get_credentials()
        self.region = session.region_name
        self.service = service

    def auth_flow(
        self, request: httpx.Request
    ) -> Generator[httpx.Request, httpx.Response]:
        headers = {
            "Host": request.url.netloc.decode(),
            "Content-Type": request.headers.get("content-type", ""),
        }
        signed = AWSRequest(
            method=request.method,
            url=str(request.url),
            data=request.content,
            headers=headers,
        )
        frozen = self.credentials.get_frozen_credentials()
        BotocoreSigV4Auth(frozen, self.service, self.region).add_auth(signed)
        request.headers.update(dict(signed.headers))
        yield request


def url() -> str:
    """The Gateway's URL, or empty when the agent calls the app directly."""
    return os.getenv("UNDERCOVER_GATEWAY_URL", "")


def tool_name(target: str, operation: str) -> str:
    """The name the Gateway gives a target's tool."""
    return f"{target}___{operation}"


def call_tool(target: str, operation: str, arguments: dict[str, Any]) -> str:
    """Call a tool through the Gateway and return its text."""
    try:
        return call_mcp_tool(
            url(), tool_name(target, operation), arguments, SigV4Auth(boto3.Session())
        )
    except McpError as error:
        raise GatewayRefused(str(error)) from error
