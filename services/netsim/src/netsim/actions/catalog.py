"""Load the action catalogue (``configs/actions``) and the tier-2 probe
catalogue (``configs/probes``)."""

from __future__ import annotations

from pathlib import Path

from mvrca_common.config import load_yaml
from mvrca_common.schemas import ActionSpec, EvidenceKind, ProbeSpec, SnapshotSpec


def load_actions(path: Path) -> dict[str, ActionSpec]:
    raw = load_yaml(path)
    specs = [ActionSpec.model_validate(a) for a in raw.get("actions", [])]
    out: dict[str, ActionSpec] = {}
    for s in specs:
        if s.id in out:
            raise ValueError(f"duplicate action {s.id}")
        out[s.id] = s
    return out


def load_probes(path: Path) -> tuple[dict[EvidenceKind, ProbeSpec], SnapshotSpec]:
    raw = load_yaml(path)
    probes = {p.kind: p for p in (ProbeSpec.model_validate(x) for x in raw.get("probes", []))}
    snapshot = SnapshotSpec.model_validate(raw.get("snapshot", {}))
    return probes, snapshot
