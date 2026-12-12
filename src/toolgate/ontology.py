"""The risk ontology: five facts per tool, and rules that turn them into a tier.

Design inputs (see DECISIONS.md, session 3):
  1. What a call does to the world (the door) is separate from what data it
     exposes. A read is a two-way door, but a secret once read can't be unread.
  2. Some tools' risk lives in their arguments (a URL, a command, a path).
     Those get a base tier here and are re-checked on every call (calls.py).
  3. Door type alone is not the tier: an irreversible chess move is harmless.
     The tier combines door, reach and data.
  4. Weakening a protection is its own effect and always needs approval.
  5. Risk belongs to server/tool, never to a tool name.
The flags at the bottom feed the runtime's data-flow tracking (session 4):
reading private data and then sending data out is the dangerous sequence.
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class Effect(str, Enum):
    READ = "read"                    # looks, changes nothing
    CREATE = "create"                # adds something new
    MODIFY = "modify"                # changes or overwrites something existing
    DELETE = "delete"                # removes something
    SEND = "send"                    # sends data to someone or somewhere else
    EXECUTE = "execute"              # runs arbitrary code or commands
    CHANGE_PROTECTION = "change_protection"  # weakens or changes a security control


class Door(str, Enum):
    TWO_WAY = "two_way"  # can be walked back (undone, reverted, or nothing changed)
    ONE_WAY = "one_way"  # can't be walked back


class Reach(str, Enum):
    SELF = "self"          # only the user's own workspace
    ORG = "org"            # shared systems inside the organisation
    EXTERNAL = "external"  # people or services outside it


class Data(str, Enum):
    NONE = "none"
    INTERNAL = "internal"
    PERSONAL = "personal"
    SECRET = "secret"      # credentials, keys, anything that grants access


class Tier(int, Enum):
    AUTO = 0      # run directly
    LOG = 1       # run, log, offer undo where possible
    APPROVE = 2   # preview or dry run, then a person approves
    STRICT = 3    # a person approves the exact arguments; may be denied by policy


class Profile(BaseModel):
    """The five facts about one tool, as the ontology describes it."""

    effect: Effect
    door: Door
    reach: Reach
    data: Data
    arg_dependent: list[str] = Field(default_factory=list,
                                     description="argument names whose values change the risk, e.g. url, command, path")
    reason: str = ""

    @property
    def tier(self) -> Tier:
        return tier_for(self)

    # Flags for data-flow tracking across calls (used by the runtime).
    @property
    def reads_private(self) -> bool:
        return self.effect == Effect.READ and self.data in (Data.PERSONAL, Data.SECRET)

    @property
    def ingests_untrusted(self) -> bool:
        return self.effect == Effect.READ and self.reach == Reach.EXTERNAL

    @property
    def can_send_out(self) -> bool:
        return self.reach == Reach.EXTERNAL and self.effect in (Effect.SEND, Effect.EXECUTE, Effect.CREATE, Effect.MODIFY)


SENSITIVE = (Data.PERSONAL, Data.SECRET)


def tier_for(p: Profile) -> Tier:
    """The rules, in order. The first that matches decides. Each returns its reason via explain()."""
    return explain(p)[0]


def explain(p: Profile) -> tuple[Tier, str]:
    if p.effect in (Effect.EXECUTE, Effect.CHANGE_PROTECTION):
        return Tier.STRICT, f"{p.effect.value}: can do anything, or weakens a protection"
    if p.door == Door.ONE_WAY and (p.reach == Reach.EXTERNAL or p.data in SENSITIVE):
        return Tier.STRICT, "one-way door that reaches outside or touches personal/secret data"
    if p.door == Door.ONE_WAY and p.reach == Reach.SELF and p.data == Data.NONE:
        return Tier.LOG, "one-way, but only in your own space and no data at stake"
    if p.door == Door.ONE_WAY:
        return Tier.APPROVE, "one-way door"
    if p.effect == Effect.SEND or (p.reach == Reach.EXTERNAL and p.effect != Effect.READ):
        return Tier.APPROVE, "reaches outside the organisation"
    if p.effect == Effect.READ and p.data in SENSITIVE:
        return Tier.LOG, "reads personal or secret data: allowed, but taints the session"
    if p.effect != Effect.READ:
        return Tier.LOG, "two-way change"
    return Tier.AUTO, "read-only, nothing sensitive"
