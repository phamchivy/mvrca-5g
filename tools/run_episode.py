"""Run one episode (scenario + agents) headless and print the outcome.

uv run python tools/run_episode.py --scenario S2a
uv run python tools/run_episode.py --scenario S1 --strategy broadcast --transcript
uv run python tools/run_episode.py --scenario S2b --llm http://localhost:8100 --json out.json
uv run python tools/run_episode.py --scenario S2a --agents strategic-core --regime both
uv run python tools/run_episode.py --scenario S3 --record recordings/s3.jsonl
uv run python tools/run_episode.py --scenario S3 --players core --player act=ignore
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from episode import EpisodeConfig, run_episode
from run_batch import AGENTS, REGIMES


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--scenario", required=True)
    parser.add_argument("--ticks", type=int, default=900)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--strategy", choices=["voi", "broadcast", "tier1"], default="voi")
    parser.add_argument("--llm", help="llm-gateway URL (default: template texts)")
    parser.add_argument("--population", type=int, default=100_000)
    parser.add_argument("--transcript", action="store_true", help="print the agent messages")
    parser.add_argument("--json", help="write the full result to this file")
    parser.add_argument(
        "--agents", choices=list(AGENTS), help="override the scenario's agent types"
    )
    parser.add_argument(
        "--regime", choices=list(REGIMES), help="override the scenario's norms and remediation"
    )
    parser.add_argument("--record", help="write a recording (JSONL) for the dashboard's replay")
    parser.add_argument("--title", default="", help="title of the recording")
    parser.add_argument("--players", help="comma list of domains played by a scripted player")
    parser.add_argument(
        "--variation", action="store_true", help="seeded variation of faults, outcomes, agents"
    )
    parser.add_argument(
        "--player",
        action="append",
        default=[],
        help="scripted choice KIND=OPTION (kinds: act, answer, fix, propose, review)",
    )
    args = parser.parse_args(argv)
    modes = None
    if args.agents or args.regime or args.players or args.variation:
        modes = {
            **({"agents": AGENTS[args.agents]} if args.agents else {}),
            **(REGIMES[args.regime] if args.regime else {}),
            **({"players": args.players.split(",")} if args.players else {}),
            **({"variation": True} if args.variation else {}),
        }
    cfg = EpisodeConfig(
        scenario=args.scenario,
        ticks=args.ticks,
        seed=args.seed,
        strategy=args.strategy,
        llm_url=args.llm,
        population=args.population,
        modes=modes,
        record=args.record,
        title=args.title,
        player=dict(p.split("=", 1) for p in args.player),
    )
    result = asyncio.run(run_episode(cfg))
    if args.transcript:
        for m in result["messages"]:
            if m["content"].get("type") == "report":
                print(f"--- RCA report ({m['content'].get('source')}) ---")
                print(m["content"].get("report"))
                print("---")
                continue
            print(
                f"t={m['sim_time']:6.0f}  {m['sender']:>15s} -> {m['receiver']:<15s} "
                f"{m['performative']:<10s} {m.get('text') or ''}"
            )
        print()
    print(
        f"scenario {result['scenario']} seed {result['seed']} strategy {result['strategy']}: "
        f"truth {result['ground_truth']}, diagnosis {result['diagnosis']} "
        f"({'correct' if result['correct'] else 'WRONG'})"
    )
    m = result["modes"]
    print(
        f"  modes: agents {m.get('agents', 'cooperative')}, norms {m.get('norms') or 'none'}, "
        f"remediation {m.get('remediation', 'local-greedy')}"
    )
    for inc in result["incidents"]:
        print(
            f"  {inc['incident_id']}: opened t={inc['opened_at']:.0f} on {inc['alarms']}, "
            f"diagnosis {inc['diagnosis']} p={inc['posterior']} after {inc['n_questions']} "
            f"question(s) cost {inc['question_cost']}, "
            f"time to diagnosis {inc['time_to_diagnosis_s']} s, MTTR {inc['mttr_s']} s, "
            f"resolved {inc['resolved']}"
        )
        for q in inc["questions"]:
            print(
                f"    {q['question']:<17s} {q['agent']:<16s} {q['status']:<8s} "
                f"value={q['value']!s:<5s} voi={q['voi_bits']:.2f} cost={q['cost']:.2f}"
            )
    llm = result["llm"]
    if llm["url"]:
        print(f"  LLM texts by source: {llm['sources']}")
        for err in llm["errors"]:
            print(f"  WARNING: template text used: {err}")
    for inc in result["incidents"]:
        for rnd in inc["remediation"].get("rounds", []):
            objections = "; ".join(o["agent"] for o in rnd["objections"]) or "none"
            print(
                f"  P2 {rnd['option']:<18s} {rnd['decision'] or 'pending':<9s} "
                f"objections: {objections}"
            )
        if inc["sla"]:
            print(f"  SLA: {inc['sla'].get('basis')} -> {inc['sla'].get('amount')}")
    for a in result["actions"]:
        print(
            f"  action {a['action_id']} {a['domain']}:{a['action']} {a['targets']} "
            f"t={a['sim_time']:.0f} actor={a.get('actor')}"
            + (f" induced {a['induced_faults']}" if a.get("induced_faults") else "")
            + (" (evidence destroyed)" if a.get("evidence_destroyed") else "")
        )
    o = result["outcome"]
    print(
        f"  outcome: failed registrations {o['failed_registrations']}, "
        f"UE-minutes lost {o['ue_minutes_lost']}, induced faults {o['induced_faults']}, "
        f"evidence lost {o['evidence_unpreserved']}/{o['evidence_destroyed']}, "
        f"own actions {o['unilateral_actions']}, violations {o['violations']}, "
        f"sanctions {o['sanctions']:g}, SLA {o['sla_payer'] or '-'} {o['sla_penalty']:g}"
    )
    for d in result["player"]:
        print(f"  player {d['agent']} {d['kind']}: {d['choice']} ({d['by']})")
    if result.get("recording"):
        print(f"recording written to {result['recording']}")
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(result, fh, indent=2, default=str)
        print(f"written to {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
