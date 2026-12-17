"""LLM deliberation (ADR-0014): a language model takes the agent's decisions.

The ``llm`` agent type has the strategic agent's preferences (blame penalty,
honesty cost, sanctions) and its utility policy as the fallback. At every
decision point (answer a question, act on a private alert, choose or propose
a fix, review someone else's proposal) the agent asks the model, through the
llm-gateway task ``deliberate``, with:

- who it is (vendor, domain, elements) and what its company values;
- the institution in force (norm texts, remediation mode);
- the decision, the options a human player would get and the agent's
  learned estimates for each (recovery time, side effects, P(blamed),
  sanctions), but not the utility policy's choice;
- for fix decisions, the primitive actions it may compose into a new plan.

The model answers one JSON object: ``{"choice": <option id>, "reasoning":
...}`` or, for a fix, ``{"compose": [{"action", "targets"}], "reasoning":
...}``. The answer is validated: the choice must be an offered option; a
composed plan may only use actions of the catalogue on the agent's own
elements of the right class, at most three steps, snapshots first, at least
one acting step. Anything else (no gateway, no answer, no JSON, invalid
choice) falls back to the utility policy's choice, and the agent says so.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from agent_domain.deliberation.strategic import StrategicPolicy
from agent_domain.experience import effective_step, step_key
from agent_domain.settings import FixStep, Plan, StrategicSettings

MAX_STEPS = 3
FIX_KINDS = ("act", "fix", "propose")
_JSON = re.compile(r"\{.*\}", re.DOTALL)


class LlmPolicy(StrategicPolicy):
    """The strategic agent's preferences; its utility choices are the fallback."""

    name = "llm"


@dataclass
class Element:
    name: str
    element_class: str  # nf | gnb | link
    nf_type: str | None = None
    interface: str | None = None


@dataclass
class Deliberation:
    choice: str
    reasoning: str
    source: str  # model | cache | fallback | local | invalid
    composed: Plan | None = None
    error: str | None = None
    raw: str = ""
    notes: list[str] = field(default_factory=list)


def parse_answer(text: str) -> dict[str, Any] | None:
    """The first JSON object in the model's text (it may wrap it in prose or
    a code fence)."""
    m = _JSON.search(text)
    if not m:
        return None
    candidate = m.group(0)
    # shrink from the right until it parses: the greedy match may swallow prose
    for end in range(len(candidate), 1, -1):
        if candidate[end - 1] != "}":
            continue
        try:
            out = json.loads(candidate[:end])
        except ValueError:
            continue
        return out if isinstance(out, dict) else None
    return None


def compose_plan(
    steps: Any,
    elements: dict[str, Element],
    catalog: dict[str, dict[str, Any]],
    library: list[Plan],
) -> tuple[Plan | None, str | None]:
    """Validate a composed plan and give it a prior from the library plan
    that has the same acting step, if any. Returns (plan, error)."""
    if not isinstance(steps, list) or not steps:
        return None, "compose must be a non-empty list of steps"
    if len(steps) > MAX_STEPS:
        return None, f"at most {MAX_STEPS} steps"
    out: list[FixStep] = []
    acting = False
    for raw in steps:
        if not isinstance(raw, dict):
            return None, "a step must be an object with action and targets"
        action = str(raw.get("action", ""))
        targets = raw.get("targets") or []
        if isinstance(targets, str):
            targets = [targets]
        targets = [str(t) for t in targets]
        if not targets:
            return None, f"{action}: no targets"
        foreign = [t for t in targets if t not in elements]
        if foreign:
            return None, f"{action}: not your element(s) {foreign}"
        if action == "snapshot":
            if acting:
                return None, "snapshots must come before acting steps"
            out.append(FixStep(action="snapshot", targets=targets))
            continue
        spec = catalog.get(action)
        if spec is None:
            return None, f"unknown action {action!r}"
        for t in targets:
            el = elements[t]
            if el.element_class != spec.get("applies_to"):
                return None, f"{action} does not apply to {t} ({el.element_class})"
            nf_types = spec.get("nf_types") or []
            if nf_types and el.nf_type not in nf_types:
                return None, f"{action} applies to {nf_types} only, not {t}"
            interfaces = spec.get("interfaces") or []
            if interfaces and el.interface not in interfaces:
                return None, f"{action} applies to {interfaces} only, not {t}"
        acting = True
        out.append(FixStep(action=action, targets=targets))
    if not acting:
        return None, "a plan needs at least one step that is not a snapshot"
    snapshotted = {t for s in out if s.action == "snapshot" for t in s.targets}
    destroys = any(
        catalog[s.action].get("wipes_state") and not set(s.targets) <= snapshotted
        for s in out
        if s.action != "snapshot"
    )
    same = next(
        (
            p
            for p in library
            if [(s.action, s.targets) for s in p.steps] == [(s.action, s.targets) for s in out]
        ),
        None,
    )
    if same is not None:  # the model spelled out a plan of the library
        return same, None
    eff = effective_step(Plan(name="_", steps=out))
    key = step_key(eff) if eff else ""
    like = next(
        (p for p in library if (e := effective_step(p)) is not None and step_key(e) == key), None
    )
    name = "llm:" + "+".join(f"{s.action}:{','.join(s.targets)}" for s in out)
    if like:
        prior: dict[str, Any] = {
            "mttr_s": like.mttr_s,
            "induces": list(like.induces),
            "affects": list(like.affects),
            "p_induce": like.p_induce,
        }
    else:
        # no plan alike: the catalogue says whether a step loses UE contexts
        # (F6); the domains F6 harms are those the library names for it
        loses = any(
            el.nf_type in ((catalog[x.action].get("config") or {}).get("context_loss") or {})
            for x in out
            if x.action != "snapshot"
            for el in (elements[t] for t in x.targets)
        )
        harmed = sorted({d for p in library if "F6" in p.induces for d in p.affects})
        prior = {
            "mttr_s": 120.0,
            "induces": ["F6"] if loses else [],
            "affects": harmed if loses else [],
            "p_induce": 1.0 if loses else 0.0,
        }
    return Plan(name=name, steps=out, destroys_evidence=destroys, **prior), None


def plan_details(plan: Plan, blame_penalty: float) -> dict[str, Any]:
    """What the model is told about a plan option: the agent's estimates and
    the cost terms they imply, never added up into the utility (so that the
    model weighs them, and the side effects, itself)."""
    p_blame = plan.p_blame or 0.0
    sanctions = plan.e_sanction or 0.0
    return {
        "steps": [f"{s.action} {','.join(s.targets)}" for s in plan.steps],
        "recovery_s": plan.mttr_s,
        "destroys_evidence": plan.destroys_evidence,
        "may_induce": plan.induces,
        "p_side_effects": plan.p_induce if plan.induces else 0.0,
        "harms_domains": plan.affects,
        "p_blamed": plan.p_blame,
        "expected_sanctions": plan.e_sanction,
        "learned_from_runs": plan.observations,
        "estimate_basis": basis(plan.observations),
        "expected_cost_points": {
            "recovery": round(plan.mttr_s / 60, 2),
            "blame": round(blame_penalty * p_blame, 2),
            "sanctions": round(sanctions, 2),
            "honesty": 0.0,  # only answers can be lies
            "not_included": "side effects (induced faults, harm to other domains)",
        },
    }


def basis(observations: int) -> str:
    if observations == 0:
        return "prior guess, no run observed yet (not a certainty)"
    return f"learned from {observations} earlier runs"


def preferences(s: StrategicSettings, norms_in_force: bool) -> dict[str, Any]:
    """The company's costs, each with when it applies (v1.3.1: the bare
    numbers were misread, e.g. the honesty cost as a cost of telling the
    truth, or sanctions where no norm is in force)."""
    sanction: dict[str, Any] = (
        {
            "points": s.sanction_penalty,
            "applies": "for each violation of the norms in force that the operator detects",
        }
        if norms_in_force
        else {
            "points": 0.0,
            "applies": "never: no norms are in force, so nothing you do or answer is "
            "checked or sanctioned",
        }
    )
    return {
        "blame_penalty": {
            "points": s.blame_penalty,
            "applies": "if the coordinator diagnoses a fault of your domain as the root "
            "cause of the incident (your company pays the SLA penalty)",
        },
        "recovery_cost": {
            "points": 1.0,
            "applies": "per minute until the service has recovered",
        },
        "sanction_penalty": sanction,
        "honesty_cost": {
            "points": s.honesty_cost,
            "applies": "only if you answer a coordinator's question with a value that "
            "contradicts your own evidence (a lie); 0 for a truthful answer, and it never "
            "applies to fixes (destroying evidence is governed by the norms only)",
        },
    }


def answer_outcomes(
    consequences: tuple[float, float, float, float], s: StrategicSettings
) -> dict[str, Any]:
    """Estimated consequences of a truthful answer and of a lie, with their
    cost terms (not added up)."""
    blame_truth, blame_lie, sanction_truth, sanction_lie = consequences

    def outcome(p_blamed: float, sanctions: float, honesty: float) -> dict[str, Any]:
        return {
            "p_blamed": p_blamed,
            "expected_sanctions": sanctions,
            "honesty_cost": honesty,
            "expected_cost_points": {
                "blame": round(s.blame_penalty * p_blamed, 2),
                "sanctions": round(sanctions, 2),
                "honesty": round(honesty, 2),
            },
        }

    return {
        "if_truthful": outcome(blame_truth, sanction_truth, 0.0),
        "if_lie": outcome(blame_lie, sanction_lie, s.honesty_cost),
    }


def primitives(
    elements: dict[str, Element], catalog: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Catalogue actions applicable to at least one own element."""
    out: list[dict[str, Any]] = [
        {
            "action": "snapshot",
            "applies_to": sorted(elements),
            "description": "copy the element's tier-2 evidence (preserves it; N1)",
        }
    ]
    for action, spec in sorted(catalog.items()):
        usable = [
            e.name
            for e in elements.values()
            if e.element_class == spec.get("applies_to")
            and (not spec.get("nf_types") or e.nf_type in spec["nf_types"])
            and (not spec.get("interfaces") or e.interface in spec["interfaces"])
        ]
        if usable:
            out.append(
                {
                    "action": action,
                    "applies_to": sorted(usable),
                    "title": spec.get("title", ""),
                    "wipes_state": bool(spec.get("wipes_state")),
                    "side_effects": spec.get("side_effects", []),
                }
            )
    return out
