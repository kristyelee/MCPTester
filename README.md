# MCPObserver

Author: Kristy Lee

_Generated with Claude Code 2.1.358 (Claude Opus 5.6)_

A small web client for testing MCP servers. It connects to an MCP server
over stdio, Streamable HTTP or HTTP+SSE, lists its tools (names, descriptions
and input JSON schemas), and serves a page at `http://localhost:<port>` where you can call each tool and
read each resource.

## Run

Install [uv](https://docs.astral.sh/uv/), then from this folder:

```
uv run mcpobserver.py --stdio mcpserver.py
```

Open http://localhost:8088. The page is titled "MCP Server mcpserver.py" and has
three panels from top to bottom: Resources, Prompts and Tools. Each panel has a
drop-down list on the left. Select an item there, and it opens on the right (the
two columns stack on a narrow window):

- **Resources**: the URI and description, a Read button and a Contents box.
  Resource templates are in the same list under their own heading. Templates
  such as `greeting://{name}` get one input box per parameter.
- **Prompts**: the description, one input box per argument (marked required or
  optional), a Get prompt button, and the returned messages shown with their
  role (user or assistant).
- **Tools**: the description, one input box per argument, a Call button and a
  Result box.

What you typed and the last result stay in place when you switch to another item
and back. Reloading the page clears them.

Notes:

- `mcpserver.py` is a **sample** server with tools (add, multiply, greet,
  word_count, current_time), resources (`config://app`, `notes://welcome`), a
  resource template (`greeting://{name}`) and prompts (review_code,
  explain_topic).
  Point the tester at your own server script instead.
- `port.id=<n>` sets the web page's port (default 8088). `port=<n>` and `--port <n>` also work.
- With `--stdio`, any other arguments after the server script are passed on to the server.
- Python servers run with this project's environment, so they can use the
  `mcp` package. Add other packages they need with `uv add <package>`.

## Transports

Choose one. There is no default:

| Option | Transport |
| --- | --- |
| `--stdio <server script>` | stdio. MCPObserver starts the script itself |
| `--mcp <url>:<port_id>` | Streamable HTTP, to a server that is already running |
| `--sse <url>:<port_id>` | HTTP+SSE, to a server that is already running |

```
uv run mcpobserver.py --stdio mcpserver.py
uv run mcpobserver.py --mcp http://localhost:5000
uv run mcpobserver.py --sse http://localhost:5000
uv run mcpobserver.py --mcp
uv run mcpobserver.py --sse
```

Without an address, `--mcp` and `--sse` use `https://localhost:8000`.

The sample servers take the same options, so you can start one first. They use
stdio if no option is given:

```
uv run mcpserver.py --mcp http://localhost:5000       (first terminal)
uv run mcpobserver.py --mcp http://localhost:5000     (second terminal)
```

- Add `port.id=<n>` to change the web page's port. It must differ from the MCP
  server's port.
- If the address has no path, `/mcp` or `/sse` is added.
- On a Mac, AirPlay Receiver may already use port 5000. If so, use another port
  or turn it off in System Settings.
- `https` on localhost: the sample servers make a self-signed certificate in
  `.certs/` the first time. MCPObserver trusts it, but browsers and other MCP
  clients do not. Use `http://localhost:8000` for those.
- Most other local servers only answer `http`. If you did not type `https://`
  yourself, MCPObserver switches to `http` for a local server that does not
  answer `https`, and says so.

## MCP package version

The project pins `mcp` 1.x (`mcp>=1.26,<2`), because most example servers,
including class examples, use the 1.x import `from mcp.server import FastMCP`
or `from mcp.server.fastmcp import FastMCP`. mcp 2.x renamed FastMCP to
`MCPServer`, which breaks those servers. `mcpobserver.py` and the sample
`mcpserver.py` work with either version.

## Files

- `mcpobserver.py`: the MCP client and web server
- `page_template.html`: the web page (HTML, CSS and JavaScript). Keep it next to `mcpobserver.py`, and restart MCPObserver after editing it. `__TITLE__` is replaced with the page title
- `mcpserver.py`: sample MCP server
- `Sample-MCP-Servers/mcp_server.py`: a document MCP server from the Claude Academy MCP course (tools, resources and a prompt). Try it with `uv run mcpobserver.py --stdio Sample-MCP-Servers/mcp_server.py`
- `SAV/`: `mcptester.py` (the earlier name of `mcpobserver.py`), `mcpserver.py` and `Sample-MCP-Servers/mcp_server.py` as they were before the transport options, and `page_template_two_columns.html`, the web page as it was before the three panels
- `pyproject.toml`, `uv.lock`: project and dependencies (`mcp`)
