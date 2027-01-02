# Author: Kristy Lee
# Generated with Claude Code 2.1.358 (Claude Opus 5.6)

"""SAMPLE MCP server for trying out MCPObserver.

Replace this with your own MCP server program, or point mcpobserver.py at any
other server script. Run it through the tester with:

    uv run mcpobserver.py --stdio mcpserver.py

For the HTTP transports, start it on its own first and then run MCPObserver with
the same option and address:

    uv run mcpserver.py --stdio                    (the default)
    uv run mcpserver.py --mcp [<url>:<port_id>]    Streamable HTTP
    uv run mcpserver.py --sse [<url>:<port_id>]    HTTP+SSE

The address defaults to https://localhost:8000. Use http://localhost:8000 for
clients that do not accept this server's self-signed certificate.
"""

import argparse
import ipaddress
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

# Works with both versions of the mcp package: 1.x calls the server class
# FastMCP, 2.x renamed it to MCPServer.
try:
    from mcp.server.fastmcp import FastMCP as MCPServer
    from mcp.server.fastmcp.prompts.base import AssistantMessage, UserMessage
except ImportError:
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.prompts.base import AssistantMessage, UserMessage

mcp = MCPServer("Sample MCP Server", log_level="ERROR")


@mcp.tool()
def add(a: float, b: float) -> float:
    """Add two numbers and return the sum."""
    return a + b

@mcp.tool()
def multiply(a: float, b: float) -> float:
    """Multiply two numbers and return the product."""
    return a * b


@mcp.tool()
def greet(name: str, excited: bool = False) -> str:
    """Return a greeting for the given name."""
    return f"Hello, {name}{'!' if excited else '.'}"


@mcp.tool()
def word_count(text: str) -> dict:
    """Count the words and characters in a piece of text."""
    return {"words": len(text.split()), "characters": len(text)}


@mcp.tool()
def current_time() -> str:
    """Return the current local date and time."""
    return datetime.now().isoformat(timespec="seconds")


# --- Resources -----------------------------------------------------------

@mcp.resource("config://app", mime_type="application/json")
def app_config() -> str:
    """Sample app settings, returned as JSON."""
    return '{"app": "MCPObserver sample", "version": "1.0", "debug": false}'


@mcp.resource("notes://welcome", mime_type="text/plain")
def welcome_note() -> str:
    """A short welcome note."""
    return "Welcome to the sample MCP server. Try the tools above and the resources here."


@mcp.resource("greeting://{name}")
def greeting(name: str) -> str:
    """A personalised greeting. Fill in a name to read it."""
    return f"Hello, {name}! This text came from a resource template."


# --- Prompts -------------------------------------------------------------

@mcp.prompt()
def review_code(code: str, language: str = "Python") -> str:
    """Ask for a review of a piece of code."""
    return f"Please review this {language} code and point out any bugs or improvements:\n\n{code}"


@mcp.prompt()
def explain_topic(topic: str, audience: str = "a beginner") -> list:
    """A short conversation that asks for a topic to be explained simply."""
    return [
        UserMessage(f"Can you explain {topic} to {audience}?"),
        AssistantMessage("Sure. Would you like a short summary or a step-by-step explanation?"),
        UserMessage("Step by step, please, with one simple example."),
    ]


# --- Transports ----------------------------------------------------------

DEFAULT_ADDRESS = "https://localhost:8000"
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
CERT_FOLDER = Path(__file__).resolve().parent / ".certs"


def local_certificate() -> tuple[Path, Path]:
    """Return (certificate, key) for https on localhost, making them if needed.

    The certificate is self-signed and only valid for this computer.
    mcpobserver.py trusts it; browsers and other MCP clients do not.
    """
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    cert_file, key_file = CERT_FOLDER / "localhost.pem", CERT_FOLDER / "localhost-key.pem"
    now = datetime.now(timezone.utc)
    if cert_file.exists() and key_file.exists():
        cert = x509.load_pem_x509_certificate(cert_file.read_bytes())
        if cert.not_valid_after_utc > now + timedelta(days=1):
            return cert_file, key_file

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "MCPObserver localhost")])
    local_names = [x509.DNSName("localhost")] + [
        x509.IPAddress(ipaddress.ip_address(host)) for host in LOCAL_HOSTS[1:]
    ]
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName(local_names), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    CERT_FOLDER.mkdir(exist_ok=True)
    key_file.unlink(missing_ok=True)
    # Only the owner may read the private key.
    with os.fdopen(os.open(key_file, os.O_WRONLY | os.O_CREAT, 0o600), "wb") as f:
        f.write(key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ))
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_file, key_file


def run_http(transport: str, address: str) -> None:
    """Serve Streamable HTTP ("mcp") or HTTP+SSE ("sse") at the given address."""
    import uvicorn

    parts = urlsplit(address if "://" in address else f"https://{address}")
    if parts.scheme not in ("http", "https") or not parts.hostname:
        sys.exit(f"Not a server address: {address}")
    host = parts.hostname
    port = parts.port or 8000
    path = parts.path if parts.path not in ("", "/") else f"/{transport}"

    tls = {}
    if parts.scheme == "https":
        if host not in LOCAL_HOSTS:
            sys.exit(f"https is only set up for localhost here. Use http://{host}:{port} instead.")
        cert_file, key_file = local_certificate()
        tls = {"ssl_certfile": str(cert_file), "ssl_keyfile": str(key_file)}

    path_setting = "streamable_http_path" if transport == "mcp" else "sse_path"
    make_app = mcp.streamable_http_app if transport == "mcp" else mcp.sse_app
    if hasattr(mcp.settings, path_setting):  # mcp 1.x
        setattr(mcp.settings, path_setting, path)
        if host not in LOCAL_HOSTS:
            # The default only accepts requests addressed to localhost.
            mcp.settings.transport_security = None
        app = make_app()
    else:  # mcp 2.x
        app = make_app(**{path_setting: path, "host": host})

    shown_host = f"[{host}]" if ":" in host else host
    print(f"Serving MCP at {parts.scheme}://{shown_host}:{port}{path}", flush=True)
    uvicorn.run(app, host=host, port=port, log_level="error", timeout_graceful_shutdown=2, **tls)


def main() -> None:
    parser = argparse.ArgumentParser(description="Sample MCP server")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--stdio", action="store_true", help="use stdio (the default)")
    for flag, label in (("--mcp", "Streamable HTTP"), ("--sse", "HTTP+SSE")):
        group.add_argument(flag, nargs="?", const=DEFAULT_ADDRESS, metavar="<url>:<port_id>",
                           help=f"use {label} (default address {DEFAULT_ADDRESS})")
    args = parser.parse_args()

    if args.mcp:
        run_http("mcp", args.mcp)
    elif args.sse:
        run_http("sse", args.sse)
    else:
        mcp.run()  # stdio transport


if __name__ == "__main__":
    main()
