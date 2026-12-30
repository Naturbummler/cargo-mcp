"""Access by Entra app role, checked through the MCP protocol layer without a network."""

import asyncio
import unittest
from unittest.mock import patch

from fastmcp import Client, FastMCP
from fastmcp.server.auth import AccessToken

import roles


def _token(claims):
    return AccessToken(token="t", client_id="c", scopes=["mcp.access"], claims=claims)


class RoleTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.app = FastMCP("test", middleware=[roles.EntraRoleMiddleware()])

        @self.app.tool(annotations={"readOnlyHint": True})
        def read_it() -> str:
            self.calls.append("read_it")
            return "ok"

        @self.app.tool(annotations={"readOnlyHint": False})
        def write_it() -> str:
            self.calls.append("write_it")
            return "ok"

        @self.app.tool
        def unmarked() -> str:
            self.calls.append("unmarked")
            return "ok"

    def probe(self, token):
        """Return the listed tools and the tools whose call succeeds."""

        async def run():
            async with Client(self.app) as mcp:
                listed = {tool.name for tool in await mcp.list_tools()}
                called = set()
                for name in ("read_it", "write_it", "unmarked"):
                    result = await mcp.call_tool(name, {}, raise_on_error=False)
                    if not result.is_error:
                        called.add(name)
                return listed, called

        self.calls.clear()
        with patch.object(roles, "get_access_token", return_value=token):
            listed, called = asyncio.run(run())
        self.assertEqual(called, set(self.calls))
        return listed, called

    def test_read_role_sees_and_calls_only_read_only_tools(self):
        self.assertEqual(self.probe(_token({"roles": ["Lesen"]})), ({"read_it"}, {"read_it"}))

    def test_write_role_covers_every_tool(self):
        everything = {"read_it", "write_it", "unmarked"}
        for claim in (["Schreiben"], ["Lesen", "Schreiben"]):
            with self.subTest(claim=claim):
                self.assertEqual(self.probe(_token({"roles": claim})), (everything, everything))

    def test_without_a_known_role_nothing_is_available(self):
        tokens = [None, _token({})]
        for claim in ([], ["Admin"], ["schreiben"], "Schreiben"):
            tokens.append(_token({"roles": claim}))
        for token in tokens:
            with self.subTest(claims=token.claims if token else None):
                self.assertEqual(self.probe(token), (set(), set()))


if __name__ == "__main__":
    unittest.main()
