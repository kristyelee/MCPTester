# From Claude Academy [academy.claude.com], Building With The Claude API - Model Context Protocol

import argparse
import ipaddress
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from mcp.server import FastMCP

#from fastmcp import FastMCP
#from fastmcp.dependencies import CurrentContext
#from fastmcp.server.context import Context
#from mcp.types import SamplingMessage, TextContent

mcp = FastMCP("DocumentMCP", log_level="ERROR")
#mcp = FastMCP("DocumentMCP")

docs = {
    "deposition.md": "This deposition covers the testimony of Angela Smith, P.E.",
    "report.pdf": "The report details the state of a 20m condenser tower.",
    "financials.docx": "These financials outline the project's budget and expenditures.",
    "outlook.pdf": "This document presents the projected future performance of the system.",
    "plan.md": "The plan outlines the steps for the project's implementation.",
    "spec.txt": "These specifications define the technical requirements for the equipment.",
}

# TODO: Write a tool to read a doc
# TODO: Write a tool to edit a doc
from pydantic import Field
from mcp.server.fastmcp.prompts import base

@mcp.tool(
    name="read_doc_contents",
    description="Read the contents of a document and return it as a string.",
)
def read_document(
    doc_id: str = Field(description="Id of the document to read"),
):
    if doc_id not in docs:
        raise ValueError(f"Doc with id {doc_id} not found")

    return docs[doc_id]


@mcp.tool(
    name="edit_document",
    description="Edit a document by replacing a string in the documents content with a new string",
)
def edit_document(
    doc_id: str = Field(description="Id of the document that will be edited"),
    old_str: str = Field(
        description="The text to replace. Must match exactly, including whitespace"
    ),
    new_str: str = Field(
        description="The new text to insert in place of the old text"
    ),
):
    if doc_id not in docs:
        raise ValueError(f"Doc with id {doc_id} not found")

    docs[doc_id] = docs[doc_id].replace(old_str, new_str)

# TODO: Write a resource to return all doc id's
# TODO: Write a resource to return the contents of a particular doc

@mcp.resource("docs://documents", mime_type="application/json")
def list_docs() -> list[str]:
    return list(docs.keys())


@mcp.resource("docs://documents/{doc_id}", mime_type="text/plain")
def fetch_doc(doc_id: str) -> str:
    if doc_id not in docs:
        raise ValueError(f"Doc with id {doc_id} not found")
    return docs[doc_id]

# TODO: Write a prompt to rewrite a doc in markdown format
# TODO: Write a prompt to summarize a doc

@mcp.prompt(
    name="format",
    description="Rewrites the contents of the document in Markdown format.",
)
def format_document(
    doc_id: str = Field(description="Id of the document to format"),
) -> list[base.Message]:
    prompt = f"""
    Your goal is to reformat a document to be written with markdown syntax.

    The id of the document you need to reformat is:
    <document_id>
    {doc_id}
    </document_id>

    Add in headers, bullet points, tables, etc as necessary. Feel free to add in extra text, but don't change the meaning of the report.
    Use the 'edit_document' tool to edit the document. After the document has been edited, respond with the final version of the doc. Don't explain your changes.
    """

    return [base.UserMessage(prompt)]


# --- Transports ----------------------------------------------------------
# Same options as mcpserver.py:
#   --stdio                  use stdio (the default)
#   --mcp [<url>:<port_id>]  use Streamable HTTP (default https://localhost:8000)
#   --sse [<url>:<port_id>]  use HTTP+SSE (default https://localhost:8000)

DEFAULT_ADDRESS = "https://localhost:8000"
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
CERT_FOLDER = Path(__file__).resolve().parent.parent / ".certs"  # shared with mcpobserver.py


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

    if host not in LOCAL_HOSTS:
        # The default only accepts requests addressed to localhost.
        mcp.settings.transport_security = None
    if transport == "mcp":
        mcp.settings.streamable_http_path = path
        app = mcp.streamable_http_app()
    else:
        mcp.settings.sse_path = path
        app = mcp.sse_app()

    shown_host = f"[{host}]" if ":" in host else host
    print(f"Serving MCP at {parts.scheme}://{shown_host}:{port}{path}", flush=True)
    uvicorn.run(app, host=host, port=port, log_level="error", timeout_graceful_shutdown=2, **tls)


def main() -> None:
    parser = argparse.ArgumentParser(description="Document MCP server")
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
