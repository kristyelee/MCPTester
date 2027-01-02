# Author: Kristy Lee
# Generated with Claude Code 2.1.358 (Claude Opus 5.6)

"""MCPObserver: a small web client for trying out the tools of an MCP server.

It connects to an MCP server, reads its list of tools (name, description and
input JSON schema), its resources and resource templates, and its prompts, and
serves a web page on http://localhost:<port> where every tool can be called,
every resource read and every prompt fetched.

Usage:
    uv run mcpobserver.py --stdio mcpserver.py           (starts the server script)
    uv run mcpobserver.py --mcp http://localhost:5000    (Streamable HTTP)
    uv run mcpobserver.py --sse http://localhost:5000    (HTTP+SSE)
    uv run mcpobserver.py --mcp                          (https://localhost:8000)
    uv run mcpobserver.py --sse                          (https://localhost:8000)

With --mcp and --sse, the server must already be running at the address.
Add port.id=<n> to change the web page's port, which is 8088 otherwise.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import signal
import socket
import ssl
import sys
import threading
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import version
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from mcp import ClientSession, StdioServerParameters
from mcp.client.sse import sse_client
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

# Use the same HTTP library as the installed mcp package: httpx in mcp 1.x,
# httpx2 in 2.x. Both can be installed, so go by the mcp version.
if version("mcp").startswith("1."):
    import httpx
else:
    import httpx2 as httpx

DEFAULT_PORT = 8088
DEFAULT_SERVER_PORT = 8000  # for --mcp and --sse
CALL_TIMEOUT_SECONDS = 120
TRANSPORT_NAMES = {"stdio": "stdio", "mcp": "Streamable HTTP", "sse": "HTTP+SSE"}
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
PAGE_TEMPLATE_FILE = Path(__file__).with_name("page_template.html")  # the web page


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

USAGE = """\
usage: uv run mcpobserver.py --stdio <mcp_server_script.py> [port.id=8088] [server args...]
       uv run mcpobserver.py --mcp [<url>:<port_id>] [port.id=8088]
       uv run mcpobserver.py --sse [<url>:<port_id>] [port.id=8088]

  --stdio  start the MCP server script and use stdio
  --mcp    use Streamable HTTP with a server that is already running
  --sse    use HTTP+SSE with a server that is already running

The address after --mcp or --sse defaults to https://localhost:8000.
port.id is the port of the web page."""


@dataclass
class Options:
    transport: str = ""  # "stdio", "mcp" or "sse"
    port: int = DEFAULT_PORT  # the web page's port
    script: str = ""  # the MCP server script, for "stdio"
    server_args: list[str] = field(default_factory=list)
    url: str = ""  # the MCP server's address, for "mcp" and "sse"
    # True when no http:// or https:// was typed, so https is only assumed.
    scheme_assumed: bool = False


def looks_like_address(arg: str) -> bool:
    """True for https://host:port, host:port and localhost, not for a script name."""
    return bool(re.match(r"https?://|localhost(/|$)|(\[[0-9a-fA-F:]+\]|[\w.-]+):\d+(/|$)", arg))


def server_url(address: str, transport: str) -> tuple[str, bool]:
    """Fill in the missing parts of an address. Returns (url, scheme_assumed)."""
    assumed = "://" not in address
    parts = urlsplit(f"https://{address}" if assumed else address)
    host = parts.hostname
    if not host:
        raise ValueError(f"not a server address: {address}")
    port = parts.port
    if port is None:
        standard = 443 if parts.scheme == "https" else 80
        port = DEFAULT_SERVER_PORT if host in LOCAL_HOSTS else standard
    path = parts.path if parts.path not in ("", "/") else f"/{transport}"
    netloc = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    query = f"?{parts.query}" if parts.query else ""
    return f"{parts.scheme}://{netloc}{path}{query}", assumed


def parse_args(argv: list[str]) -> Options:
    """Read the command line.

    The web page's port is `port.id=8088` (as in the spec), and also `port=8088`
    or `--port 8088`. With --stdio, any other arguments are passed on to
    the server script.
    """
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE)
        sys.exit(0 if argv else 2)

    options = Options()
    chosen: list[str] = []
    others: list[str] = []
    address = ""
    rest = list(argv)
    try:
        while rest:
            arg = rest.pop(0)
            key, sep, value = arg.partition("=")
            if sep and key.lower() in ("port.id", "port", "--port"):
                options.port = int(value)
            elif arg == "--port":
                if not rest:
                    raise ValueError("--port needs a number")
                options.port = int(rest.pop(0))
            elif arg == "--stdio":
                chosen.append("stdio")
            elif key in ("--mcp", "--sse"):
                chosen.append(key[2:])
                if sep:
                    address = value
                elif rest and looks_like_address(rest[0]):
                    address = rest.pop(0)
            else:
                others.append(arg)

        if not chosen:
            raise ValueError("choose a transport: --stdio, --mcp or --sse")
        if len(chosen) > 1:
            raise ValueError("choose only one of --stdio, --mcp and --sse")
        options.transport = chosen[0]
        flag = f"--{options.transport}"

        if options.transport == "stdio":
            if not others or others[0].startswith("-"):
                raise ValueError("--stdio needs an MCP server script, such as --stdio mcpserver.py")
            options.script, *options.server_args = others
            if not os.path.isfile(options.script):
                raise ValueError(f"MCP server program not found: {options.script}")
        else:
            if others:
                raise ValueError(
                    f"{flag} takes only an address, not: {' '.join(others)}\n"
                    "The server must already be running; MCPObserver starts scripts only with --stdio"
                )
            options.url, options.scheme_assumed = server_url(
                address or f"localhost:{DEFAULT_SERVER_PORT}", options.transport
            )
            target = urlsplit(options.url)
            if target.hostname in LOCAL_HOSTS and target.port == options.port:
                raise ValueError(
                    f"the web page and the MCP server can't both use port {options.port}; "
                    "add port.id=<another port>"
                )
    except ValueError as exc:
        sys.exit(f"{exc}\n\n{USAGE}")
    return options


# ---------------------------------------------------------------------------
# HTTP servers: finding out how they answer
# ---------------------------------------------------------------------------

def is_listening(url: str) -> bool:
    parts = urlsplit(url)
    try:
        socket.create_connection((parts.hostname, parts.port), timeout=2).close()
        return True
    except OSError:
        return False


def speaks_tls(url: str) -> bool:
    """Check whether the server answers https. Certificates are not judged here."""
    parts = urlsplit(url)
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((parts.hostname, parts.port), timeout=5) as raw:
            with context.wrap_socket(raw, server_hostname=parts.hostname):
                return True
    except OSError:  # includes ssl.SSLError and timeouts
        return False


def local_tls_context(url: str) -> ssl.SSLContext | None:
    """Trust the self-signed certificate that the sample servers make for localhost.

    It is trusted for local addresses only. Certificate checks stay on.
    """
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in LOCAL_HOSTS:
        return None
    cert = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".certs", "localhost.pem")
    if not os.path.isfile(cert):
        return None
    context = ssl.create_default_context()
    context.load_verify_locations(cert)
    return context


def describe_error(exc: BaseException) -> str:
    """The first real error inside the exception groups that asyncio wraps around it."""
    while getattr(exc, "exceptions", None):
        exc = exc.exceptions[0]
    return f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------------------
# MCP connection (runs on its own asyncio loop in a background thread)
# ---------------------------------------------------------------------------

class MCPConnection:
    def __init__(self, options: Options):
        self.options = options
        self.url = options.url
        self._task: Any = None
        self.loop = asyncio.new_event_loop()
        self.session: ClientSession | None = None
        self.tools: list[dict[str, Any]] = []
        self.resources: list[dict[str, Any]] = []
        self.resource_templates: list[dict[str, Any]] = []
        self.prompts: list[dict[str, Any]] = []
        self._stack = AsyncExitStack()
        self._ready = threading.Event()
        self._startup_error: BaseException | None = None
        self._stop: asyncio.Event | None = None

    def start(self) -> None:
        if self.options.transport != "stdio":
            self._check_http_server()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self._task = asyncio.run_coroutine_threadsafe(self._run(), self.loop)
        self._ready.wait()
        if self._startup_error:
            raise self._startup_error

    def _check_http_server(self) -> None:
        """Make sure a server is listening at the address, and choose https or http."""
        if not is_listening(self.url):
            raise ConnectionError(f"nothing is listening at {self.url}. Start the MCP server first")

        # Most local servers have no certificate and only answer http.
        if (self.options.scheme_assumed and urlsplit(self.url).hostname in LOCAL_HOSTS
                and not speaks_tls(self.url)):
            self.url = self.url.replace("https://", "http://", 1)
            print(f"The server does not answer https, so MCPObserver uses {self.url}")

    def _open_transport(self):
        """The mcp client for the chosen transport, as an async context manager."""
        if self.options.transport == "stdio":
            script = self.options.script
            # Python servers are started with this same interpreter (the uv
            # venv, which has the `mcp` package installed).
            launcher = [sys.executable, script] if script.endswith(".py") else [script]
            command, *args = [*launcher, *self.options.server_args]
            return stdio_client(StdioServerParameters(command=command, args=args, env=dict(os.environ)))

        tls = local_tls_context(self.url)
        if self.options.transport == "mcp":
            client = None
            if tls is not None:
                # Same timeouts as the mcp package: long reads, because streams stay open.
                client = httpx.AsyncClient(verify=tls, timeout=httpx.Timeout(30, read=300))
            return streamable_http_client(self.url, http_client=client)
        if tls is None:
            return sse_client(self.url)
        return sse_client(
            self.url,
            httpx_client_factory=lambda headers=None, timeout=None, auth=None: httpx.AsyncClient(
                verify=tls, headers=headers, timeout=timeout, auth=auth
            ),
        )

    async def _run(self) -> None:
        self._stop = asyncio.Event()
        try:
            # stdio and SSE give (read, write); Streamable HTTP may add a third item.
            read, write, *_ = await self._stack.enter_async_context(self._open_transport())
            self.session = await self._stack.enter_async_context(ClientSession(read, write))
            await self.session.initialize()
            self.tools = await self._list_all(self.session.list_tools, "tools")
            # Not every server offers resources, so these may come back empty.
            self.resources = await self._list_optional(self.session.list_resources, "resources")
            self.resource_templates = await self._list_optional(
                self.session.list_resource_templates, "resource_templates"
            )
            self.prompts = await self._list_optional(self.session.list_prompts, "prompts")
        except BaseException as exc:  # report to the main thread
            self._startup_error = exc
            # When an HTTP server refuses the connection, the mcp client cancels
            # this task, and the real error only shows once the transport closes.
            try:
                await self._stack.__aexit__(type(exc), exc, exc.__traceback__)
            except BaseException as closing_error:
                self._startup_error = closing_error
            if isinstance(self._startup_error, asyncio.CancelledError):
                self._startup_error = ConnectionError("the server closed the connection")
            self._ready.set()
            return
        self._ready.set()
        await self._stop.wait()
        await self._stack.aclose()

    async def _list_all(self, method, field: str) -> list[dict[str, Any]]:
        """Call a paginated list method and collect every page."""
        from mcp import types

        items: list[dict[str, Any]] = []
        cursor = None
        while True:
            params = types.PaginatedRequestParams(cursor=cursor) if cursor else None
            result = await method(params=params)
            # mcp 1.x uses camelCase field names (resourceTemplates), 2.x snake_case.
            camel = field.split("_")[0] + "".join(w.title() for w in field.split("_")[1:])
            page = getattr(result, field, None)
            if page is None:
                page = getattr(result, camel)
            items.extend(_dump(item) for item in page)
            cursor = getattr(result, "next_cursor", None) or getattr(result, "nextCursor", None)
            if not cursor:
                return items

    async def _list_optional(self, method, field: str) -> list[dict[str, Any]]:
        try:
            return await self._list_all(method, field)
        except Exception as exc:
            print(f"  (server did not list {field.replace('_', ' ')}: {exc})")
            return []

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        future = asyncio.run_coroutine_threadsafe(
            self.session.call_tool(name, arguments), self.loop
        )
        return _dump(future.result(timeout=CALL_TIMEOUT_SECONDS))

    def read_resource(self, uri: str) -> dict[str, Any]:
        future = asyncio.run_coroutine_threadsafe(self.session.read_resource(uri), self.loop)
        return _dump(future.result(timeout=CALL_TIMEOUT_SECONDS))

    def get_prompt(self, name: str, arguments: dict[str, str]) -> dict[str, Any]:
        future = asyncio.run_coroutine_threadsafe(
            self.session.get_prompt(name, arguments), self.loop
        )
        return _dump(future.result(timeout=CALL_TIMEOUT_SECONDS))

    def close(self) -> None:
        if self._stop is not None:
            self.loop.call_soon_threadsafe(self._stop.set)
            try:
                self._task.result(timeout=3)  # let the session end properly
            except Exception:
                pass  # the server may already be gone


def _dump(model: Any) -> dict[str, Any]:
    """Pydantic model -> JSON-ready dict using MCP's camelCase wire names."""
    return model.model_dump(mode="json", by_alias=True, exclude_none=True)


# ---------------------------------------------------------------------------
# Web server
# Handler::do_GET(self)
#     Initially build and populate the webpage with
#     list of tools, list of resources, and list of prompts
# Handler::do_POST(self)
#     Perform the "call_tool", "read_resource", and "get_prompt" actions.
#     Connect to the MCP server through the MCPConnection object "conn"
#     Send the result back to update the web page.
# ---------------------------------------------------------------------------

def make_handler(conn: MCPConnection, server_name: str, page_template: str):
    page = page_template.replace("__TITLE__", escape(f"MCP Server {server_name}"))

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: Any) -> None:
            self._send(status, json.dumps(data).encode(), "application/json")

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                self._send(200, page.encode(), "text/html; charset=utf-8")
            elif self.path == "/api/tools":
                self._json(200, {
                    "server": server_name,
                    "tools": conn.tools,
                    "resources": conn.resources,
                    "resourceTemplates": conn.resource_templates,
                    "prompts": conn.prompts,
                })
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):
            if self.path not in ("/api/call", "/api/read", "/api/prompt"):
                return self._json(404, {"error": "not found"})
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                if self.path == "/api/call":
                    result = conn.call_tool(body["name"], body.get("arguments") or {})
                elif self.path == "/api/read":
                    result = conn.read_resource(body["uri"])
                else:
                    args = {k: str(v) for k, v in (body.get("arguments") or {}).items()}
                    result = conn.get_prompt(body["name"], args)
                self._json(200, {"ok": True, "result": result})
            except Exception as exc:
                self._json(200, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})

        def log_message(self, fmt, *args):
            sys.stderr.write("[web] " + (fmt % args) + "\n")

    return Handler


# ---------------------------------------------------------------------------

# Ctrl+C, a stop button and a closed terminal. Windows has no SIGHUP.
STOP_SIGNALS = [getattr(signal, n) for n in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, n)]


def _raise_interrupt(signum, frame):
    # uv passes the signal on, so it can arrive twice. The second one must not
    # break off the shutdown, or the server script we started may not stop properly.
    for stop_signal in STOP_SIGNALS:
        signal.signal(stop_signal, signal.SIG_IGN)
    raise KeyboardInterrupt


def main() -> None:
    options = parse_args(sys.argv[1:])
    try:
        page_template = PAGE_TEMPLATE_FILE.read_text(encoding="utf-8")
    except OSError as exc:
        sys.exit(f"Could not read the web page template {PAGE_TEMPLATE_FILE}: {exc.strerror}")
    server_name = os.path.basename(options.script) if options.script else options.url

    for stop_signal in STOP_SIGNALS:
        signal.signal(stop_signal, _raise_interrupt)

    print(f"Connecting to MCP server {server_name} over {TRANSPORT_NAMES[options.transport]} ...")
    conn = MCPConnection(options)
    try:
        try:
            # Start the connection with the MCP server
            # Get the list of tools, list of resources, and list of prompts
            conn.start()
        except Exception as exc:
            sys.exit(f"Could not connect to {server_name}: {describe_error(exc)}")
        if conn.url:
            print(f"Connected to {conn.url}")
        # Start the web server.     
        serve(conn, server_name, options.port, page_template)
    except KeyboardInterrupt:
        print("\nStopping ...")
    finally:
        conn.close()


def serve(conn: MCPConnection, server_name: str, port: int, page_template: str) -> None:
    """Print what the server offers, then run the web page until interrupted."""
    print(f"Found {len(conn.tools)} tool(s):")
    for tool in conn.tools:
        print(f"  - {tool['name']}: {tool.get('description', '')}")
        print(f"      input schema: {json.dumps(tool.get('inputSchema', {}))}")

    httpd = ThreadingHTTPServer(("localhost", port), make_handler(conn, server_name, page_template))
    print(f"Found {len(conn.resources)} resource(s) and {len(conn.resource_templates)} template(s):")
    for res in conn.resources:
        print(f"  - {res['uri']}: {res.get('description', '')}")
    for tpl in conn.resource_templates:
        print(f"  - {tpl['uriTemplate']}: {tpl.get('description', '')}")

    print(f"Found {len(conn.prompts)} prompt(s):")
    for prompt in conn.prompts:
        names = ", ".join(a["name"] for a in prompt.get("arguments", []))
        print(f"  - {prompt['name']}({names}): {prompt.get('description', '')}")

    print(f"\nOpen http://localhost:{port} in your browser. Press Ctrl+C to stop.")
    try:
        httpd.serve_forever()
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
