# MCPTester

Author: Kristy Lee

_Generated with Claude Code 2.1.348 (Claude Opus 5.5)_

A small web client for testing MCP servers. It starts an MCP server program
over stdio, lists its tools (names, descriptions and input JSON schemas), and
serves a page at `http://localhost:<port>` where you can call each tool and
read each resource.

## Run

Install [uv](https://docs.astral.sh/uv/), then from this folder:

```
uv run mcptester.py mcpserver.py port.id=8088
```

Open http://localhost:8088. The page has two panels: prompts and resources on
the left, tools on the right (they stack on a narrow window). The page is titled "MCP Server mcpserver.py" and
shows, for every tool, its name, description, one input box per argument, a
Call button and a Result box. Below that, the Resources section lists the
server's resources and resource templates with their URI and description, a
Read button and a Contents box. Templates such as `greeting://{name}` get one
input box per parameter. The Prompts section lists each prompt with one input
box per argument (marked required or optional), a Get prompt button, and the
returned messages shown with their role (user or assistant).

- `mcpserver.py` is a **sample** server with tools (add, multiply, greet,
  word_count, current_time), resources (`config://app`, `notes://welcome`), a
  resource template (`greeting://{name}`) and prompts (review_code,
  explain_topic).
  Point the tester at your own server script instead.
- `port.id=<n>` sets the port (default 8088). `port=<n>` and `--port <n>` also work.
- Any other arguments after the server script are passed on to the server.
- Python servers run with this project's environment, so they can use the
  `mcp` package. Add other packages they need with `uv add <package>`.

## MCP package version

The project pins `mcp` 1.x (`mcp>=1.26,<2`), because most example servers,
including class examples, use the 1.x import `from mcp.server import FastMCP`
or `from mcp.server.fastmcp import FastMCP`. mcp 2.x renamed FastMCP to
`MCPServer`, which breaks those servers. `mcptester.py` and the sample
`mcpserver.py` work with either version.

## Files

- `mcptester.py`: the MCP client and web server
- `mcpserver.py`: sample MCP server
- `Sample-MCP-Servers/mcp_server.py`: a document MCP server from the Claude Academy MCP course (tools, resources and a prompt). Try it with `uv run mcptester.py Sample-MCP-Servers/mcp_server.py port.id=8088`
- `pyproject.toml`, `uv.lock`: project and dependencies (`mcp`)
