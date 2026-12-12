"""Toolgate as an MCP server: put it between any MCP client and the servers it uses.

The client (Claude Code, Claude Desktop, any agent) connects to Toolgate instead of
the real servers. Toolgate lists their tools as `server__tool`, and every call goes
through the same gate as the LangGraph runtime: profile, per-call checks, data
flow, pins. When a call needs a person, Toolgate asks through MCP elicitation, so
the question appears in the client's own UI. A client that can't ask gets a refusal.

    python -m toolgate.proxy config.json

config.json: {"servers": {"name": {"command": "...", "args": [...], "env": {...}}},
              "pins": "path/to/pins.json", "labels": ["path/to/labels.yaml"],
              "audit": "path/to/audit.jsonl", "review_queue": "path/to/review-queue.jsonl",
              "unattended_max_tier": "LOG"}   # LOG (default) or APPROVE; STRICT never runs unattended
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import sys
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

import mcp_types as types
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from mcp.server.lowlevel import Server

from toolgate.audit import AuditLog
from toolgate.catalog import Tool
from toolgate.dataflow import new_flow, observe, redact
from toolgate.ontology import Tier
from toolgate.policy import Classifier, Decision, decide, load_label_profiles, load_pins, preapproved
from toolgate.reviews import Reviews

log = logging.getLogger("toolgate")
SEP = "__"
APPROVAL_SCHEMA = {"type": "object", "properties": {
    "approve": {"type": "boolean", "title": "Run this call?"},
    "always": {"type": "boolean", "title": "Always allow this tool (as it is defined now)", "default": False},
    "pin": {"type": "boolean", "title": "Reviewed: trust this tool's definition from now on (pin it)", "default": False},
}, "required": ["approve"]}


def approval_message(d: Decision, args: dict) -> str:
    lines = [f"Toolgate: {d.tool_id} wants to run ({d.tier.name}).", f"Arguments: {json.dumps(args)[:500]}"]
    lines += [f"- {r}" for r in d.reasons]
    lines += [f"! {w}" for w in d.warnings]
    return "\n".join(lines)


class Gatekeeper:
    """Connections to the downstream servers, the session's data flow, and the approvals."""

    def __init__(self, servers: dict[str, Any], classifier: Classifier, audit: AuditLog | None = None,
                 reviews: Reviews | None = None, unattended_max_tier: Tier = Tier.LOG):
        self.servers, self.classifier, self.audit = servers, classifier, audit or AuditLog(None)
        self.reviews = reviews or Reviews(classifier)
        # When the client can't ask a person: run calls up to this tier, never STRICT (n, session 5 Q2).
        self.unattended_max_tier = min(unattended_max_tier, Tier.APPROVE)
        self.clients: dict[str, Client] = {}
        self.tools: dict[str, Tool] = {}
        self.flow = new_flow()
        self.approvals: dict[str, str] = {}
        self.stack = AsyncExitStack()

    async def start(self) -> None:
        for name, target in self.servers.items():
            self.clients[name] = await self.stack.enter_async_context(Client(target))
        await self.refresh()

    async def refresh(self) -> list[types.Tool]:
        listed = []
        self.tools.clear()
        for server, client in self.clients.items():
            for t in (await client.list_tools()).tools:
                ann = t.annotations.model_dump(exclude_none=True, by_alias=True) if t.annotations else None
                schema = t.input_schema
                tool = Tool(server=server, name=t.name, description=(t.description or "").strip(),
                            params=tuple((schema.get("properties") or {}).keys()), category="", annotations=ann or None,
                            input_schema=json.dumps(schema, sort_keys=True))
                self.tools[tool.id] = tool
                listed.append(types.Tool(name=f"{server}{SEP}{t.name}", description=t.description,
                                         inputSchema=schema, annotations=t.annotations))
        self.reviews.seen(self.tools.values())  # the review hook for new or changed tools
        return listed

    async def call(self, name: str, args: dict, ask, can_ask: bool = True) -> types.CallToolResult:
        await self.refresh()  # the definition as it is now
        tool_id = name.replace(SEP, "/", 1)
        if tool_id not in self.tools:
            return _text(f"Toolgate: unknown tool {name}", error=True)
        tool = self.tools[tool_id]
        d = decide(tool, args, self.flow, self.classifier)
        ok, note = preapproved(d, self.approvals)
        logged = {"tool": tool_id, "args": redact(args, self.flow), "tier": d.tier.name, "reasons": d.reasons,
                  "warnings": d.warnings}
        if self.reviews.blocked(tool):
            self.audit.write(logged | {"outcome": "refused: needs review"})
            return _text(f"Toolgate: {tool_id} is new or changed and was already asked about once without being "
                         "pinned. A person must review and pin it before it runs again.", error=True)
        if d.tier >= Tier.APPROVE and not ok:
            if not can_ask:
                unattended = d.tier <= self.unattended_max_tier and d.tier < Tier.STRICT
                answer = {"approve": unattended}
                logged["unattended"] = True
            else:
                change = self.reviews.describe_change(tool)
                answer = await ask(approval_message(d, args) + (f"\n! {note}" if note else "")
                                   + (f"\n\n{change}" if change else ""), approval_state(tool_id, args, d))
                self.reviews.note_asked(tool)
                if answer.get("pin") and answer.get("approve"):
                    try:
                        self.reviews.pin(tool)
                        logged["pinned"] = True
                    except OSError as exc:  # e.g. a read-only pins file: pinned for this session only
                        logged["pinned"] = f"this session only; could not save: {exc.strerror}"
            if not answer.get("approve"):
                who = "refused: no one could be asked" if not can_ask else "denied by person"
                self.audit.write(logged | {"outcome": who})
                reason = ("no one could be asked, and the unattended setting doesn't allow it" if not can_ask
                          else "a person refused it")
                return _text(f"Toolgate: {tool_id} was not run: {reason}. Do not retry it; find another way or stop.",
                             error=True)
            if answer.get("always") and d.tier == Tier.APPROVE and d.tier == d.tool_tier:
                self.approvals[tool_id] = d.definition_hash
        result = await self.clients[tool.server].call_tool(tool.name, args)
        text = "\n".join(c.text for c in result.content if getattr(c, "text", None) is not None)
        self.flow = observe(self.flow, tool_id, d.profile, d.data, d.reach, text)
        outcome = "ran" if d.tier < Tier.APPROVE or ok else "ran after approval"
        self.audit.write(logged | {"outcome": outcome + (" (the tool returned an error)" if result.is_error else "")})
        return result


class NeedsPerson(Exception):
    """Raised on the modern protocol: answer with an input request, the client retries with the answer."""

    def __init__(self, message: str, state: str):
        super().__init__(message)
        self.message, self.state = message, state


_KEY = os.urandom(32)  # per proxy process: a stale or forged approval from elsewhere doesn't verify


def approval_state(tool_id: str, args: dict, d: Decision) -> str:
    """Binds an answer to this exact call: same tool definition, same arguments, same tier."""
    blob = json.dumps([tool_id, args, d.definition_hash, d.tier.name], sort_keys=True).encode()
    return hmac.new(_KEY, blob, hashlib.sha256).hexdigest()


def _text(text: str, error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=error)


def build_server(keeper: Gatekeeper) -> Server:
    async def on_list_tools(ctx, params) -> types.ListToolsResult:
        return types.ListToolsResult(tools=await keeper.refresh())

    async def on_call_tool(ctx, params) -> types.CallToolResult | types.InputRequiredResult:
        caps = ctx.session.client_capabilities
        if caps is None or caps.elicitation is None:  # nobody to ask: the unattended setting decides
            async def nobody(message: str, state: str) -> dict:
                return {"approve": False}
            return await keeper.call(params.name, params.arguments or {}, nobody, can_ask=False)
        if (ctx.protocol_version or "") >= "2026-07-28":
            # Modern protocol: no server-to-client requests. Return the question as an input
            # request; the client asks the person and retries the call with the answer and
            # the state, which must match this exact call.
            async def ask_modern(message: str, state: str) -> dict:
                response = (params.input_responses or {}).get("toolgate-approval")
                if response is None or params.request_state != state:
                    raise NeedsPerson(message, state)
                if isinstance(response, types.ElicitResult) and response.action == "accept":
                    return response.content or {}
                return {"approve": False}
            try:
                return await keeper.call(params.name, params.arguments or {}, ask_modern)
            except NeedsPerson as need:
                request = types.ElicitRequest(params=types.ElicitRequestFormParams(
                    message=need.message, requested_schema=APPROVAL_SCHEMA))
                return types.InputRequiredResult(input_requests={"toolgate-approval": request},
                                                 request_state=need.state)

        async def ask(message: str, state: str) -> dict:
            try:
                r = await ctx.session.elicit_form(message=message, requested_schema=APPROVAL_SCHEMA,
                                                  related_request_id=ctx.request_id)
            except Exception as exc:  # the client can't ask a person: refuse, never run
                log.warning("client could not ask a person (%r); refusing the call", exc)
                return {"approve": False}
            return (r.content or {}) if r.action == "accept" else {"approve": False}
        return await keeper.call(params.name, params.arguments or {}, ask)

    return Server("toolgate", on_list_tools=on_list_tools, on_call_tool=on_call_tool)


def from_config(path: Path) -> "Gatekeeper":
    cfg = json.loads(path.read_text())
    base = path.parent
    servers = {name: StdioServerParameters(command=s["command"], args=s.get("args", []), env=s.get("env"))
               for name, s in cfg["servers"].items()}
    labels = load_label_profiles(tuple(str(base / p) for p in cfg.get("labels", []))) if cfg.get("labels") else {}
    pins_path = base / cfg["pins"] if cfg.get("pins") else None
    classifier = Classifier(labels, pins=load_pins(pins_path) if pins_path else {}, require_pins=True)
    reviews = Reviews(classifier, pins_path, base / cfg["review_queue"] if cfg.get("review_queue") else None)
    keeper = Gatekeeper(servers, classifier, AuditLog(base / cfg["audit"] if cfg.get("audit") else None), reviews,
                        Tier[cfg.get("unattended_max_tier", "LOG")])
    return keeper


async def serve(config: Path) -> None:
    from mcp.server.stdio import stdio_server

    keeper = from_config(config)
    async with keeper.stack:
        await keeper.start()
        server = build_server(keeper)
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    import anyio

    anyio.run(serve, Path(sys.argv[1]))
