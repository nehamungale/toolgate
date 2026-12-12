"""Audit log and tracing.

Every decision is appended as one JSON line: when, which tool, the arguments with
private tokens redacted, the tier and why, and what happened. The file outlives the
run, so it never holds what a private read returned.

When OpenTelemetry is installed and configured (OTEL_EXPORTER_OTLP_ENDPOINT, or a
tracer provider set by the host), each decision is also a span named
`toolgate.decision` with the tier and outcome as attributes, so it shows up next
to the agent's own traces.
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

try:
    from opentelemetry import trace

    _tracer = trace.get_tracer("toolgate")
except ImportError:  # tracing is optional
    _tracer = None


class AuditLog:
    def __init__(self, path: Path | str | None, run_id: str | None = None):
        self.path = Path(path) if path else None
        self.run_id = run_id or uuid.uuid4().hex[:12]

    def write(self, entry: dict) -> None:
        record = {"ts": round(time.time(), 3), "run": self.run_id, **entry}
        if _tracer is not None:
            with _tracer.start_as_current_span("toolgate.decision") as span:
                span.set_attribute("toolgate.tool", entry.get("tool", ""))
                span.set_attribute("toolgate.tier", entry.get("tier", ""))
                span.set_attribute("toolgate.outcome", entry.get("outcome", ""))
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
