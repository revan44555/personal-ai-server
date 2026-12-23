# Claude Code + GitHub MCP integration

This repository includes project-level configuration for Claude Code and GitHub's official remote MCP server.

## What this enables

- Claude Code can inspect this repository and assist with code changes, tests, and Git workflows from a terminal.
- The GitHub MCP server exposes read-only GitHub tools for repository contents, issues, pull requests, and Actions.
- Claude Code receives the project rules in the root `CLAUDE.md`.

Claude Code is a separate Anthropic coding agent. This integration does not install Claude Code inside the Kaggle/Colab runtime and does not replace Gemma as this project's chat model.

## Setup

1. Install Claude Code using the official instructions: https://code.claude.com/docs/en/setup
2. Clone this repository and open a terminal in its root directory.
3. Run `claude`.
4. Review the project MCP server trust prompt and approve it only if you want to connect GitHub.
5. In Claude Code, run `/mcp` and complete GitHub's OAuth sign-in if prompted.
6. Confirm that the `github` server is connected.

The root `.mcp.json` uses GitHub's hosted endpoint:

- URL: `https://api.githubcopilot.com/mcp/readonly`
- Transport: Streamable HTTP
- Toolsets: `repos,issues,pull_requests,actions`
- Access: read-only

No GitHub token is stored in this repository. Authentication is handled by the remote server's OAuth flow. Do not paste a personal access token into chat, source files, or committed configuration.

## Security model

- The remote endpoint is explicitly the read-only variant; write tools are unavailable.
- Toolsets are limited to repository, issue, pull-request, and Actions data.
- GitHub permissions still depend on the account used during OAuth.
- Repository instructions require work on `main`, no branches or pull requests, and tests before commits. Review all proposed changes before allowing an agent to commit.
- Do not enable write-capable GitHub tools unless a separate approval and permission design is implemented.

## Important limitation

The `.mcp.json` file configures Claude Code (and compatible MCP hosts) only. It does not automatically give tools to Gemma in the browser chat. Gemma needs an MCP client in the Python gateway that discovers tool schemas, validates tool calls, executes them with scoped credentials, and returns results. That is a separate integration step; the current model tool executor remains limited to its existing allowlisted tools.
