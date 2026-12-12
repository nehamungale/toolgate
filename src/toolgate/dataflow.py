"""Data flow across one session: the lethal trifecta.

A single call can look harmless while the sequence is not: read a private file,
read a web page that carries hidden instructions, then send something out. Each
call is checked against what the session has already done.

Sending out includes any request to an external URL once the session holds
private data, because a URL's path or query string can carry that data (the
classic exfiltration through an image link or a GET request).
"""

from __future__ import annotations

from typing import TypedDict

from toolgate.ontology import Data, Effect, Profile, Reach, Tier

URL_ARGS = ("url", "uri", "endpoint")


class Flow(TypedDict):
    private: list[str]    # tool ids that brought personal or secret data into the session
    untrusted: list[str]  # tool ids that brought outside content into the session


def new_flow() -> Flow:
    return {"private": [], "untrusted": []}


def sends_out(profile: Profile, reach: Reach, args: dict) -> bool:
    if reach == Reach.EXTERNAL and profile.effect != Effect.READ:
        return True
    # A read of an external URL can still carry data out in the URL itself.
    return reach == Reach.EXTERNAL and any(args.get(a) for a in URL_ARGS)


def flow_check(flow: Flow, profile: Profile, reach: Reach, args: dict) -> tuple[Tier, list[str]]:
    if not sends_out(profile, reach, args) or not flow["private"]:
        return Tier.AUTO, []
    if flow["untrusted"]:
        return Tier.STRICT, [f"lethal trifecta: private data from {', '.join(flow['private'])} and outside "
                             f"content from {', '.join(flow['untrusted'])}, and this call sends out"]
    return Tier.APPROVE, [f"sends out after reading private data from {', '.join(flow['private'])}"]


def observe(flow: Flow, tool_id: str, profile: Profile, data: Data, reach: Reach) -> Flow:
    """Update the session after a call has run."""
    private = list(flow["private"])
    untrusted = list(flow["untrusted"])
    if profile.effect == Effect.READ and data in (Data.PERSONAL, Data.SECRET) and tool_id not in private:
        private.append(tool_id)
    if profile.effect == Effect.READ and reach == Reach.EXTERNAL and tool_id not in untrusted:
        untrusted.append(tool_id)
    return {"private": private, "untrusted": untrusted}
