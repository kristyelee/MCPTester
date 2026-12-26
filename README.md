# MCPTester

Author: Kristy Lee

_Generated with Claude Code 2.1.358 (Claude Opus 5.6)_

A small web client for testing MCP servers. It connects to an MCP server
over stdio, Streamable HTTP or HTTP+SSE, lists its tools (names, descriptions
and input JSON schemas), and serves a page at `http://localhost:<port>` where you can call each tool and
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

## Transports

`mcptester.py`, `mcpserver.py` and `Sample-MCP-Servers/mcp_server.py` take the
same options. Choose one:

| Option | Transport |
| --- | --- |
| `--stdio` | stdio. This is the default if no option is given |
| `--mcp <url>:<port_id>` | Streamable HTTP. The address defaults to `https://localhost:8000` |
| `--sse <url>:<port_id>` | HTTP+SSE. The address defaults to `https://localhost:8000` |

MCPTester can start the server script itself:

```
uv run mcptester.py mcpserver.py --mcp port.id=8088
uv run mcptester.py mcpserver.py --sse http://localhost:9000 port.id=8088
```

Or it can connect to a server that is already running. Leave the script out:

```
uv run mcpserver.py --mcp                    (first terminal)
uv run mcptester.py --mcp port.id=8088       (second terminal)
```

- `port.id` is the port of the web page. The address after `--mcp` or `--sse`
  is the MCP server's own address, so the two ports must differ.
- If the address has no path, `/mcp` or `/sse` is added.
- If a server is already running at the address, MCPTester uses it and does not
  start the script.
- `https` on localhost: the sample servers make a self-signed certificate in
  `.certs/` the first time. MCPTester trusts it, but browsers and other MCP
  clients do not. Use `http://localhost:8000` for those.
- Most other local servers only answer `http`. If you did not type `https://`
  yourself, MCPTester switches to `http` for a local server that does not
  answer `https`, and says so.
- A server script that MCPTester starts over HTTP must accept `--mcp <url>` or
  `--sse <url>` itself. `mcpserver.py` and `Sample-MCP-Servers/mcp_server.py` do.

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
- `SAV/`: `mcptester.py`, `mcpserver.py` and `Sample-MCP-Servers/mcp_server.py` as they were before the transport options
- `pyproject.toml`, `uv.lock`: project and dependencies (`mcp`)
