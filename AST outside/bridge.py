"""
bridge.py - connects an AI program on this computer with the AI Assistant for Data Analysis (docs/design/mcp-a2a.md, section 5).

The AI program starts it and talks to it over standard input and output (the Model Context Protocol). Each tool call becomes one request to
the app on 127.0.0.1. All checks are in the app: this file can be read and changed by its user, and a changed copy gains nothing.

It takes from its environment:
    AST_OUTSIDE_TOKEN      the access token from the Account page
    AST_PORT               where the app listens, when it is not 8000
    AST_WEB_PORT           where its pages are, when it is not 3000

It imports nothing from the app, connects to nothing but 127.0.0.1, and writes no file.
"""
import http.client
import json
import os
import sys
from functools import partial

import anyio
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from tools import ADDS, INSTRUCTIONS, NAME, TOOLS

HERE = "127.0.0.1"
WAIT_S = 60
MOST_BYTES = 1_000_000

NOT_RUNNING = "The app is not running on this computer. Start it, then try again."
NO_TOKEN = "There is no access token in the settings of this program. Make one on the Account page of the app."
NOT_UNDERSTOOD = "The app did not accept these fields. Look at the description of the tool and try again."
NO_ANSWER = "The app could not answer. Try again in a moment, or open the app."
TOO_SLOW = "The app took too long to answer. Ask for less, or open the app."
UNKNOWN = "There is no such tool."


class Failed(Exception):
    """str(e) is written for the person who uses the AI program."""


def _port(name: str, usual: int) -> int:
    given = os.environ.get(name, "")
    return int(given) if given.isascii() and given.isdigit() and 0 < int(given) < 65536 else usual


def _with_links(result: dict) -> dict:
    """The app gives links as paths. Only the fields of the app itself are links, never a text from a file."""
    pages = f"http://localhost:{_port('AST_WEB_PORT', 3000)}"
    for part in (result, *(result.get("answers") or [])):
        if isinstance(part, dict) and isinstance(part.get("page"), str) and part["page"].startswith("/"):
            part["page"] = pages + part["page"]
    return result


def ask(path: str, fields: dict) -> dict:
    """One request to the app. http.client uses no proxy and follows no other address."""
    token = os.environ.get("AST_OUTSIDE_TOKEN", "").strip()
    if not token or not token.isascii() or not token.isprintable():
        raise Failed(NO_TOKEN)
    link = http.client.HTTPConnection(HERE, _port("AST_PORT", 8000), timeout=WAIT_S)
    try:
        link.request("POST", path, json.dumps(fields).encode(), {"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
        got = link.getresponse()
        text = got.read(MOST_BYTES + 1)
        said = json.loads(text) if len(text) <= MOST_BYTES else None
    except ConnectionRefusedError:
        raise Failed(NOT_RUNNING) from None
    except TimeoutError:
        raise Failed(TOO_SLOW) from None
    except (OSError, http.client.HTTPException, ValueError):
        raise Failed(NO_ANSWER) from None
    finally:
        link.close()
    if got.status == 422:
        raise Failed(NOT_UNDERSTOOD)
    if not isinstance(said, dict):
        raise Failed(NO_ANSWER)
    if got.status != 200 or said.get("success") is not True:
        why = said.get("error") or said.get("detail")
        raise Failed(why if isinstance(why, str) and got.status in (200, 401, 403, 429, 503) else NO_ANSWER)
    said.pop("success")
    return _with_links(said)


async def list_tools(_context, _params) -> types.ListToolsResult:
    reads = {name: types.ToolAnnotations(read_only_hint=name not in ADDS, destructive_hint=False, open_world_hint=False) for name in TOOLS}
    return types.ListToolsResult(tools=[types.Tool(name=name, title=title, description=text, input_schema=fields, annotations=reads[name])
                                        for name, (title, _, text, fields) in TOOLS.items()])


async def call_tool(_context, params) -> types.CallToolResult:
    tool = TOOLS.get(params.name)
    try:
        if tool is None:
            raise Failed(UNKNOWN)
        result = await anyio.to_thread.run_sync(partial(ask, tool[1], params.arguments or {}), abandon_on_cancel=True)
        return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False).encode("utf-8", "replace").decode())])
    except Failed as e:
        return types.CallToolResult(content=[types.TextContent(type="text", text=str(e))], is_error=True)
    except Exception as e:                              # its text could hold more than a person should see
        print(f"[bridge] {type(e).__name__}", file=sys.stderr, flush=True)
        return types.CallToolResult(content=[types.TextContent(type="text", text=NO_ANSWER)], is_error=True)


server = Server(NAME, version="1", instructions=INSTRUCTIONS, on_list_tools=list_tools, on_call_tool=call_tool)


async def main() -> None:
    async with stdio_server() as (reading, writing):
        sys.stdout = sys.stderr                         # a stray print would otherwise wait in the buffer and break the connection at the end
        await server.run(reading, writing, server.create_initialization_options())


if __name__ == "__main__":
    anyio.run(main)
