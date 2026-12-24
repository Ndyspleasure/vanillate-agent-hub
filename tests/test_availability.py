import unittest
from unittest.mock import patch

import httpx

from hub.git_context import changes, rank_nodes
from hub.mcp_server import (
    get_hub_status,
    get_project_context,
    get_project_map,
    get_resource,
    list_projects,
    list_recent_jobs,
)


class OfflineContextTest(unittest.TestCase):
    def test_folder_impact(self):
        report = changes(
            ["src/wallet/model.js", "test/new.js"],
            [("bot", "wallet", "src/wallet"), ("bot", "other", "src/wall")],
        )
        self.assertEqual(report["review_nodes"], ["bot/wallet"])
        self.assertEqual(report["changed_path_count"], 2)

    def test_multi_term_ranking(self):
        nodes = [
            {
                "id": "wallet",
                "name": "Wallet Module",
                "kind": "component",
                "locator": "src/wallet",
                "summary": "Handles Discord coin balance and transfers",
                "source": "docs/wallet.md",
                "authority": "TECHNICAL_OBSERVATION",
            },
            {
                "id": "dashboard",
                "name": "Dashboard Sync",
                "kind": "component",
                "locator": "src/dashboard",
                "summary": "Synchronizes guild settings",
                "source": "docs/dashboard.md",
                "authority": "APPROVED_SPECIFICATION",
            },
        ]
        hits = rank_nodes(nodes, "discord transfers")
        self.assertEqual([n["id"] for n in hits], ["wallet"])
        partial = rank_nodes(nodes, "guild nonexistent")
        self.assertEqual([n["id"] for n in partial], ["dashboard"])

    def test_auth_failure_and_outage(self):
        for status in [401, 403, 503]:
            with (
                self.subTest(status=status),
                patch.dict("os.environ", HUB_PROJECT="vanillate-bot"),
                patch(
                    "hub.mcp_server.hub_client",
                    return_value=httpx.Client(
                        base_url="http://localhost",
                        transport=httpx.MockTransport(lambda _: httpx.Response(status)),
                    ),
                ),
                patch(
                    "hub.mcp_server.check",
                    return_value={"context_source": "git_snapshot"},
                ) as fallback,
            ):
                if status == 503:
                    self.assertEqual(
                        get_project_context("wallet")["hub_status"], "unreachable"
                    )
                    fallback.assert_called_once_with("vanillate-bot", "wallet")
                else:
                    with self.assertRaises(httpx.HTTPStatusError):
                        get_project_context("wallet")
                    fallback.assert_not_called()

    def test_offline_fallbacks_for_new_tools(self):
        def offline_client():
            return httpx.Client(
                base_url="http://localhost",
                transport=httpx.MockTransport(lambda _: httpx.Response(503)),
            )

        with (
            patch.dict("os.environ", HUB_PROJECT="vanillate-bot"),
            patch("hub.mcp_server.hub_client", side_effect=offline_client),
        ):
            projects = list_projects()
            self.assertTrue(projects)
            self.assertEqual(projects[0]["hub_status"], "unreachable")

            proj_map = get_project_map()
            self.assertEqual(proj_map["hub_status"], "unreachable")
            self.assertEqual(proj_map["context_source"], "local_catalog")
            self.assertGreater(proj_map["summary"]["total_nodes"], 0)

            first_id = proj_map["nodes"][0]["id"]
            resource = get_resource(first_id)
            self.assertEqual(resource["hub_status"], "unreachable")
            self.assertEqual(resource["resource"]["id"], first_id)

            jobs = list_recent_jobs()
            self.assertEqual(jobs["hub_status"], "unreachable")
            self.assertEqual(jobs["jobs"], [])

            status = get_hub_status()
            self.assertEqual(status["status"], "offline")
            self.assertEqual(status["http_status"], 503)
