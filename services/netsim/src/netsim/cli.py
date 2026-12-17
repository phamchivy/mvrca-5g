"""Headless run for quick checks and batch experiments.

Examples::

    netsim-run --ticks 900 --reregister 0.5@300/30
    netsim-run --scenario S2a --ticks 900
    netsim-run --fault F3@120 --ticks 600
    netsim-run --scenario S2a --action core:rollback:amf@420 --ticks 900

prints network KPIs every ``--every`` ticks. ``--reregister F@T/W`` makes a
fraction F of registered UEs re-register at tick T over a window of W seconds.
``--fault ID@T`` injects a catalogue fault at tick T (repeatable).
``--scenario ID`` resets the simulator with the scenario seed, warms up and
replays its events; ticks are counted from the scenario start.
``--action DOMAIN:ACTION:TARGET[,TARGET]@T`` executes a remediation action at
tick T (repeatable); ``snapshot`` as ACTION takes a tier-2 snapshot.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys

from netsim.actions import ActionError
from netsim.evidence import Tier2Error
from netsim.runtime import Runtime
from netsim.settings import load


def _parse_rereg(spec: str) -> tuple[float, int, float]:
    frac, rest = spec.split("@")
    tick, window = rest.split("/") if "/" in rest else (rest, "30")
    return float(frac), int(tick), float(window)


def _parse_fault(spec: str) -> tuple[str, int]:
    fault, tick = spec.split("@")
    return fault, int(tick)


def _parse_action(spec: str) -> tuple[str, str, list[str], int]:
    body, tick = spec.rsplit("@", 1)
    domain, action, targets = body.split(":", 2)
    return domain, action, targets.split(","), int(tick)


def _top_failure(failures: dict[tuple[str, str, str], float]) -> str:
    if not failures:
        return "-"
    totals: dict[tuple[str, str], float] = {}
    for (_proc, element, cause), n in failures.items():
        totals[(element, cause)] = totals.get((element, cause), 0.0) + n
    (element, cause), n = max(totals.items(), key=lambda kv: kv[1])
    return f"{element}:{cause}({n:.0f})"


async def _run(args: argparse.Namespace) -> int:
    if args.verbose:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    else:
        logging.disable(logging.CRITICAL)
    settings = load()
    settings.telemetry.enabled = False
    runtime = Runtime(settings)
    if args.list:
        for f in runtime.catalog.values():
            print(f"{f.id:4s} {f.category:8s} {f.owner_domain:10s} {f.title}")
        for s in runtime.scenarios.values():
            print(f"{s.scenario_id:4s} scenario  truth={','.join(s.ground_truth):8s} {s.title}")
        return 0
    if args.scenario:
        await runtime.start_scenario(args.scenario)
    start_tick = runtime.sim.tick
    rereg = _parse_rereg(args.reregister) if args.reregister else None
    faults = [_parse_fault(f) for f in args.fault]
    actions = [_parse_action(a) for a in args.action]
    header = (
        "   t  reg_sr  pdu_sr  reg/s  registered retrying backoff  top_nf(cpu/drop)     top_failure"
    )
    if not args.json:
        print(header)
    for _ in range(args.ticks):
        t = runtime.sim.tick - start_tick + 1
        if rereg and t == rereg[1]:
            runtime.sim.force_reregistration(rereg[0], rereg[2])
        for fault, at in faults:
            if t == at:
                runtime.inject(fault)
        for domain, action, targets, at in actions:
            if t != at:
                continue
            try:
                if action == "snapshot":
                    for target in targets:
                        snap, items = runtime.tier2.snapshot(domain, target, actor="cli")
                        if not args.json:
                            print(f"  >> t={t} {snap.snapshot_id} of {target}: {len(items)} items")
                    continue
                record = runtime.actions.execute(domain, action, targets, actor="cli")
            except (ActionError, Tier2Error) as exc:
                print(f"  >> t={t} {domain}:{action} failed: {exc}")
                continue
            if not args.json:
                print(f"  >> t={t} {record.action_id} {domain}:{action} {','.join(targets)}")
                for line in record.effects:
                    print(f"       {line}")
                for d in record.evidence_destroyed:
                    kept = f", preserved by {d.preserved_by}" if d.preserved_by else ""
                    print(f"       evidence destroyed on {d.element}: {len(d.kinds)} kinds{kept}")
        result = await runtime.tick()
        if t % args.every:
            continue
        k = result.snapshot.network
        if args.json:
            print(json.dumps({"t": t, **k.model_dump()}))
            continue
        top = max(result.snapshot.nfs.values(), key=lambda m: (m.cpu_utilization, m.drop_ratio))
        print(
            f"{t:4d} {k.registration_success_ratio:6.3f} "
            f"{k.pdu_success_ratio:6.3f} {k.registration_attempts:6.0f} "
            f"{k.ue_registered:10d} {k.ue_retrying:8d} {k.ue_backoff:7d}  "
            f"{top.nf + f'({top.cpu_utilization:.2f}/{top.drop_ratio:.2f})':19s}  "
            f"{_top_failure(result.failures)}"
        )
    if not args.json:
        active = runtime.alarms.active()
        print(f"active alarms: {len(active)}")
        for a in active:
            print(f"  {a.severity:8s} {a.rule:18s} {a.target:10s} {a.text}")
        print("faults (ground truth):")
        for inst in runtime.faults.instances:
            state = (
                "active"
                if inst.active
                else f"cleared at {inst.cleared_at:.0f} by {inst.cleared_by}"
            )
            cause = f" caused by {inst.caused_by}" if inst.caused_by else ""
            print(f"  {inst.instance_id:8s} t={inst.started_at:.0f} {state}{cause}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--ticks", type=int, default=600)
    parser.add_argument("--every", type=int, default=30)
    parser.add_argument("--reregister", help="F@T/W, e.g. 0.5@300/30")
    parser.add_argument("--fault", action="append", default=[], help="ID@T, e.g. F1@120")
    parser.add_argument("--scenario", help="scenario id, e.g. S1")
    parser.add_argument(
        "--action",
        action="append",
        default=[],
        help="DOMAIN:ACTION:TARGET[,TARGET]@T, e.g. core:rollback:amf@420",
    )
    parser.add_argument("--list", action="store_true", help="list faults and scenarios")
    parser.add_argument("--json", action="store_true", help="JSON lines output")
    parser.add_argument("--verbose", action="store_true", help="print NF and alarm logs")
    return asyncio.run(_run(parser.parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
