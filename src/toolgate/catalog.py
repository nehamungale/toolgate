"""Load the tool catalogue and annotated tasks (LiveMCPBench format)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "data" / "livemcpbench"


@dataclass(frozen=True)
class Tool:
    server: str
    name: str
    description: str
    params: tuple[str, ...]
    category: str
    annotations: dict | None = None  # MCP hints as the server declares them
    input_schema: str = ""  # the full JSON schema, canonical JSON: hashed into the tool's identity

    @property
    def id(self) -> str:
        return f"{self.server}/{self.name}"


@dataclass(frozen=True)
class Task:
    id: str
    question: str
    steps: tuple[str, ...]
    gold_tools: frozenset[str]  # tool names, as the annotators wrote them
    category: str = ""
    extra: dict = field(default_factory=dict, compare=False, hash=False)


def load_tools(path: Path = DATA / "tools.json") -> list[Tool]:
    tools = []
    for entry in json.loads(path.read_text()):
        for server, block in entry["tools"].items():
            for t in block["tools"]:
                schema = t.get("inputSchema") or {}
                props = schema.get("properties") or {}
                tools.append(Tool(
                    server=server,
                    name=t["name"],
                    description=(t.get("description") or "").strip(),
                    params=tuple(props),
                    category=entry.get("category", ""),
                    annotations=t.get("annotations"),
                    input_schema=json.dumps(schema, sort_keys=True),
                ))
    return tools


def _numbered_lines(text: str) -> list[str]:
    return [re.sub(r"^\s*\d+[.)]\s*", "", line).strip() for line in text.splitlines() if line.strip()]


def load_tasks(path: Path = DATA / "tasks.json") -> list[Task]:
    tasks = []
    for row in json.loads(path.read_text()):
        meta = row["Annotator Metadata"]
        tasks.append(Task(
            id=row["task_id"],
            question=row["Question"].strip(),
            steps=tuple(_numbered_lines(meta.get("Steps", ""))),
            gold_tools=frozenset(_numbered_lines(meta.get("Tools", ""))),
            category=row.get("category", ""),
        ))
    return tasks
