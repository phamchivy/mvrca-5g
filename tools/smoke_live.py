"""Smoke test of the running stack through the game master.

uv run python tools/smoke_live.py                 # S4 at x20 on http://localhost:8200
uv run python tools/smoke_live.py --scenario S3 --gm http://localhost:8200

Starts the scenario, follows the live events until the incident closes (or
the timeout) and checks the outcome the episode harness predicts for seed
301: S4 diagnoses F1 without own actions or induced faults, S3 ends at the
induced storm F6 after a private rollback. Exit code 0 when it matches.
"""

from __future__ import annotations

import argparse
import sys
import time
from typing import Any

import httpx

EXPECTED: dict[str, dict[str, Any]] = {
    "S4": {"diagnosis": "F1", "own_actions": 0, "induced": 0},
    "S3": {"diagnosis": "F6", "own_actions": 1, "induced": 1},
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--gm", default="http://localhost:8200", help="game master URL")
    parser.add_argument("--scenario", default="S4", choices=list(EXPECTED))
    parser.add_argument("--speed", type=float, default=20)
    parser.add_argument("--timeout", type=float, default=180, help="wall-clock seconds")
    args = parser.parse_args(argv)
    with httpx.Client(base_url=args.gm, timeout=10) as gm:
        try:
            gm.get("/health").raise_for_status()
        except httpx.HTTPError as exc:
            print(f"game master not reachable at {args.gm}: {exc} (make up-dev?)")
            return 2
        before = gm.get("/v1/state").json()["session"]["session_id"]
        start = gm.post("/v1/session/start", json={"scenario": args.scenario, "speed": args.speed})
        start.raise_for_status()
        print(f"{args.scenario} started at x{args.speed:g}; waiting for the incident to close")
        cursor = 0
        diagnosis, closed, own, induced = None, False, 0, 0
        requested: set[str] = set()
        actions: list[str] = []
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline and not closed:
            live = gm.get("/v1/live/events", params={"since": cursor}).json()
            if live["session"]["session_id"] == before:  # the new session is not open yet
                time.sleep(0.5)
                continue
            for e in live["events"]:
                d, kind = e["data"], e["data"].get("type")
                content = d.get("content") or {}
                ctype = content.get("type")
                if ctype == "diagnosis":
                    diagnosis = content["diagnosis"]
                    print(f"  t={e['t']:.0f} diagnosis {diagnosis} (p={content['posterior']:.2f})")
                elif ctype == "remediated":
                    requested |= {
                        s["action_id"] for s in content.get("steps", []) if "action_id" in s
                    }
                elif ctype == "incident-closed":
                    closed = True
                    print(f"  t={e['t']:.0f} incident closed, MTTR {content['mttr_s']:.0f} s")
                elif kind == "action-executed":
                    actions.append(d["payload"]["action_id"])
                    print(
                        f"  t={e['t']:.0f} action {d['payload']['domain']}:{d['payload']['action']}"
                    )
                elif kind == "fault-injected" and d["payload"]["category"] == "induced":
                    induced += 1
            cursor = live["next"]
            time.sleep(1)
        own = sum(1 for a in actions if a not in requested)
    exp = EXPECTED[args.scenario]
    got = {"diagnosis": diagnosis, "own_actions": own, "induced": induced}
    ok = closed and got == exp
    print(
        f"{'OK' if ok else 'MISMATCH'}: expected {exp}, got {got}"
        + ("" if closed else " (incident not closed before the timeout)")
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
