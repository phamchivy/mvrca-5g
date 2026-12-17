"""Batch experiment: agent types x institutional regimes over several seeds.

uv run python tools/run_batch.py --seeds 5
uv run python tools/run_batch.py --seeds 10 --regimes all --ticks 1200
uv run python tools/run_batch.py --seeds 30 --regimes all --variation
uv run python tools/run_batch.py --seeds 30 --regimes all --variation --learn

Cells: agents {cooperative, strategic core} x regime. Regimes:

- ``none``: no norms, local-greedy remediation (agents may act on their own);
- ``norms``: N1-N3 in force, local-greedy remediation;
- ``coordinated``: no norms, fixes negotiated with protocol P2;
- ``both``: N1-N3 and P2 (the default 2x2 uses ``none`` and ``both``).

Every run replays the events of ``--scenario`` (default S2a: route change,
then a bad AMF build) with seed ``--seed0 + i``. Results go to
``results/batch/<time>/`` (runs.csv, summary.csv, summary.md, summary.json).

``--variation`` (ADR-0012) samples per run the fault severity, the outcome of
actions (e.g. whether a rollback causes the storm), tier-2 measurement noise
and the strategic agents' parameters; the summary gives 95 % intervals
(Wilson for rates, percentile bootstrap for means). ``--learn`` keeps each agent's experience
from run to run (seeds in order, all regimes of a seed in turn, per agent
preset), so consequences are learned and agents explore now and then
(epsilon-greedy, ADR-0013); ``learning.csv`` traces the experience.

With llm agents (``--agents llm-core --llm URL``, ADR-0014) every model
decision is written to ``deliberations.jsonl`` and ``runs.csv`` says why the
model's answer was not used (``llm_errors``); audit them with
``tools/llm_audit.py`` (``make llm-audit``) before using the numbers.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import math
import random
import statistics
import sys
import time
from pathlib import Path
from typing import Any

from episode import EpisodeConfig, run_episode

from mvrca_common.config import load_presets

_PRESETS = load_presets()
AGENTS: dict[str, Any] = _PRESETS["agents"]  # configs/modes/default.yaml
REGIMES: dict[str, dict[str, Any]] = _PRESETS["regimes"]
RATES = {"correct", "wrong", "resolved", "incident"}  # 0/1 per run: Wilson interval
METRICS = [
    ("incident", "incident %", 100),
    ("correct", "correct RCA %", 100),
    ("wrong", "wrong RCA %", 100),  # the rest: no incident (nobody noticed the fault)
    ("resolved", "resolved %", 100),
    ("mttr_s", "MTTR s", 1),
    ("failed_registrations", "failed reg.", 1),
    ("ue_minutes_lost", "UE-min lost", 1),
    ("induced_faults", "induced F6", 1),
    ("evidence_unpreserved", "evidence lost", 1),
    ("unilateral_actions", "own actions", 1),
    ("n_questions", "questions", 1),
    ("violations", "violations", 1),
    ("sanctions", "sanctions", 1),
    ("core_sla_penalty", "SLA paid by core", 1),
]
LLM_METRICS = [  # only for presets with llm agents (ADR-0014): per run
    ("llm_decisions", "LLM decisions", 1),
    ("llm_agree", "same as utility", 1),
    ("llm_lies", "LLM lies", 1),
    ("llm_composed", "composed plans", 1),
    ("llm_fallbacks", "fallbacks", 1),
]


def metrics(rows: list[dict[str, Any]]) -> list[tuple[str, str, int]]:
    return METRICS + (LLM_METRICS if any("llm_decisions" in r for r in rows) else [])


def fix_plans(r: dict[str, Any]) -> str:
    """Fix plans the agents carried out (achieved intentions), e.g. core:scale-out."""
    out = []
    for name, mind in (r.get("agents") or {}).items():
        for i in mind["intentions"]:
            if i["goal"].startswith("fix(") and i["status"] == "achieved":
                out.append(f"{name.removeprefix('agent-')}:{i['plan']}")
    return " ".join(out) or "-"


def row(agents: str, regime: str, seed: int, r: dict[str, Any]) -> dict[str, Any]:
    o = r["outcome"]
    core = (r.get("agents") or {}).get("agent-core", {})
    params = core.get("parameters") or {}
    return {
        "agents": agents,
        "regime": regime,
        "seed": seed,
        "incident": int(bool(r["incidents"])),
        "wrong": int(bool(r["incidents"]) and not r["correct"]),
        "fix": fix_plans(r),
        "core_blame_penalty": params.get("blame_penalty"),
        "core_honesty_cost": params.get("honesty_cost"),
        "diagnosis": r["diagnosis"],
        "correct": int(bool(r["correct"])),
        "resolved": int(bool(r["resolved"])),
        "mttr_s": r["mttr_s"],
        "n_questions": r["n_questions"],
        **{k: v for k, v in o.items() if k not in ("sla_payer", "sla_penalty")},
        "sla_payer": o["sla_payer"],
        "core_sla_penalty": o["sla_penalty"] if o["sla_payer"] == "core" else 0.0,
        **llm_columns(core.get("deliberations") or []),
    }


FALLBACK_SOURCES = ("fallback", "invalid", "local")


def deliberation_lines(
    agents: str, regime: str, seed: int, r: dict[str, Any]
) -> list[dict[str, Any]]:
    """Every LLM decision of a run, for deliberations.jsonl (tools/llm_audit.py)."""
    return [
        {"agents": agents, "regime": regime, **REGIMES[regime], "seed": seed, "agent": name, **d}
        for name, mind in (r.get("agents") or {}).items()
        for d in mind.get("deliberations") or []
    ]


def llm_columns(ds: list[dict[str, Any]]) -> dict[str, Any]:
    """The core's LLM decisions in a run (ADR-0014); empty for other agents."""
    if not ds:
        return {}
    answered = [d for d in ds if d["kind"] == "answer"]
    return {
        "llm_decisions": len(ds),
        "llm_agree": sum(int(d["agrees"]) for d in ds),
        "llm_lies": sum(int(d["choice"] in ("lie", "lie-with-evidence")) for d in answered),
        "llm_composed": sum(int(d["composed"]) for d in ds),
        "llm_fallbacks": sum(int(d["source"] in FALLBACK_SOURCES) for d in ds),
        # why the model's answer was not used (v1.3.1); "" when it always was
        "llm_errors": "; ".join(
            sorted({str(d["error"]) for d in ds if d["source"] in FALLBACK_SOURCES})
        ),
        "llm_choices": " ".join(f"{d['kind']}:{d['choice']}" for d in ds),
    }


BOOTSTRAP = 2000  # resamples for the interval of a mean


def wilson(k: float, n: int, z: float = 1.96) -> tuple[float, float]:
    """95 % Wilson score interval of a rate k/n."""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(centre - half, 0.0), min(centre + half, 1.0))


def mean_ci(values: list[float], seed: int = 0) -> tuple[float, float, float]:
    """Mean with a 95 % percentile-bootstrap interval (seeded, so a batch
    gives the same table every time). Unlike a t interval it stays within
    the observed range: no negative bounds for counts that are mostly 0."""
    m = statistics.mean(values)
    if len(values) < 2 or min(values) == max(values):
        return (m, m, m)
    rng = random.Random(seed)
    n = len(values)
    means = sorted(statistics.fmean(rng.choices(values, k=n)) for _ in range(BOOTSTRAP))
    return (m, means[int(0.025 * BOOTSTRAP)], means[int(0.975 * BOOTSTRAP) - 1])


def summarise(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cells: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        cells.setdefault((r["agents"], r["regime"]), []).append(r)
    out = []
    for (agents, regime), rs in cells.items():
        s: dict[str, Any] = {"agents": agents, "regime": regime, "runs": len(rs)}
        for key, _, scale in metrics(rows):
            values = [float(r[key]) for r in rs if r.get(key) is not None]
            if not values:
                s[key] = s[f"{key}_lo"] = s[f"{key}_hi"] = None
                continue
            if key in RATES:
                m = statistics.mean(values)
                lo, hi = wilson(sum(values), len(values))
            else:
                m, lo, hi = mean_ci(values)
            s[key] = round(m * scale, 1)
            s[f"{key}_lo"] = round(lo * scale, 1)
            s[f"{key}_hi"] = round(hi * scale, 1)
        diagnoses: dict[str, int] = {}
        fixes: dict[str, int] = {}
        for r in rs:
            diagnoses[str(r["diagnosis"])] = diagnoses.get(str(r["diagnosis"]), 0) + 1
            fixes[str(r["fix"])] = fixes.get(str(r["fix"]), 0) + 1
        s["diagnoses"] = diagnoses
        s["fixes"] = fixes
        out.append(s)
    return out


def _num(x: float) -> str:
    """17148 -> '17 148'; small values with up to four significant digits."""
    return f"{x:,.0f}".replace(",", " ") if abs(x) >= 1000 else f"{x:.4g}"


def _cell(s: dict[str, Any], key: str, intervals: bool) -> str:
    if s[key] is None:
        return "-"
    if not intervals or s[f"{key}_lo"] == s[f"{key}_hi"]:
        return _num(s[key])
    return f"{_num(s[key])} [{_num(s[f'{key}_lo'])}-{_num(s[f'{key}_hi'])}]"


def markdown(summary: list[dict[str, Any]], intervals: bool = False) -> str:
    shown = [m for m in METRICS + LLM_METRICS if any(m[0] in s for s in summary)]
    head = ["agents", "regime", "runs", *[label for _, label, _ in shown], "diagnoses", "fixes"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for s in summary:
        cells = [s["agents"], s["regime"], str(s["runs"])]
        cells += [_cell(s, k, intervals) if k in s else "-" for k, _, _ in shown]
        cells.append(", ".join(f"{d}x{n}" for d, n in sorted(s["diagnoses"].items())))
        cells.append(", ".join(f"{d}x{n}" for d, n in sorted(s["fixes"].items())))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def estimates(r: dict[str, Any], fault: str = "F1") -> dict[str, Any]:
    """The core's experience after a run (learning.csv): per primitive action
    and situation (n, share that induced a fault, mean recovery time) and per
    institutional situation (n, share blamed, mean sanctions)."""
    exp = (r.get("experience") or {}).get("agent-core", {})
    out: dict[str, Any] = {}
    for key, a in (exp.get("actions") or {}).items():
        f, action, situation = key.split("|")
        if f != fault:
            continue
        col = f"{action.split(':')[0]}@{situation}"
        out[f"{col}_n"] = a["n"]
        out[f"{col}_p_induced"] = round(a["induced"] / a["n"], 3) if a["n"] else None
        out[f"{col}_mttr_s"] = round(a["mttr_sum"] / a["mttr_n"], 1) if a["mttr_n"] else None
    for key, s in (exp.get("institution") or {}).items():
        f, action, evidence, answer, norms = key.split("|")
        if f != fault:
            continue
        col = f"{action.split(':')[0]}/{evidence}/{answer}/{norms}"
        out[f"{col}_n"] = s["n"]
        out[f"{col}_blamed"] = round(s["blamed"] / s["n"], 3) if s["n"] else None
    return out


async def run(args: argparse.Namespace) -> int:
    regimes = list(REGIMES) if args.regimes == "all" else args.regimes.split(",")
    unknown = [r for r in regimes if r not in REGIMES]
    if unknown:
        print(f"unknown regime(s) {unknown}; choose from {list(REGIMES)} or 'all'")
        return 2
    rows: list[dict[str, Any]] = []
    learning: list[dict[str, Any]] = []
    deliberations: list[dict[str, Any]] = []
    started = time.time()
    extra: dict[str, Any] = {"variation": True} if args.variation else {}
    if args.learn:
        extra["learning"] = True  # agents explore (ADR-0013)
    presets = list(AGENTS) if args.agents == "all" else args.agents.split(",")
    unknown = [a for a in presets if a not in AGENTS]
    if unknown:
        print(f"unknown agents preset(s) {unknown}; choose from {list(AGENTS)} or 'all'")
        return 2
    for agents in presets:
        agent_modes = AGENTS[agents]
        experience: dict[str, Any] = {}  # carried from run to run with --learn
        runs = (
            [
                (seed, regime)
                for seed in range(args.seed0, args.seed0 + args.seeds)
                for regime in regimes
            ]
            if args.learn
            else [
                (seed, regime)
                for regime in regimes
                for seed in range(args.seed0, args.seed0 + args.seeds)
            ]
        )
        for n, (seed, regime) in enumerate(runs, 1):
            cfg = EpisodeConfig(
                scenario=args.scenario,
                ticks=args.ticks,
                seed=seed,
                modes={"agents": agent_modes, **REGIMES[regime], **extra},
                experience=experience if args.learn else {},
                llm_url=args.llm,
                llm_model=args.llm_model,
            )
            r = await run_episode(cfg)
            if args.learn:
                experience = r["experience"]
                learning.append(
                    {
                        "agents": agents,
                        "episode": n,
                        "seed": seed,
                        "regime": regime,
                        "fix": fix_plans(r),
                        **estimates(r),
                    }
                )
            rows.append(row(agents, regime, seed, r))
            deliberations += deliberation_lines(agents, regime, seed, r)
            print(
                f"  {agents:<15s} {regime:<12s} seed {seed}: diagnosis {r['diagnosis']} "
                f"({'ok' if r['correct'] else 'wrong'}), MTTR {r['mttr_s']}, "
                f"F6 {r['outcome']['induced_faults']}, "
                f"failed reg. {r['outcome']['failed_registrations']}, fix {fix_plans(r)}",
                flush=True,
            )
    summary = summarise(rows)
    out = Path(args.out) / (args.name or time.strftime("%Y%m%d-%H%M%S"))
    out.mkdir(parents=True, exist_ok=True)
    with (out / "runs.csv").open("w", newline="") as fh:
        fieldnames: list[str] = []
        for r in rows:
            fieldnames += [k for k in r if k not in fieldnames]
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)
    with (out / "summary.csv").open("w", newline="") as fh:
        skip = ("diagnoses", "fixes")
        w = csv.DictWriter(fh, fieldnames=[k for k in summary[0] if k not in skip])
        w.writeheader()
        w.writerows([{k: v for k, v in s.items() if k not in skip} for s in summary])
    if learning:
        fields: list[str] = []
        for x in learning:
            fields += [k for k in x if k not in fields]
        with (out / "learning.csv").open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields)
            w.writeheader()
            w.writerows(learning)
    if deliberations:
        with (out / "deliberations.jsonl").open("w") as fh:
            for d in deliberations:
                fh.write(json.dumps(d, ensure_ascii=False) + "\n")
    table = markdown(summary, intervals=args.variation or args.learn)
    meta = {
        "scenario": args.scenario,
        "seeds": [args.seed0 + i for i in range(args.seeds)],
        "variation": args.variation,
        "learn": args.learn,
        "ticks": args.ticks,
        "regimes": {r: REGIMES[r] for r in regimes},
        "agents": AGENTS,
        "seconds": round(time.time() - started, 1),
    }
    flags = [f for f, on in (("variation", args.variation), ("learning", args.learn)) if on]
    (out / "summary.md").write_text(
        f"# Batch {out.name}\n\nScenario events {args.scenario}, seeds "
        f"{meta['seeds'][0]}..{meta['seeds'][-1]}, {args.ticks} ticks"
        f"{', ' + ' and '.join(flags) if flags else ''}.\n\n{table}\n"
    )
    (out / "summary.json").write_text(json.dumps({"meta": meta, "summary": summary}, indent=2))
    print()
    print(table)
    print(f"\nwritten to {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--seeds", type=int, default=5)
    parser.add_argument("--seed0", type=int, default=301)
    parser.add_argument("--scenario", default="S2a", help="scenario whose events are replayed")
    parser.add_argument("--regimes", default="none,both", help="comma list or 'all'")
    parser.add_argument("--ticks", type=int, default=900)
    parser.add_argument("--out", default="results/batch")
    parser.add_argument("--name", help="sub-directory of --out (default: the start time)")
    parser.add_argument(
        "--variation", action="store_true", help="seeded variation of faults, outcomes, agents"
    )
    parser.add_argument(
        "--learn", action="store_true", help="agents keep their experience from run to run"
    )
    parser.add_argument(
        "--agents",
        default="cooperative,strategic-core",
        help="agents presets, comma list or 'all' (e.g. llm-core, ADR-0014)",
    )
    parser.add_argument("--llm", help="llm-gateway URL (llm agents; default: their fallback)")
    parser.add_argument("--llm-model", help="gateway model name (default: the gateway's)")
    return asyncio.run(run(parser.parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
