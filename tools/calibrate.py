"""Monte-Carlo calibration of P(feature | fault) on the simulator.

For each hypothesis (F1 as in S2a, F2 as in S2b, F3 as in S1, F6 as a
storm after an AMF change) and each seed, the case is run until the
coordinator would open an incident (first network-level alarm), then every
tier-1 and tier-2 feature is measured at several delays after detection,
exactly as the agents compute them. The frequencies, with Laplace smoothing,
are written as a likelihood table.

    uv run python tools/calibrate.py --seeds 12 --out configs/likelihood/default.json
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import logging
import sys
import time
from collections import defaultdict
from pathlib import Path

from netsim.runtime import Runtime
from netsim.settings import load

from mvrca_common.config import configs_dir
from mvrca_common.diagnosis import LikelihoodModel, extract, load_questions, tier1_features
from mvrca_common.schemas import ScenarioEvent, ScenarioSpec

# hypothesis -> events of the calibration case (seconds after the start)
CASES: dict[str, list[tuple[float, str]]] = {
    "F1": [(60, "C2"), (90, "F1")],
    "F2": [(60, "F2"), (90, "C1")],
    "F3": [(120, "F3")],
    "F6": [(60, "C2"), (90, "C1"), (120, "F6")],
}
DETECT_RULES = {"REG_SR_DEGRADED", "PDU_SR_DEGRADED"}
# Whether something changed recently depends on the operator's change
# calendar, not on the fault; these features are reported as context but
# kept out of the likelihood model.
CONTEXT_FEATURES = {"t1_amf_version_changed", "n2_route_changed"}


async def run_case(
    hypothesis: str, seed: int, offsets: list[int], population: int
) -> list[dict[str, bool]]:
    settings = load()
    settings.telemetry.enabled = False
    settings.ue.population = population
    rt = Runtime(settings)
    scenario = f"calibration-{hypothesis}"
    rt.scenarios[scenario] = ScenarioSpec(
        scenario_id=scenario,
        title=scenario,
        ground_truth=[hypothesis],
        events=[ScenarioEvent(at_s=at, fault=f) for at, f in CASES[hypothesis]],
    )
    questions = load_questions(configs_dir() / "diagnosis" / "questions.yaml")
    baseline = {nf.name: nf.version for nf in rt.topology.nfs}
    await rt.start_scenario(scenario, seed=seed)
    detected: float | None = None
    samples: list[dict[str, bool]] = []
    pending = sorted(offsets)
    for _ in range(1500):
        await rt.tick()
        now = rt.sim.sim_time
        if detected is None and any(a.rule in DETECT_RULES for a in rt.alarms.active()):
            detected = now
        if detected is None or not pending or now < detected + pending[0]:
            continue
        pending.pop(0)
        window = list(rt.sim.history)[-30:]
        feats = tier1_features(window, baseline)
        for q in questions.values():
            data = rt.tier2.inspect(q.element, q.kind, q.window_s)
            feats[q.feature] = extract(q.feature, data, now)
        samples.append(feats)
        if not pending:
            break
    return samples


async def calibrate(seeds: int, offsets: list[int], population: int) -> LikelihoodModel:
    counts: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for h in CASES:
        for i in range(seeds):
            seed = 1000 + 37 * i
            started = time.monotonic()
            samples = await run_case(h, seed, offsets, population)
            for feats in samples:
                for f, v in feats.items():
                    counts[f][h][0] += int(v)
                    counts[f][h][1] += 1
            print(
                f"{h} seed={seed}: {len(samples)} samples ({time.monotonic() - started:.1f} s)",
                file=sys.stderr,
            )
    features: dict[str, dict[str, float]] = {}
    for f, by_h in sorted(counts.items()):
        if f in CONTEXT_FEATURES:
            continue
        features[f] = {}
        for h in CASES:
            k, n = by_h[h]
            p = (k + 1) / (n + 2)
            features[f][h] = round(min(max(p, 0.02), 0.98), 3)
    return LikelihoodModel(
        hypotheses=list(CASES),
        features=features,
        meta={
            "generated": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            "cases": {h: [f"{f}@{at:.0f}s" for at, f in ev] for h, ev in CASES.items()},
            "seeds": seeds,
            "offsets_after_detection_s": offsets,
            "population": population,
            "smoothing": "Laplace, clipped to [0.02, 0.98]",
            "context_features": sorted(CONTEXT_FEATURES),
        },
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--seeds", type=int, default=12)
    parser.add_argument("--offsets", default="30,60,120", help="seconds after detection")
    parser.add_argument("--population", type=int, default=100_000)
    parser.add_argument("--out", default=str(configs_dir() / "likelihood" / "default.json"))
    args = parser.parse_args(argv)
    logging.disable(logging.CRITICAL)
    offsets = [int(x) for x in args.offsets.split(",")]
    model = asyncio.run(calibrate(args.seeds, offsets, args.population))
    model.save(Path(args.out))
    width = max(len(f) for f in model.features)
    print(f"{'feature':{width}s}  " + "  ".join(f"{h:>5s}" for h in model.hypotheses))
    for f, ps in model.features.items():
        print(f"{f:{width}s}  " + "  ".join(f"{ps[h]:5.2f}" for h in model.hypotheses))
    print(f"written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
