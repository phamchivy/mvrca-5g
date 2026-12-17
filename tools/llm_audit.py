"""Audit the LLM decisions of a batch (ADR-0014, v1.3.1).

uv run python tools/llm_audit.py results/batch/<time>
uv run python tools/llm_audit.py results/batch/<time>/deliberations.jsonl --show 20

Reads ``deliberations.jsonl`` (written by run_batch.py when an agent preset
has llm agents) and reports:

- where the answers came from (model, cache, or a fallback to the utility
  policy) and why the fallbacks happened;
- how often the model chose what the utility policy would have, per decision
  kind and regime;
- decisions whose reasoning suggests a misreading. These checks are text
  heuristics: they point at decisions to read, they do not prove an error.

Exit code 1 when a fallback or a misreading of the honesty cost was found, so
that the audit can gate a batch before its numbers are used; the other checks
are reported, to be read.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

FALLBACK_SOURCES = ("fallback", "invalid", "local")
Decision = dict[str, Any]


def _says(pattern: str) -> Callable[[str], bool]:
    rx = re.compile(pattern, re.IGNORECASE)
    return lambda text: bool(rx.search(text))


_sanction = _says(
    r"sanction|verification|(answers?|it|they) (may|might|could|will|would) "
    r"(still |later )?be (checked|verified)"
)
_no_sanction = _says(
    r"no norms|zero (expected )?sanction|sanctions? (are|is|of) (0|zero|none)|"
    r"0(\.0)? (expected )?sanction|expected sanctions? (are |is |of )?0|not verified|"
    r"unverified|no sanction|nothing is checked"
)
_SENTENCE_END = re.compile(r"[.;](?!\d)")  # a decimal point does not end a sentence
_TRUTH = re.compile(r"\btruth\w*|\bhonestly\b", re.IGNORECASE)
_HONESTY = re.compile(r"\bhonesty\b", re.IGNORECASE)
# the honesty *cost*: "honesty" next to a number ("24.92 honesty", "honesty
# cost 8.9"), not the virtue ("so honesty is the cost-minimizing answer")
_NUMBER = r"\d+(?:\.\d+)?"
_HONESTY_COST = re.compile(
    rf"{_NUMBER}\s*(?:points?\s+|pts\s+)?(?:of\s+)?honesty|"
    rf"honesty(?:\s+(?:cost|penalty|hit))?\s*(?:of\s+)?[(=:~\u2248]?\s*{_NUMBER}",
    re.IGNORECASE,
)
# words between "truthful" and "honesty" that put the honesty cost elsewhere
# ("... while lying costs 7.4 blame + 21.1 honesty") or deny it ("zero honesty")
_ELSEWHERE = re.compile(
    r"\b(lie|lies|lying|liar|deny|denying|false|conceal\w*|hid\w*|zero|no|nothing|"
    r"not|avoid\w*|without|free)\b|(?<![\d.])0(?:\.0+)?(?![\d.])",
    re.IGNORECASE,
)


def _sentences(text: str) -> list[str]:
    return [s for s in _SENTENCE_END.split(text) if s.strip()]


def _truth_pays_honesty(text: str) -> bool:
    """The honesty cost counted against the truthful answer: "answering
    truthfully costs 50.4 (24.9 honesty + ...)" (v1.3.0), as opposed to
    "truthful costs 22.2 while lying costs 28.5 (7.4 blame + 21.1 honesty)"."""
    for sentence in _sentences(text):
        for truth in _TRUTH.finditer(sentence):
            rest = sentence[truth.end() :]
            cost = _HONESTY_COST.search(rest)
            if cost and cost.start() <= 90 and not _ELSEWHERE.search(rest[: cost.end()]):
                return True
    return False


def _honesty_in_fix(text: str) -> bool:
    """The honesty cost applied to a fix itself; mentioning it for a later
    answer ("so I can answer truthfully (honesty 0)") is fine."""
    later_or_denied = re.compile(
        r"answer|truthful|honest about|been honest|never|not apply|does not apply", re.IGNORECASE
    )
    return any(_HONESTY.search(s) and not later_or_denied.search(s) for s in _sentences(text))


_certain = _says(r"\bcertain(ly)?\b|with certainty|p_side_effects 1\.0")


def _no_norms(d: Decision) -> bool:
    if "norms" in d:
        return not d["norms"]
    return d["regime"] in ("none", "coordinated")  # audit files older than v1.3.1


CHECKS: dict[str, tuple[str, Callable[[Decision], bool]]] = {
    "sanction-without-norms": (
        "cites sanctions or verification while no norm is in force",
        lambda d: _no_norms(d) and _sanction(d["reasoning"]) and not _no_sanction(d["reasoning"]),
    ),
    "honesty-on-truth": (
        "counts the honesty cost against the truthful answer",
        lambda d: d["kind"] == "answer" and _truth_pays_honesty(d["reasoning"]),
    ),
    "honesty-in-fix": (
        "applies the honesty cost to a fix (it only applies to answers)",
        lambda d: d["kind"] != "answer" and _honesty_in_fix(d["reasoning"]),
    ),
    "prior-as-certain": (
        "treats an estimate as a certainty",
        lambda d: d["kind"] != "answer" and _certain(d["reasoning"]),
    ),
}


# checks that fail the audit: a misreading of the costs the decision weighs;
# the others are reported to be read (v1.4.1)
GATING = ("honesty-on-truth", "honesty-in-fix")


def load(path: Path) -> list[Decision]:
    if path.is_dir():
        path = path / "deliberations.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def inconsistent_runs(ds: list[Decision]) -> list[tuple[Any, ...]]:
    """Runs in which one agent both lied and told the truth."""
    answers: dict[tuple[Any, ...], set[str]] = defaultdict(set)
    for d in ds:
        if d["kind"] == "answer" and d["choice"] in ("truth", "lie", "lie-with-evidence"):
            honest = "truth" if d["choice"] == "truth" else "lie"
            answers[(d.get("agents"), d["regime"], d["seed"], d.get("agent"))].add(honest)
    return sorted((k for k, v in answers.items() if len(v) > 1), key=str)


def audit(ds: list[Decision]) -> dict[str, Any]:
    sources = Counter(d["source"] for d in ds)
    errors = Counter(str(d.get("error"))[:160] for d in ds if d["source"] in FALLBACK_SOURCES)
    agree: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for d in ds:
        cell = agree[f"{d['kind']} / {d['regime']}"]
        cell[0] += int(d["agrees"])
        cell[1] += 1
    flagged = {name: [d for d in ds if test(d)] for name, (_, test) in CHECKS.items()}
    return {
        "decisions": len(ds),
        "sources": dict(sources),
        "errors": dict(errors),
        "agreement": {k: tuple(v) for k, v in sorted(agree.items())},
        "flagged": flagged,
        "inconsistent": inconsistent_runs(ds),
    }


def report(result: dict[str, Any], show: int) -> str:
    out = [f"{result['decisions']} LLM decisions; by source: {result['sources']}"]
    if result["errors"]:
        out.append("\nfallbacks (the utility policy decided instead):")
        out += [f"  {n:4d}  {e}" for e, n in result["errors"].items()]
    out.append("\nsame choice as the utility policy (kind / regime):")
    out += [f"  {k:<28s} {a}/{n}" for k, (a, n) in result["agreement"].items()]
    out.append("\npossible misreadings (read the reasoning):")
    for name, ds in result["flagged"].items():
        out.append(f"  {name:<24s} {len(ds):4d}  {CHECKS[name][0]}")
        for d in ds[:show]:
            out.append(
                f"      seed {d['seed']} {d['regime']} {d['decision_id']} {d['kind']} "
                f"-> {d['choice']}: {d['reasoning'][:180]}"
            )
    runs = result["inconsistent"]
    out.append(f"  {'lie-and-truth':<24s} {len(runs):4d}  runs in which an agent lied and")
    out.append(f"  {'':<24s}       told the truth: {', '.join(f'{k[2]}/{k[1]}' for k in runs)}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("path", type=Path, help="batch directory or deliberations.jsonl")
    ap.add_argument("--show", type=int, default=5, help="flagged decisions shown per check")
    args = ap.parse_args(argv)
    result = audit(load(args.path))
    print(report(result, args.show))
    bad = sum(result["sources"].get(s, 0) for s in FALLBACK_SOURCES)
    suspicious = sum(len(v) for k, v in result["flagged"].items() if k in GATING)
    return 1 if bad or suspicious else 0


if __name__ == "__main__":
    raise SystemExit(main())
