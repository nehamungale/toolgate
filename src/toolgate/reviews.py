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
