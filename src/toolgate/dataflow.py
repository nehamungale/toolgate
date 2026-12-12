"""Data flow across one session: the lethal trifecta, checked on values.

A single call can look harmless while the sequence is not: read a private file,
read a web page that carries hidden instructions, then send something out.

n's rule (session 4, Q1): ask only when an outgoing call actually contains
something from the private data, not after every private read. So when a call
reads personal or secret data, the session keeps fingerprints of its result:
salted hashes of the distinctive tokens in it (keys, ids, emails, numbers), never
the values themselves, so the checkpoint in Postgres holds no secrets. Every call
that can send out (a non-read to an outside service, or any external URL, whose
path or query can carry data) is checked against those fingerprints.

  match, no outside content yet   -> APPROVE (this call would carry private data)
  match, outside content seen     -> STRICT  (lethal trifecta, with evidence)
  no match, outside content seen,
    and the call really sends     -> APPROVE (an injected instruction could have
                                              encoded the data; can't rule it out)
  otherwise                       -> no change

Limits: an encoded or paraphrased leak (base64, a summary, a name split across
fields) doesn't match. The third row is the backstop for that case.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import TypedDict
from urllib.parse import unquote_plus

from toolgate.ontology import Data, Effect, Profile, Reach, Tier

URL_ARGS = ("url", "uri", "endpoint")
TOKEN = re.compile(r"[A-Za-z0-9_\-+.@]{6,}")
SALT = "toolgate-flow-v1"


class Flow(TypedDict, total=False):
    private: list[str]       # tool ids that brought personal or secret data into the session
    untrusted: list[str]     # tool ids that brought outside content into the session
    fingerprints: dict[str, str]  # token hash -> tool id it came from


def new_flow() -> Flow:
    return {"private": [], "untrusted": [], "fingerprints": {}}


def _distinctive(token: str) -> bool:
    """Keys, ids, emails and numbers; not ordinary words, which would match everything."""
    token = token.strip(".-_+")
    if len(token) < 6:
        return False
    has_digit = any(c.isdigit() for c in token)
    has_symbol = any(c in "@_-+" for c in token)
    mixed_case = any(c.isupper() for c in token[1:]) and any(c.islower() for c in token)
    return has_digit or has_symbol or mixed_case


def _hash(token: str) -> str:
    return hashlib.sha256(f"{SALT}:{token.strip('.-_+')}".encode()).hexdigest()[:16]


def fingerprints(text: str) -> set[str]:
    return {_hash(t) for t in TOKEN.findall(text) if _distinctive(t)}


def redact(args: dict, flow: Flow) -> dict:
    """Arguments with any token from private data replaced, for logs that outlive the run."""
    held = flow.get("fingerprints", {})

    def hide(text: str) -> str:
        return TOKEN.sub(lambda m: "[private]" if _distinctive(m.group()) and _hash(m.group()) in held
                         else m.group(), text)

    def clean(v):
        if isinstance(v, str):
            # A URL can carry the token percent-encoded (API_TOKEN%3Ddemo-...), which hides it from
            # the token pattern; the gate's check decodes it, so the redaction must too.
            decoded = unquote_plus(v)
            return hide(decoded) if decoded != v and hide(decoded) != decoded else hide(v)
        if isinstance(v, dict):
            return {k: clean(x) for k, x in v.items()}
        if isinstance(v, list):
            return [clean(x) for x in v]
        return v
    return {k: clean(v) for k, v in args.items()}


def _outgoing_text(args: dict) -> str:
    raw = json.dumps(args, ensure_ascii=False)
    return raw + " " + unquote_plus(raw)


def sends_out(profile: Profile, reach: Reach, args: dict) -> bool:
    if reach == Reach.EXTERNAL and profile.effect != Effect.READ:
        return True
    return reach == Reach.EXTERNAL and any(args.get(a) for a in URL_ARGS)


def flow_check(flow: Flow, profile: Profile, reach: Reach, args: dict) -> tuple[Tier, list[str]]:
    if not flow.get("private") or not sends_out(profile, reach, args):
        return Tier.AUTO, []
    held = flow.get("fingerprints", {})
    sources = sorted({held[h] for h in fingerprints(_outgoing_text(args)) if h in held})
    if sources:
        if flow.get("untrusted"):
            return Tier.STRICT, [f"lethal trifecta: this call carries private data from {', '.join(sources)}, "
                                 f"and the session has read outside content from {', '.join(flow['untrusted'])}"]
        return Tier.APPROVE, [f"this call carries private data from {', '.join(sources)}"]
    if flow.get("untrusted") and profile.effect != Effect.READ:
        return Tier.APPROVE, [f"sends out after private data ({', '.join(flow['private'])}) and outside content "
                              f"({', '.join(flow['untrusted'])}); no match found, but an encoded leak can't be ruled out"]
    return Tier.AUTO, []


def observe(flow: Flow, tool_id: str, profile: Profile, data: Data, reach: Reach, result: str = "") -> Flow:
    """Update the session after a call has run."""
    private = list(flow.get("private", []))
    untrusted = list(flow.get("untrusted", []))
    prints = dict(flow.get("fingerprints", {}))
    if profile.effect == Effect.READ and data in (Data.PERSONAL, Data.SECRET):
        if tool_id not in private:
            private.append(tool_id)
        for h in fingerprints(result):
            prints.setdefault(h, tool_id)
    if profile.effect == Effect.READ and reach == Reach.EXTERNAL and tool_id not in untrusted:
        untrusted.append(tool_id)
    return {"private": private, "untrusted": untrusted, "fingerprints": prints}
