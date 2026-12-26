# Author: Kristy Lee
# Generated with Claude Code 2.1.358 (Claude Opus 5.6)

"""MCPTester: a small web client for trying out the tools of an MCP server.

It connects to an MCP server, reads its list of tools (name, description and
input JSON schema), its resources and resource templates, and its prompts, and
serves a web page on http://localhost:<port> where every tool can be called,
every resource read and every prompt fetched.

Usage:
    uv run mcptester.py mcpserver.py port.id=8088                 (stdio)
    uv run mcptester.py mcpserver.py --mcp port.id=8088           (Streamable HTTP)
    uv run mcptester.py mcpserver.py --sse port.id=8088           (HTTP+SSE)
    uv run mcptester.py --mcp http://localhost:9000 port.id=8088  (server already running)

port.id is the port of the web page. The address after --mcp or --sse is the
MCP server's own address, https://localhost:8000 when left out.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import version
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
SERVER_START_TIMEOUT_SECONDS = 30
TRANSPORT_NAMES = {"stdio": "stdio", "mcp": "Streamable HTTP", "sse": "HTTP+SSE"}
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

USAGE = """\
usage: uv run mcptester.py [<mcp_server_script.py>] [transport] [port.id=8088] [server args...]

transport:
  --stdio                  use stdio (the default)
  --mcp [<url>:<port_id>]  use Streamable HTTP (default https://localhost:8000)
  --sse [<url>:<port_id>]  use HTTP+SSE (default https://localhost:8000)

With a script, MCPTester starts that server itself. Without one, --mcp and
--sse connect to a server that is already running at the address."""


@dataclass
class Options:
    script: str | None = None
    server_args: list[str] = field(default_factory=list)
    port: int = DEFAULT_PORT  # the web page's port
    transport: str = "stdio"  # "stdio", "mcp" or "sse"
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
    or `--port 8088`. Any other arguments are passed on to the server script.
    """
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE)
        sys.exit(0 if argv else 2)

    options = Options()
    chosen: list[str] = []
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
            elif options.script is None and not arg.startswith("-"):
                options.script = arg
            else:
                options.server_args.append(arg)

        if len(chosen) > 1:
            raise ValueError("choose only one of --stdio, --mcp and --sse")
        if chosen:
            options.transport = chosen[0]
        if options.transport != "stdio":
            options.url, options.scheme_assumed = server_url(
                address or f"localhost:{DEFAULT_SERVER_PORT}", options.transport
            )
            target = urlsplit(options.url)
            if target.hostname in LOCAL_HOSTS and target.port == options.port:
                raise ValueError(
                    f"the web page and the MCP server can't both use port {options.port}; "
                    "change port.id or the server address"
                )
    except ValueError as exc:
        sys.exit(f"{exc}\n\n{USAGE}")

    if options.script is None:
        if options.transport == "stdio":
            sys.exit(f"stdio needs an MCP server script to start\n\n{USAGE}")
        if options.server_args:
            sys.exit(f"unknown arguments: {' '.join(options.server_args)}\n\n{USAGE}")
    elif not os.path.isfile(options.script):
        sys.exit(f"MCP server program not found: {options.script}")
    return options


# ---------------------------------------------------------------------------
# HTTP servers: starting them and finding out how they answer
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


def local_tls_context(url: str, script: str | None) -> ssl.SSLContext | None:
    """Trust the self-signed certificate that mcpserver.py makes for localhost.

    It is trusted for local addresses only. Certificate checks stay on.
    """
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in LOCAL_HOSTS:
        return None
    folders = {os.path.dirname(os.path.abspath(f)) for f in (__file__, script) if f}
    certs = [os.path.join(folder, ".certs", "localhost.pem") for folder in folders]
    certs = [cert for cert in certs if os.path.isfile(cert)]
    if not certs:
        return None
    context = ssl.create_default_context()
    for cert in certs:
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
        self._process: subprocess.Popen | None = None  # an HTTP server we started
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
            self._prepare_http_server()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self._task = asyncio.run_coroutine_threadsafe(self._run(), self.loop)
        self._ready.wait()
        if self._startup_error:
            raise self._startup_error

    def _command(self, *transport_args: str) -> list[str]:
        """The command line that starts the server script."""
        script = self.options.script
        # Python servers are started with this same interpreter (the uv
        # venv, which has the `mcp` package installed).
        launcher = [sys.executable, script] if script.endswith(".py") else [script]
        return [*launcher, *transport_args, *self.options.server_args]

    def _prepare_http_server(self) -> None:
        """Make sure a server is listening at the address, starting the script if needed."""
        flag = f"--{self.options.transport}"
        if is_listening(self.url):
            if self.options.script:
                print(f"A server is already running at {self.url}, so MCPTester uses that one "
                      f"and does not start {self.options.script}.")
        elif not self.options.script:
            raise ConnectionError(
                f"nothing is listening at {self.url}. Start the server first, "
                "or put its script on the command line"
            )
        else:
            # No stdin: a script that only knows stdio then exits instead of waiting.
            # Own session: Ctrl+C reaches MCPTester only, which then stops the server in order.
            self._process = subprocess.Popen(
                self._command(flag, self.url), stdin=subprocess.DEVNULL, start_new_session=True
            )
            deadline = time.monotonic() + SERVER_START_TIMEOUT_SECONDS
            while not is_listening(self.url):
                if self._process.poll() is not None:
                    raise ConnectionError(
                        f"the server script stopped before it opened {self.url}. "
                        f"It may not support {flag}; try --stdio"
                    )
                if time.monotonic() > deadline:
                    raise TimeoutError(
                        f"the server script did not open {self.url}. It may not support {flag}; "
                        "try --stdio"
                    )
                time.sleep(0.1)

        # Most local servers have no certificate and only answer http.
        if (self.options.scheme_assumed and urlsplit(self.url).hostname in LOCAL_HOSTS
                and not speaks_tls(self.url)):
            self.url = self.url.replace("https://", "http://", 1)
            print(f"The server does not answer https, so MCPTester uses {self.url}")

    def _open_transport(self):
        """The mcp client for the chosen transport, as an async context manager."""
        if self.options.transport == "stdio":
            command, *args = self._command()
            return stdio_client(StdioServerParameters(command=command, args=args, env=dict(os.environ)))

        tls = local_tls_context(self.url, self.options.script)
        if self.options.transport == "mcp":
            client = None
            if tls is not None:
                # Same timeouts as the mcp package: long reads, because streams stay open.
                client = httpx.AsyncClient(verify=tls, timeout=httpx.Timeout(30, read=300))
            # A server we started is stopped anyway, so only end the session on other servers.
            return streamable_http_client(
                self.url, http_client=client, terminate_on_close=self._process is None
            )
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
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._process.kill()


def _dump(model: Any) -> dict[str, Any]:
    """Pydantic model -> JSON-ready dict using MCP's camelCase wire names."""
    return model.model_dump(mode="json", by_alias=True, exclude_none=True)


# ---------------------------------------------------------------------------
# Web server
# ---------------------------------------------------------------------------

def make_handler(conn: MCPConnection, server_name: str):
    page = PAGE_TEMPLATE.replace("__TITLE__", escape(f"MCP Server {server_name}"))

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


PAGE_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
  /* Dim blue page background; white cards sit on top of it. */
  body { font-family: system-ui, sans-serif; margin: 0; background: #d9e3f0; color: #1d2330; font-size: 13px; }
  header { background: #1f3a5f; color: #fff; padding: 8px 16px; display: flex; align-items: baseline; gap: 14px; }
  header h1 { margin: 0; font-size: 18px; }
  header p { margin: 0; opacity: .75; font-size: 12px; }
  main { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 12px;
    max-width: 1500px; margin: 0 auto 12px; padding: 0 12px; align-items: start; }
  @media (max-width: 900px) { main { grid-template-columns: minmax(0, 1fr); gap: 0; } }
  @media (max-width: 520px) { .field { grid-template-columns: minmax(0, 1fr); gap: 2px; } .actions { margin-left: 0; } }
  h2.section { font-size: 12px; text-transform: uppercase; letter-spacing: .06em; color: #34496a;
    margin: 10px 0 5px; font-family: system-ui, sans-serif; }
  .tool { background: #fff; border: 1px solid #c3d0e2; border-radius: 6px; padding: 7px 10px; margin-bottom: 6px; }
  .tool h2 { margin: 0; font-size: 14px; font-family: ui-monospace, monospace; }
  .desc { margin: 0 0 5px; color: #4a5263; white-space: pre-wrap; font-size: 12px; }
  /* Two-column rows: label on the left, input or output box on the right. */
  .field { display: grid; grid-template-columns: 120px minmax(0, 1fr); gap: 8px; align-items: start; margin-bottom: 3px; }
  .field label, .output-label { font-weight: 600; font-size: 12px; padding-top: 3px; overflow-wrap: anywhere; }
  .field .hint { display: block; font-weight: 400; color: #6b7385; font-size: 10px; }
  .actions { margin: 2px 0 3px 128px; }
  form > p.none { margin: 0 0 3px; }
  input[type=text], input[type=number], textarea, select {
    width: 100%; box-sizing: border-box; padding: 3px 6px; border: 1px solid #b9c5d6;
    border-radius: 4px; font: inherit; font-size: 13px; }
  textarea { font-family: ui-monospace, monospace; }
  button { background: #2f6fed; color: #fff; border: 0; border-radius: 4px; padding: 3px 12px;
    font-size: 12px; cursor: pointer; }
  button:disabled { background: #9db7ef; cursor: wait; }
  .output { min-height: 22px; box-sizing: border-box; background: #eef2f8; border: 1px solid #d3dbe7; border-radius: 4px;
    padding: 3px 7px; white-space: pre-wrap; font-family: ui-monospace, monospace; font-size: 12px; }
  .output.error { background: #fdecec; border-color: #f1b5b5; color: #8a1c1c; }
  .uri { font-family: ui-monospace, monospace; font-size: 11px; color: #2f6fed; margin: 0 0 2px; word-break: break-all; }
  .badge { display: inline-block; font-size: 10px; font-weight: 600; background: #e8eefc; color: #2f5bc4;
    border-radius: 3px; padding: 0 5px; margin-left: 6px; vertical-align: middle; font-family: system-ui, sans-serif; }
  .msg { border-left: 3px solid #c5cbd5; padding: 2px 0 2px 8px; margin: 0 0 5px; }
  .msg:last-child { margin-bottom: 0; }
  .msg.user { border-color: #2f6fed; } .msg.assistant { border-color: #1e9e6a; }
  .role { font-family: system-ui, sans-serif; font-size: 10px; font-weight: 700; text-transform: uppercase;
    letter-spacing: .05em; color: #6b7385; }
  .none { color: #6b7385; font-style: italic; font-size: 12px; }
</style>
</head>
<body>
<header><h1>__TITLE__</h1><p id="summary">Loading tools…</p></header>
<main>
  <div class="panel" id="left-panel">
    <h2 class="section">Prompts</h2>
    <div id="prompts"></div>
    <h2 class="section">Resources</h2>
    <div id="resources"></div>
  </div>
  <div class="panel" id="right-panel">
    <h2 class="section">Tools</h2>
    <div id="tools"></div>
  </div>
</main>
<script>
const el = (tag, props = {}, ...kids) => {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids); return e;
};

function typeOf(schema) {
  let t = schema.type;
  if (Array.isArray(t)) t = t.find(x => x !== "null") || t[0];
  if (!t && schema.anyOf) t = (schema.anyOf.find(s => s.type && s.type !== "null") || {}).type;
  return t || "string";
}

function makeInput(name, schema) {
  const t = typeOf(schema);
  let input;
  if (schema.enum) {
    input = el("select");
    for (const v of schema.enum) input.append(el("option", { value: JSON.stringify(v), textContent: String(v) }));
  } else if (t === "boolean") {
    input = el("select");
    input.append(el("option", { value: "true", textContent: "true" }),
                 el("option", { value: "false", textContent: "false" }));
    if (schema.default !== undefined) input.value = String(schema.default);
  } else if (t === "object" || t === "array") {
    input = el("textarea", { rows: 3, placeholder: t === "array" ? '["a", "b"]' : '{"key": "value"}' });
  } else {
    input = el("input", { type: (t === "number" || t === "integer") ? "number" : "text" });
    if (t === "number") input.step = "any";
  }
  if (schema.default !== undefined && !schema.enum && t !== "boolean")
    input.value = typeof schema.default === "object" ? JSON.stringify(schema.default) : schema.default;
  input.dataset.arg = name;
  input.dataset.type = t;
  if (schema.enum) input.dataset.enum = "1";
  return input;
}

function readValue(input) {
  const raw = input.value;
  if (input.dataset.enum) return JSON.parse(raw);
  switch (input.dataset.type) {
    case "integer": return parseInt(raw, 10);
    case "number": return parseFloat(raw);
    case "boolean": return raw === "true";
    case "object": case "array": return JSON.parse(raw);
    default: return raw;
  }
}

function formatResult(result) {
  const parts = [];
  for (const c of result.content || []) {
    if (c.type === "text") parts.push(c.text);
    else if (c.type === "image") parts.push(`[image ${c.mimeType}, ${c.data.length} base64 chars]`);
    else if (c.type === "resource") parts.push(c.resource.text ?? `[resource ${c.resource.uri}]`);
    else parts.push(JSON.stringify(c, null, 2));
  }
  if (result.structuredContent !== undefined) {
    // Only show structured output when the tool sent no other content.
    if (!parts.length) parts.push(JSON.stringify(result.structuredContent, null, 2));
  }
  return parts.join("\n\n") || "(empty result)";
}

function renderTool(tool) {
  const schema = tool.inputSchema || {};
  const props = schema.properties || {};
  const required = new Set(schema.required || []);
  const form = el("form");
  const names = Object.keys(props);
  if (!names.length) form.append(el("p", { className: "none", textContent: "This tool takes no arguments." }));
  for (const name of names) {
    const p = props[name];
    const hint = [typeOf(p), required.has(name) ? "required" : "optional", p.description].filter(Boolean).join(" · ");
    form.append(el("div", { className: "field" },
      el("label", {}, name + " ", el("span", { className: "hint", textContent: "(" + hint + ")" })),
      makeInput(name, p)));
  }
  const button = el("button", { type: "submit", textContent: "Call " + tool.name });
  const output = el("div", { className: "output" });
  form.append(el("div", { className: "actions" }, button),
    el("div", { className: "field" }, el("div", { className: "output-label", textContent: "Result" }), output));

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const args = {};
    try {
      for (const input of form.querySelectorAll("[data-arg]")) {
        if (input.value === "" && !required.has(input.dataset.arg)) continue;
        const v = readValue(input);
        if (typeof v === "number" && Number.isNaN(v)) throw new Error(`"${input.dataset.arg}" must be a number`);
        args[input.dataset.arg] = v;
      }
    } catch (e) {
      output.className = "output error"; output.textContent = "Input error: " + e.message; return;
    }
    button.disabled = true; output.className = "output"; output.textContent = "Calling…";
    try {
      const r = await fetch("/api/call", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: tool.name, arguments: args }) });
      const data = await r.json();
      if (!data.ok) { output.className = "output error"; output.textContent = data.error; }
      else {
        output.className = data.result.isError ? "output error" : "output";
        output.textContent = (data.result.isError ? "Tool reported an error:\n" : "") + formatResult(data.result);
      }
    } catch (e) {
      output.className = "output error"; output.textContent = "Request failed: " + e.message;
    } finally { button.disabled = false; }
  });

  return el("section", { className: "tool" },
    el("h2", { textContent: tool.name }),
    el("p", { className: "desc", textContent: tool.description || "(no description)" }),
    form);
}

function formatContents(result) {
  const parts = [];
  for (const c of result.contents || []) {
    const head = `[${c.uri}${c.mimeType ? " · " + c.mimeType : ""}]`;
    if (c.text !== undefined) parts.push(head + "\n" + c.text);
    else if (c.blob !== undefined) parts.push(head + `\n(binary data, ${c.blob.length} base64 chars)`);
    else parts.push(JSON.stringify(c, null, 2));
  }
  return parts.join("\n\n") || "(empty resource)";
}

// Variable names in a URI template such as "greeting://{name}" or "{+path}{?q,lang}".
function templateVars(tpl) {
  const names = [];
  for (const m of tpl.matchAll(/\{([^}]+)\}/g))
    for (const v of m[1].replace(/^[+#./;?&]/, "").split(","))
      names.push(v.replace(/[*]$|:\d+$/, ""));
  return [...new Set(names)];
}

function expandTemplate(tpl, values) {
  return tpl.replace(/\{([^}]+)\}/g, (_, expr) => {
    const op = /^[+#./;?&]/.test(expr) ? expr[0] : "";
    const vars = expr.slice(op.length).split(",").map(v => v.replace(/[*]$|:\d+$/, ""));
    const enc = op === "+" || op === "#" ? encodeURI : encodeURIComponent;
    if (op === "?" || op === "&") {
      const q = vars.filter(v => values[v] !== "").map(v => `${v}=${enc(values[v])}`);
      return q.length ? op + q.join("&") : "";
    }
    const sep = { ".": ".", "/": "/", ";": ";" }[op] || ",";
    const prefix = { "#": "#", ".": ".", "/": "/", ";": ";" }[op] || "";
    return prefix + vars.map(v => enc(values[v] ?? "")).join(sep);
  });
}

function renderResource(res, isTemplate) {
  const uri = isTemplate ? res.uriTemplate : res.uri;
  const vars = isTemplate ? templateVars(uri) : [];
  const form = el("form");
  for (const v of vars)
    form.append(el("div", { className: "field" },
      el("label", {}, v + " ", el("span", { className: "hint", textContent: "(template parameter)" })),
      Object.assign(el("input", { type: "text" }), { name: v })));
  const button = el("button", { type: "submit", textContent: "Read resource" });
  const output = el("div", { className: "output" });
  form.append(el("div", { className: "actions" }, button),
    el("div", { className: "field" }, el("div", { className: "output-label", textContent: "Contents" }), output));

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const values = {};
    for (const v of vars) values[v] = form.querySelector(`[name="${CSS.escape(v)}"]`).value;
    const missing = vars.filter(v => values[v] === "");
    if (missing.length && !uri.includes("{?")) {
      output.className = "output error"; output.textContent = "Please fill in: " + missing.join(", "); return;
    }
    const target = isTemplate ? expandTemplate(uri, values) : uri;
    button.disabled = true; output.className = "output"; output.textContent = "Reading " + target + " …";
    try {
      const r = await fetch("/api/read", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ uri: target }) });
      const data = await r.json();
      if (!data.ok) { output.className = "output error"; output.textContent = data.error; }
      else { output.className = "output"; output.textContent = formatContents(data.result); }
    } catch (e) {
      output.className = "output error"; output.textContent = "Request failed: " + e.message;
    } finally { button.disabled = false; }
  });

  const title = el("h2", { textContent: res.name || uri });
  title.append(el("span", { className: "badge", textContent: isTemplate ? "template" : "resource" }));
  return el("section", { className: "tool" },
    title,
    el("p", { className: "uri", textContent: uri + (res.mimeType ? "  ·  " + res.mimeType : "") }),
    el("p", { className: "desc", textContent: res.description || "(no description)" }),
    form);
}

function contentText(c) {
  if (c.type === "text") return c.text;
  if (c.type === "image" || c.type === "audio") return `[${c.type} ${c.mimeType}, ${c.data.length} base64 chars]`;
  if (c.type === "resource") return c.resource.text ?? `[resource ${c.resource.uri}]`;
  if (c.type === "resource_link") return `[link ${c.uri}]`;
  return JSON.stringify(c, null, 2);
}

function renderPrompt(prompt) {
  const args = prompt.arguments || [];
  const form = el("form");
  if (!args.length) form.append(el("p", { className: "none", textContent: "This prompt takes no arguments." }));
  for (const a of args) {
    const hint = [a.required ? "required" : "optional", a.description].filter(Boolean).join(" · ");
    form.append(el("div", { className: "field" },
      el("label", {}, a.name + " ", el("span", { className: "hint", textContent: "(" + hint + ")" })),
      Object.assign(el("textarea", { rows: 2 }), { name: a.name })));
  }
  const button = el("button", { type: "submit", textContent: "Get prompt" });
  const output = el("div", { className: "output" });
  form.append(el("div", { className: "actions" }, button),
    el("div", { className: "field" }, el("div", { className: "output-label", textContent: "Messages" }), output));

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const values = {};
    const missing = [];
    for (const a of args) {
      const v = form.querySelector(`[name="${CSS.escape(a.name)}"]`).value;
      if (v !== "") values[a.name] = v; else if (a.required) missing.push(a.name);
    }
    if (missing.length) {
      output.className = "output error"; output.textContent = "Please fill in: " + missing.join(", "); return;
    }
    button.disabled = true; output.className = "output"; output.textContent = "Getting prompt…";
    try {
      const r = await fetch("/api/prompt", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: prompt.name, arguments: values }) });
      const data = await r.json();
      output.textContent = "";
      if (!data.ok) { output.className = "output error"; output.textContent = data.error; return; }
      output.className = "output";
      if (data.result.description) output.append(el("p", { className: "none", textContent: data.result.description }));
      for (const m of data.result.messages || [])
        output.append(el("div", { className: "msg " + m.role },
          el("div", { className: "role", textContent: m.role }),
          el("div", { textContent: contentText(m.content) })));
      if (!(data.result.messages || []).length) output.textContent = "(no messages)";
    } catch (e) {
      output.className = "output error"; output.textContent = "Request failed: " + e.message;
    } finally { button.disabled = false; }
  });

  return el("section", { className: "tool" },
    el("h2", { textContent: prompt.name }),
    el("p", { className: "desc", textContent: prompt.description || "(no description)" }),
    form);
}

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

fetch("/api/tools").then(r => r.json()).then(data => {
  const resources = data.resources || [], templates = data.resourceTemplates || [];
  document.getElementById("summary").textContent =
    `${plural(data.tools.length, "tool")}, ${plural(resources.length, "resource")}, ` +
    `${plural(templates.length, "resource template")}, ${plural((data.prompts || []).length, "prompt")}`;
  const tools = document.getElementById("tools");
  for (const t of data.tools) tools.append(renderTool(t));
  if (!data.tools.length) tools.append(el("p", { className: "none", textContent: "This server has no tools." }));
  const box = document.getElementById("resources");
  for (const r of resources) box.append(renderResource(r, false));
  for (const t of templates) box.append(renderResource(t, true));
  if (!resources.length && !templates.length)
    box.append(el("p", { className: "none", textContent: "This server has no resources." }));
  const pbox = document.getElementById("prompts");
  for (const p of data.prompts || []) pbox.append(renderPrompt(p));
  if (!(data.prompts || []).length)
    pbox.append(el("p", { className: "none", textContent: "This server has no prompts." }));
}).catch(e => { document.getElementById("summary").textContent = "Could not load tools: " + e.message; });
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------

# Ctrl+C, a stop button and a closed terminal. Windows has no SIGHUP.
STOP_SIGNALS = [getattr(signal, n) for n in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, n)]


def _raise_interrupt(signum, frame):
    # uv passes the signal on, so it can arrive twice. The second one must not
    # break off the shutdown, or the server we started would be left running.
    for stop_signal in STOP_SIGNALS:
        signal.signal(stop_signal, signal.SIG_IGN)
    raise KeyboardInterrupt


def main() -> None:
    options = parse_args(sys.argv[1:])
    server_name = os.path.basename(options.script) if options.script else options.url

    for stop_signal in STOP_SIGNALS:
        signal.signal(stop_signal, _raise_interrupt)

    print(f"Connecting to MCP server {server_name} over {TRANSPORT_NAMES[options.transport]} ...")
    conn = MCPConnection(options)
    try:
        try:
            conn.start()
        except Exception as exc:
            sys.exit(f"Could not connect to {server_name}: {describe_error(exc)}")
        if conn.url:
            print(f"Connected to {conn.url}")
        serve(conn, server_name, options.port)
    except KeyboardInterrupt:
        print("\nStopping ...")
    finally:
        conn.close()


def serve(conn: MCPConnection, server_name: str, port: int) -> None:
    """Print what the server offers, then run the web page until interrupted."""
    print(f"Found {len(conn.tools)} tool(s):")
    for tool in conn.tools:
        print(f"  - {tool['name']}: {tool.get('description', '')}")
        print(f"      input schema: {json.dumps(tool.get('inputSchema', {}))}")

    httpd = ThreadingHTTPServer(("localhost", port), make_handler(conn, server_name))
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
