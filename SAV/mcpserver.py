# Author: Kristy Lee
# Generated with Claude Code 2.1.348 (Claude Opus 5.5)

"""SAMPLE MCP server for trying out MCPTester.

Replace this with your own MCP server program, or point mcptester.py at any
other server script. Run it through the tester with:

    uv run mcptester.py mcpserver.py port.id=8088
"""

from datetime import datetime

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
    return '{"app": "MCPTester sample", "version": "1.0", "debug": false}'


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


if __name__ == "__main__":
    mcp.run()  # stdio transport
