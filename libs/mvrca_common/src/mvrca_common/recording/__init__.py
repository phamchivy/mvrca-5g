"""Episode recordings (ADR-0010).

A recording is a JSON-lines file: the first line is a header, every other
line one bus message in publish order::

    {"format": "mvrca-recording/1", "title": ..., "scenario": "S4", ...}
    {"seq": 1, "t": 60.0, "stream": "sim.events", "data": {...}}

The episode harness writes one at the end of a run (``make record``); the
game master writes one incrementally for every live scenario. The dashboard
replays both the same way.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import IO, Any

from pydantic import BaseModel, Field

FORMAT = "mvrca-recording/1"
STREAMS = ("sim.events", "sim.truth", "mas.acl", "norm.events")


class RecordingHeader(BaseModel):
    format: str = FORMAT
    title: str = ""
    scenario: str | None = None
    seed: int | None = None
    modes: dict[str, Any] = Field(default_factory=dict)
    source: str = "harness"  # harness | live
    created: float = Field(default_factory=time.time)
    topology: dict[str, Any] = Field(default_factory=dict)
    summary: dict[str, Any] = Field(default_factory=dict)  # outcome, if known when written


class RecordedEvent(BaseModel):
    seq: int
    t: float
    stream: str
    data: dict[str, Any]


def event_time(data: dict[str, Any], default: float = 0.0) -> float:
    """Simulated time of a bus message (sim event, ACL message, norm event)."""
    t = data.get("sim_time")
    return float(t) if isinstance(t, int | float) else default


class RecordingWriter:
    """Append-only writer (live recordings are written while they happen)."""

    def __init__(self, path: Path, header: RecordingHeader) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._fh: IO[str] | None = path.open("w", encoding="utf-8")
        self._fh.write(header.model_dump_json() + "\n")
        self._fh.flush()
        self.count = 0

    def write(self, event: RecordedEvent) -> None:
        if self._fh is None:
            return
        self._fh.write(event.model_dump_json() + "\n")
        self.count += 1
        if self.count % 50 == 0:
            self._fh.flush()

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None


def write_recording(path: Path, header: RecordingHeader, events: Iterable[RecordedEvent]) -> Path:
    writer = RecordingWriter(path, header)
    for e in events:
        writer.write(e)
    writer.close()
    return path


def iter_lines(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def read_recording(path: Path) -> tuple[RecordingHeader, list[RecordedEvent]]:
    lines = iter_lines(path)
    try:
        first = next(lines)
    except StopIteration as exc:
        raise ValueError(f"{path} is empty") from exc
    header = RecordingHeader.model_validate(first)
    if header.format != FORMAT:
        raise ValueError(f"{path}: unknown format {header.format!r}")
    events = []
    for line in lines:
        try:
            events.append(RecordedEvent.model_validate(line))
        except ValueError:
            continue  # a live recording may end with a partial line
    return header, events


def read_header(path: Path) -> RecordingHeader:
    for first in iter_lines(path):
        return RecordingHeader.model_validate(first)
    raise ValueError(f"{path} is empty")


__all__ = [
    "FORMAT",
    "STREAMS",
    "RecordedEvent",
    "RecordingHeader",
    "RecordingWriter",
    "event_time",
    "read_header",
    "read_recording",
    "write_recording",
]
