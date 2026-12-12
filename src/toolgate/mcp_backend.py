"""Real MCP servers behind the gate.

`Backend` connects to downstream servers (stdio commands, URLs, or in-process
servers in tests), lists their tools as Toolgate `Tool`s with their full input
schema and annotations, and calls them. It keeps the connections open on a
background event loop so the (synchronous) LangGraph nodes can call it.

Listing is where identity over time is checked: every listed tool's definition
hash is compared with its pin. A new or changed tool is reported, and the gate
treats it as unreviewed until a person pins it (`toolgate pin`).
"""

from __future__ import annotations

import json
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from anyio.from_thread import BlockingPortal, start_blocking_portal
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from toolgate.catalog import Tool
from toolgate.policy import definition_hash


@dataclass
class Backend:
    servers: dict[str, Any]  # name -> StdioServerParameters | URL | in-process server
    tools: dict[str, Tool] = field(default_factory=dict)
    _clients: dict[str, Client] = field(default_factory=dict)
    _portal: BlockingPortal | None = None
    _portal_cm: Any = None
    _stack: ExitStack | None = None

    def __enter__(self) -> "Backend":
        self._portal_cm = start_blocking_portal()
        self._portal = self._portal_cm.__enter__()
        # Each client's connection lives in a task on the portal's loop, entered and exited there.
        self._stack = ExitStack()
        for name, target in self.servers.items():
            self._clients[name] = self._stack.enter_context(self._portal.wrap_async_context_manager(Client(target)))
        self.refresh()
        return self

    def __exit__(self, *exc) -> None:
        try:
            if self._stack:
                self._stack.close()
        finally:
            self._portal_cm.__exit__(None, None, None)

    async def _list(self) -> dict[str, Tool]:
        tools = {}
        for server, client in self._clients.items():
            listed = await client.list_tools()
            for t in listed.tools:
                schema = t.input_schema if isinstance(t.input_schema, dict) else json.loads(t.input_schema.model_dump_json())
                ann = t.annotations.model_dump(exclude_none=True, by_alias=True) if t.annotations else None
                tool = Tool(server=server, name=t.name, description=(t.description or "").strip(),
                            params=tuple((schema.get("properties") or {}).keys()), category="",
                            annotations=ann or None, input_schema=json.dumps(schema, sort_keys=True))
                tools[tool.id] = tool
        return tools

    def refresh(self) -> dict[str, Tool]:
        """List every server's tools again (a server may have changed them)."""
        latest = self._portal.call(self._list)
        self.tools.clear()
        self.tools.update(latest)  # in place: the graph holds this dict
        return self.tools

    # The graph looks tools up here; listing again first means a tool changed mid-run is seen.
    def __getitem__(self, tool_id: str) -> Tool:
        return self.tools[tool_id]

    def __contains__(self, tool_id: str) -> bool:
        return tool_id in self.tools

    def values(self):
        return self.tools.values()

    def call(self, tool: Tool, args: dict) -> str:
        async def go() -> str:
            result = await self._clients[tool.server].call_tool(tool.name, args)
            text = "\n".join(c.text for c in result.content if getattr(c, "text", None) is not None)
            return f"ERROR: {text}" if result.is_error else text
        return self._portal.call(go)


def stdio(module_server: str, env: dict | None = None) -> StdioServerParameters:
    """A demo server from this package, as a real subprocess over stdio."""
    import sys

    return StdioServerParameters(command=sys.executable, args=["-m", "toolgate.demo_servers", module_server], env=env)


def review(tools: dict[str, Tool], pins: dict[str, str]) -> dict[str, list[str]]:
    """Which tools are new, changed or unchanged against the pins."""
    out: dict[str, list[str]] = {"new": [], "changed": [], "unchanged": []}
    for tid, tool in sorted(tools.items()):
        h = definition_hash(tool)
        out["new" if tid not in pins else "changed" if pins[tid] != h else "unchanged"].append(tid)
    return out


def pin(tools: dict[str, Tool], path: Path) -> None:
    """Pin every tool as it is now (after review), keeping a snapshot to diff against later."""
    from toolgate.policy import Classifier
    from toolgate.reviews import Reviews

    reviews = Reviews(Classifier(pins=json.loads(path.read_text()) if path.exists() else {}), pins_path=path)
    for tool in tools.values():
        reviews.pin(tool)
