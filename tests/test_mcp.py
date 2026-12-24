import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from hub.store import initialize, issue


class MCPTest(unittest.TestCase):
    def test_stdio_to_live_api(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, HUB_DB=str(Path(tmp) / "hub.db")),
        ):
            initialize()
            founder = issue("owner", "founder", "*")
            reader = issue("client", "reader", "demo")
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "uvicorn",
                        "hub.api:app",
                        "--fd",
                        str(sock.fileno()),
                        "--log-level",
                        "warning",
                    ],
                    pass_fds=(sock.fileno(),),
                )
                try:
                    url = f"http://127.0.0.1:{port}"
                    with httpx.Client(
                        base_url=url, headers={"authorization": "Bearer " + founder}
                    ) as http:
                        for _ in range(100):
                            try:
                                http.get("/projects").raise_for_status()
                                break
                            except httpx.ConnectError:
                                time.sleep(0.05)
                        http.post(
                            "/projects", json={"id": "demo", "name": "Demo"}
                        ).raise_for_status()
                        http.post(
                            "/projects/demo/resources",
                            json={
                                "id": "inventory",
                                "kind": "component",
                                "name": "Inventory",
                                "locator": "src/items",
                                "summary": "Item storage engine for players",
                                "source": "docs/inventory.md",
                            },
                        ).raise_for_status()
                        http.post(
                            "/projects/demo/resources",
                            json={
                                "id": "inventory-spec",
                                "kind": "document",
                                "name": "Inventory Spec",
                                "locator": "docs/inventory.md",
                                "summary": "Approved inventory storage specification",
                                "source": "docs/inventory.md",
                                "authority": "APPROVED_SPECIFICATION",
                            },
                        ).raise_for_status()
                        http.post(
                            "/projects/demo/links",
                            json={
                                "origin": "inventory",
                                "target": "inventory-spec",
                                "kind": "documented_by",
                                "evidence": "inventory-spec",
                            },
                        ).raise_for_status()
                        http.post(
                            "/projects/demo/events",
                            json={
                                "external_id": "evt-1",
                                "resource": "inventory",
                                "kind": "file.changed",
                                "version": "a" * 40,
                            },
                        ).raise_for_status()
                    asyncio.run(self.check_stdio(url, reader))
                finally:
                    proc.terminate()
                    proc.wait(timeout=10)

    async def check_stdio(self, url, reader):
        config = StdioServerParameters(
            command=sys.executable,
            args=["-m", "hub.mcp_server"],
            env={"HUB_URL": url, "HUB_TOKEN": reader, "HUB_PROJECT": "demo"},
        )
        async with stdio_client(config) as (rx, tx), ClientSession(rx, tx) as session:
            init = await session.initialize()
            self.assertIn("Vanillate Agent Hub", init.instructions or "")

            tools = await session.list_tools()
            self.assertEqual(
                {t.name for t in tools.tools},
                {
                    "check_git_drift",
                    "get_hub_status",
                    "get_project_context",
                    "get_project_map",
                    "get_resource",
                    "list_projects",
                    "list_recent_jobs",
                },
            )
            for tool in tools.tools:
                self.assertTrue(tool.annotations and tool.annotations.readOnlyHint)

            start = time.perf_counter()
            result = await session.call_tool(
                "get_project_context", {"query": "inventory"}
            )
            elapsed = (time.perf_counter() - start) * 1000
            self.assertFalse(result.isError)
            body = result.content[0].text
            resources = json.loads(body)["resources"]
            self.assertEqual(resources[0]["id"], "inventory")
            self.assertEqual(resources[0]["source"], "docs/inventory.md")

            # Multi-term ranked search + authority filter
            multi = await session.call_tool(
                "get_project_context",
                {
                    "query": "storage specification",
                    "authority": "APPROVED_SPECIFICATION",
                },
            )
            self.assertFalse(multi.isError)
            multi_resources = json.loads(multi.content[0].text)["resources"]
            self.assertEqual([r["id"] for r in multi_resources], ["inventory-spec"])

            # Blank query rejected
            blank = await session.call_tool("get_project_context", {"query": "   "})
            self.assertTrue(blank.isError)

            # Full project map + kind filter
            proj_map = await session.call_tool("get_project_map", {"kind": "component"})
            self.assertFalse(proj_map.isError)
            map_data = json.loads(proj_map.content[0].text)
            self.assertEqual(map_data["summary"]["total_nodes"], 2)
            self.assertEqual(map_data["summary"]["returned_nodes"], 1)
            self.assertEqual(map_data["nodes"][0]["id"], "inventory")

            # Single resource details with directed link
            detail = await session.call_tool(
                "get_resource", {"resource_id": "inventory"}
            )
            self.assertFalse(detail.isError)
            detail_data = json.loads(detail.content[0].text)
            self.assertEqual(detail_data["resource"]["id"], "inventory")
            self.assertEqual(
                detail_data["resource"]["links"][0]["direction"], "outgoing"
            )
            self.assertEqual(
                detail_data["resource"]["links"][0]["related_id"], "inventory-spec"
            )
            self.assertEqual(len(detail_data["resource"]["changes"]), 1)

            # Recent jobs with status filter
            jobs = await session.call_tool("list_recent_jobs", {"status": "queued"})
            self.assertFalse(jobs.isError)
            jobs_data = json.loads(jobs.content[0].text)
            self.assertEqual(jobs_data["total"], 1)
            self.assertEqual(jobs_data["by_status"], {"queued": 1})

            # Live Hub status
            status = await session.call_tool("get_hub_status", {})
            self.assertFalse(status.isError)
            status_data = json.loads(status.content[0].text)
            self.assertEqual(status_data["status"], "online")
            self.assertEqual(status_data["configured_project"], "demo")

            # Cross-project scope enforcement
            denied = await session.call_tool("get_project_map", {"project": "other"})
            self.assertTrue(denied.isError)

            # MCP Resources
            listed_resources = await session.list_resources()
            uris = {str(r.uri) for r in listed_resources.resources}
            self.assertIn("vanillate://status", uris)
            self.assertIn("vanillate://projects", uris)
            map_res = await session.read_resource("vanillate://projects/demo/map")
            self.assertEqual(json.loads(map_res.contents[0].text)["project"], "demo")

            # MCP Prompts
            prompts = await session.list_prompts()
            self.assertEqual(
                {p.name for p in prompts.prompts},
                {"impact_review", "project_briefing"},
            )
            briefing = await session.get_prompt(
                "project_briefing", {"project": "demo", "focus": "inventory"}
            )
            self.assertIn("inventory", briefing.messages[0].content.text)

            print(
                f"MCP sample: {len(body.encode())} bytes, {len(resources)} resources, {elapsed:.1f} ms"
            )
