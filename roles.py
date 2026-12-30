"""Tool access by Microsoft Entra app role.

Two app roles are recognised in the ``roles`` claim of the validated Entra
access token:

* ``Lesen`` (read): tools marked with ``readOnlyHint``.
* ``Schreiben`` (write): every tool, including the read-only ones.

A user without either role sees no tools and cannot call any. The deployment
wide write-tool switches still apply on top of the role.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import Tool

READ_ROLE = "Lesen"
WRITE_ROLE = "Schreiben"


def current_roles() -> frozenset[str]:
    """Return the known app roles of the signed-in user, empty if there are none."""
    token = get_access_token()
    claim = token.claims.get("roles") if token else None
    if not isinstance(claim, list):
        return frozenset()
    return frozenset(role for role in claim if role in (READ_ROLE, WRITE_ROLE))


def tool_allowed(tool: Tool, roles: frozenset[str]) -> bool:
    """Decide on the tool's own annotation; a missing annotation counts as write."""
    if WRITE_ROLE in roles:
        return True
    read_only = tool.annotations is not None and tool.annotations.readOnlyHint is True
    return read_only and READ_ROLE in roles


class EntraRoleMiddleware(Middleware):
    """Hide tools the user's role does not cover and refuse calls to them."""

    async def on_list_tools(
        self,
        context: MiddlewareContext[Any],
        call_next: CallNext[Any, Sequence[Tool]],
    ) -> Sequence[Tool]:
        roles = current_roles()
        return [tool for tool in await call_next(context) if tool_allowed(tool, roles)]

    async def on_call_tool(
        self,
        context: MiddlewareContext[Any],
        call_next: CallNext[Any, Any],
    ) -> Any:
        server = context.fastmcp_context.fastmcp if context.fastmcp_context else None
        if server is None:
            raise ToolError("Access could not be verified")
        tool = await server.get_tool(context.message.name)
        if not tool_allowed(tool, current_roles()):
            raise ToolError("Your account does not have the role required for this tool")
        return await call_next(context)
