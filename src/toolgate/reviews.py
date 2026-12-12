"""Reviewing new and changed tools (n's answer to session 5, Q1).

  1. When a server lists a tool that isn't pinned, or whose definition changed, a hook
     runs: by default it adds the tool to a review queue (one JSON line with the full
     definition, so a person can see what changed).
  2. The first call to it asks the person, and offers to pin it ("reviewed: trust this
     definition"). Pinning ends the review.
  3. If it was asked about once and still isn't pinned, further calls are refused until
     someone reviews and pins it.
"""

from __future__ import annotations

import difflib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from toolgate.catalog import Tool
from toolgate.policy import Classifier, definition_hash


@dataclass
class Reviews:
    classifier: Classifier
    pins_path: Path | None = None
    queue_path: Path | None = None
    on_new_tool: Callable[[Tool, str], None] | None = None  # extra hook: (tool, "new" | "changed")
    snapshots: Path | None = None  # where pinned definitions are kept; default: next to the pins file
    asked: set[str] = field(default_factory=set)
    _queued: set[str] = field(default_factory=set)

    def status(self, tool: Tool) -> str:
        pins = self.classifier.pins
        if tool.id not in pins:
            return "new"
        return "changed" if pins[tool.id] != definition_hash(tool) else "pinned"

    def seen(self, tools) -> list[str]:
        """Run the hook for every new or changed tool, once per definition."""
        flagged = []
        for tool in tools:
            st = self.status(tool)
            key = f"{tool.id}@{definition_hash(tool)}"
            if st == "pinned" or key in self._queued:
                continue
            self._queued.add(key)
            flagged.append(tool.id)
            if self.queue_path:
                self.queue_path.parent.mkdir(parents=True, exist_ok=True)
                with self.queue_path.open("a") as f:
                    f.write(json.dumps({"ts": round(time.time(), 3), "status": st, "tool": tool.id,
                                        "hash": definition_hash(tool), "description": tool.description,
                                        "input_schema": json.loads(tool.input_schema or "{}"),
                                        "annotations": tool.annotations}) + "\n")
            if self.on_new_tool:
                self.on_new_tool(tool, st)
        return flagged

    @property
    def snapshots_path(self) -> Path | None:
        if self.snapshots:
            return self.snapshots
        return self.pins_path.with_suffix(".snapshots.json") if self.pins_path else None

    def _snapshots(self) -> dict:
        p = self.snapshots_path
        return json.loads(p.read_text()) if p and p.exists() else {}

    def describe_change(self, tool: Tool) -> str:
        """What a person needs to see before pinning: the new definition, and what changed."""
        st = self.status(tool)
        if st == "pinned":
            return ""
        now = _snapshot(tool)
        before = self._snapshots().get(tool.id)
        if st == "new" or before is None:
            return (f"{'New tool' if st == 'new' else 'Changed tool (no earlier version saved)'}. "
                    f"Its definition:\n{json.dumps(now, indent=1)}")
        diff = difflib.unified_diff(json.dumps(before, indent=1, sort_keys=True).splitlines(),
                                    json.dumps(now, indent=1, sort_keys=True).splitlines(),
                                    "pinned", "now", lineterm="", n=0)
        return "What changed since it was pinned:\n" + "\n".join(list(diff)[2:])

    def blocked(self, tool: Tool) -> bool:
        return self.status(tool) != "pinned" and tool.id in self.asked

    def note_asked(self, tool: Tool) -> None:
        if self.status(tool) != "pinned":
            self.asked.add(tool.id)

    def pin(self, tool: Tool) -> None:
        self.classifier.pins[tool.id] = definition_hash(tool)
        self.asked.discard(tool.id)
        if self.pins_path:
            pins = json.loads(self.pins_path.read_text()) if self.pins_path.exists() else {}
            pins[tool.id] = definition_hash(tool)
            self.pins_path.write_text(json.dumps(pins, indent=1, sort_keys=True) + "\n")
            snaps = self._snapshots()
            snaps[tool.id] = _snapshot(tool)  # kept so the next change can be shown as a diff
            self.pins_path.with_suffix(".snapshots.json").write_text(json.dumps(snaps, indent=1, sort_keys=True) + "\n")


def _snapshot(tool: Tool) -> dict:
    return {"description": tool.description, "input_schema": json.loads(tool.input_schema or "{}"),
            "annotations": tool.annotations}
