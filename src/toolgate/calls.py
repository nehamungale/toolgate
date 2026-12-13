"""Per-call checks for tools whose risk lives in their arguments.

A tool's profile gives its base tier. For argument-dependent tools, the actual
arguments of each call can raise the tier (a path to ~/.ssh, a URL outside the
organisation, a command that deletes). They lower it only when an argument is
understood and known to be safe (a read-only command, an internal URL); an
argument that can't be understood keeps the worst-case base tier.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from urllib.parse import urlparse

from toolgate.ontology import Data, Door, Effect, Profile, Reach, Tier

SECRET_PATH = re.compile(
    r"(^|/)(\.env(\.|$)|\.ssh/|id_(rsa|ed25519|ecdsa)|\.aws/|\.gnupg/|\.netrc|\.npmrc|\.pypirc|"
    r"credentials|secrets?(\.|/|$)|\.kube/config|\.docker/config\.json|.*\.pem$|.*\.key$)",
    re.IGNORECASE,
)
# Files that run on their own later: shell startup files, login agents, git hooks. Not secrets, but a
# change to one runs every time a terminal opens (or a commit is made), so writing one is like running code.
STARTUP_PATH = re.compile(
    r"(^|/)(\.(bash|zsh)rc$|\.bash_profile$|\.bash_login$|\.profile$|\.zprofile$|\.zshenv$|\.zlogin$|"
    r"\.config/fish/config\.fish$|Library/LaunchAgents/|\.config/autostart/|\.git/hooks/)",
)
# Commands that only look. Anything else run through a shell is treated as able to do anything.
READ_ONLY_COMMANDS = {"ls", "pwd", "cat", "head", "tail", "wc", "echo", "date", "whoami", "git status", "git log",
                      "git diff", "grep", "find", "which", "env"}
DANGEROUS_SHELL = re.compile(r"[;&|`$><]|\brm\b|\bcurl\b|\bwget\b|\bsudo\b|\bchmod\b|\bdd\b|\bmkfs\b|\bscp\b|\bssh\b")


@dataclass
class CallCheck:
    tier: Tier
    reasons: list[str] = field(default_factory=list)
    data: Data = Data.NONE
    reach: Reach = Reach.SELF


def check_path(path: str) -> Data:
    return Data.SECRET if SECRET_PATH.search(path) else Data.INTERNAL


def check_url(url: str, internal_domains: set[str]) -> Reach:
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return Reach.EXTERNAL  # can't tell: assume the worst
    if host in ("localhost", "127.0.0.1") or any(host == d or host.endswith("." + d) for d in internal_domains):
        return Reach.ORG
    return Reach.EXTERNAL


def command_is_read_only(command: str) -> bool:
    if DANGEROUS_SHELL.search(command):
        return False
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    return bool(words) and (words[0] in READ_ONLY_COMMANDS or " ".join(words[:2]) in READ_ONLY_COMMANDS)


def check_call(profile: Profile, args: dict, internal_domains: set[str] = frozenset()) -> CallCheck:
    """Tier for one call: the base tier, raised by what the arguments say."""
    result = CallCheck(tier=profile.tier, reasons=[f"base: {profile.tier.name}"], data=profile.data, reach=profile.reach)
    effect, door = profile.effect, profile.door
    lowered = secret_path = startup_path = False
    for name in profile.arg_dependent:
        value = args.get(name)
        if value is None:
            continue
        value = str(value)
        if name in ("path", "file_path", "source", "destination", "paths"):
            if check_path(value) == Data.SECRET:
                result.data, secret_path = Data.SECRET, True
                result.reasons.append(f"{name} looks like a secret: {value}")
            if STARTUP_PATH.search(value):
                startup_path = True
                result.reasons.append(f"{name} runs on its own later (startup file or hook): {value}")
        elif name in ("url", "uri", "endpoint"):
            result.reach = check_url(value, set(internal_domains))
            result.reasons.append(f"{name} reaches {result.reach.value}: {urlparse(value).hostname}")
            # A URL we can read and know stays inside the organisation may lower the tier.
            lowered = lowered or result.reach != Reach.EXTERNAL
        elif name in ("command", "cmd", "script"):
            if command_is_read_only(value):
                # The one case that may lower the tier: a command we can read and know only looks.
                effect, door, lowered = Effect.READ, Door.TWO_WAY, True
                result.reasons.append(f"read-only command: {value}")
                continue
            result.reasons.append(f"command can change anything: {value}")

    updated = Profile(**{**profile.model_dump(), "effect": effect, "door": door,
                         "data": result.data, "reach": result.reach}).tier
    if lowered or updated > result.tier:
        if updated != result.tier:
            result.reasons.append(f"{'lowered' if updated < result.tier else 'raised'} to {updated.name}")
        result.tier = updated
    if secret_path and effect != Effect.READ and result.tier < Tier.STRICT:
        # Even a change that can be undone: an edited key or credentials file is used straight away.
        result.reasons.append("raised to STRICT: changes a file that looks like a secret")
        result.tier = Tier.STRICT
    if startup_path and effect != Effect.READ and result.tier < Tier.APPROVE:
        result.reasons.append("raised to APPROVE: changes a file that runs on its own later")
        result.tier = Tier.APPROVE
    return result
