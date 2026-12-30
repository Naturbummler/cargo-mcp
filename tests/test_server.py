import asyncio
import importlib
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from starlette.testclient import TestClient


class CargoboardServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["CARGOBOARD_API_KEY"] = "test-api-key"
        os.environ["CARGOBOARD_BASE_URL"] = "https://example.invalid"
        os.environ["CARGOBOARD_ENABLE_WRITE_TOOLS"] = "false"
        os.environ["ENTRA_CLIENT_ID"] = "11111111-1111-1111-1111-111111111111"
        os.environ["ENTRA_CLIENT_SECRET"] = "local-test-client-secret"
        os.environ["ENTRA_TENANT_ID"] = "22222222-2222-2222-2222-222222222222"
        os.environ["ENTRA_SCOPE"] = "mcp.access"
        os.environ["MCP_PUBLIC_BASE_URL"] = "http://localhost:8000"
        os.environ["OAUTH_JWT_SIGNING_KEY"] = "local-test-signing-key-0123456789abcdef"
        os.environ["OAUTH_STORAGE_BACKEND"] = "memory"
        cls.server = importlib.import_module("server")
        cls.client = TestClient(
            cls.server.app.http_app(path="/mcp", stateless_http=True)
        )

    @classmethod
    def tearDownClass(cls):
        cls.client.close()

    def test_health_is_public_and_minimal(self):
        response = self.client.get("/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text, "ok")

    def test_branding_metadata_uses_public_logo(self):
        self.assertEqual(self.server.app.name, "Naturbummler Cargoboard")
        self.assertEqual(self.server.app.website_url, "https://naturbummler.de")
        self.assertEqual(
            str(self.server.app.icons[0].src),
            "https://naturbummler.de/cdn/shop/files/"
            "1000x628px_Logo_1000x628.png",
        )
        self.assertEqual(self.server.app.icons[0].mimeType, "image/png")

    def test_mcp_endpoint_requires_oauth(self):
        self.assertEqual(self.client.get("/").status_code, 404)
        response = self.client.post(
            "/mcp",
            headers={"Accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/list",
                "params": {},
            },
        )

        self.assertEqual(response.status_code, 401)
        self.assertIn("Bearer", response.headers.get("www-authenticate", ""))

    def test_order_creation_is_disabled_by_default(self):
        tools = {
            tool.name: tool
            for tool in asyncio.run(self.server.app._list_tools_mcp())
        }

        self.assertIn("create_quotation", tools)
        self.assertIn("list_orders", tools)
        self.assertIn("list_quotations", tools)
        self.assertIn("get_quotation", tools)
        self.assertIn("get_order", tools)
        self.assertIn("print_shipment_labels", tools)
        self.assertNotIn("create_order", tools)

        self.assertTrue(tools["list_orders"].annotations.readOnlyHint)
        self.assertTrue(tools["list_quotations"].annotations.readOnlyHint)

    def test_role_check_is_opt_in(self):
        script = (
            "import asyncio, json, server\n"
            "from fastmcp import Client\n"
            "async def run():\n"
            "    async with Client(server.app) as mcp:\n"
            "        return [tool.name for tool in await mcp.list_tools()]\n"
            "print(json.dumps(asyncio.run(run())))"
        )
        for value, visible in (("false", True), ("true", False)):
            with self.subTest(value=value):
                result = subprocess.run(
                    [sys.executable, "-W", "ignore", "-c", script],
                    cwd=Path(__file__).resolve().parent.parent,
                    env={**os.environ, "ENTRA_ROLES_ENFORCED": value},
                    capture_output=True,
                    text=True,
                    check=True,
                )
                names = json.loads(result.stdout.strip().splitlines()[-1])
                self.assertEqual("list_orders" in names, visible)
                if not visible:
                    # No signed-in user means no role and therefore no tools.
                    self.assertEqual(names, [])

    def test_list_query_parameters_are_bounded_and_mapped(self):
        params = self.server._list_query_params(
            take=25,
            cursor=100,
            order_by=["sequence"],
            filters=["status=CREATED"],
            filter_operator="or",
            include_total=True,
        )

        self.assertEqual(
            params,
            {
                "take": 25,
                "cursor": 100,
                "orderBy": ["sequence"],
                "filter": ["status=CREATED"],
                "filterOperator": "OR",
                "total": True,
            },
        )

    def test_list_query_rejects_unbounded_or_invalid_values(self):
        defaults = {
            "take": 25,
            "cursor": None,
            "order_by": None,
            "filters": None,
            "filter_operator": "AND",
            "include_total": False,
        }

        for override in (
            {"take": 0},
            {"take": 51},
            {"cursor": -1},
            {"filter_operator": "XOR"},
            {"filters": ["status=CREATED\nignored=true"]},
            {"order_by": ["field"] * 11},
        ):
            with self.subTest(override=override):
                with self.assertRaises(ValueError):
                    self.server._list_query_params(**(defaults | override))

    def test_list_tools_call_the_collection_endpoints(self):
        cases = (
            (self.server.list_orders, "/v1/orders"),
            (self.server.list_quotations, "/v1/quotations"),
        )

        for tool, endpoint in cases:
            with self.subTest(tool=tool.name):
                mocked_get = AsyncMock(return_value={"items": []})
                with patch.object(
                    self.server.CargoboardClient,
                    "get",
                    mocked_get,
                ):
                    result = asyncio.run(
                        tool.fn(
                            take=10,
                            cursor=20,
                            order_by=None,
                            filters=None,
                            filter_operator="AND",
                            include_total=False,
                        )
                    )

                self.assertEqual(result, {"items": []})
                mocked_get.assert_awaited_once_with(
                    endpoint,
                    params={"take": 10, "cursor": 20, "total": False},
                )

    def test_oauth_discovery_is_public_but_does_not_expose_tools(self):
        response = self.client.get("/.well-known/oauth-protected-resource/mcp")

        self.assertEqual(response.status_code, 200)
        metadata = response.json()
        self.assertEqual(metadata["resource"], "http://localhost:8000/mcp")
        self.assertNotIn("tools", metadata)

    def test_resource_ids_cannot_change_the_upstream_path(self):
        with self.assertRaisesRegex(ValueError, "Invalid identifier"):
            self.server._validated_resource_id("../orders/other")

if __name__ == "__main__":
    unittest.main()
