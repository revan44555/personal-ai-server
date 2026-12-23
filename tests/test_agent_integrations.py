import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class AgentIntegrationConfigTests(unittest.TestCase):
    def test_github_mcp_is_remote_and_read_only(self):
        config = json.loads((ROOT / ".mcp.json").read_text(encoding="utf-8"))
        github = config["mcpServers"]["github"]
        self.assertEqual(github["type"], "http")
        self.assertEqual(
            github["url"], "https://api.githubcopilot.com/mcp/readonly"
        )
        self.assertEqual(
            github["headers"]["X-MCP-Toolsets"],
            "repos,issues,pull_requests,actions",
        )
        self.assertNotIn("Authorization", github.get("headers", {}))

    def test_claude_instructions_require_main_and_no_prs(self):
        instructions = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("Work only on the `main` branch.", instructions)
        self.assertIn("Do not create branches, pull requests, or worktrees.", instructions)
        self.assertIn("Never print, commit, or copy API keys", instructions)


if __name__ == "__main__":
    unittest.main()
