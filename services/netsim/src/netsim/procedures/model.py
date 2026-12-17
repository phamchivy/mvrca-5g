"""Resolve procedure templates into concrete element paths per gNB."""

from __future__ import annotations

from dataclasses import dataclass

from mvrca_common.schemas import TopologySpec
from netsim.settings import ProcedureSettings


@dataclass(frozen=True)
class ResolvedStep:
    element: str
    units: float


def resolve_paths(
    procedures: dict[str, ProcedureSettings], topology: TopologySpec
) -> dict[tuple[str, str], list[ResolvedStep]]:
    """Return ``{(procedure, gnb): [steps]}`` with placeholders replaced."""
    links = {(link.gnb, link.interface): link.name for link in topology.links}
    known = {nf.name for nf in topology.nfs} | {g.name for g in topology.gnbs}
    known |= {link.name for link in topology.links}
    paths: dict[tuple[str, str], list[ResolvedStep]] = {}
    for proc, spec in procedures.items():
        for gnb in topology.gnbs:
            steps: list[ResolvedStep] = []
            for step in spec.steps:
                element = step.element.format(
                    gnb=gnb.name,
                    n2=links.get((gnb.name, "N2"), ""),
                    n3=links.get((gnb.name, "N3"), ""),
                )
                if element not in known:
                    raise ValueError(f"procedure {proc}: unknown element {element!r}")
                steps.append(ResolvedStep(element, step.units))
            paths[(proc, gnb.name)] = steps
    return paths
