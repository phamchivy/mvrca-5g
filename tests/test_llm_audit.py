"""LLM decision records of a batch and their audit (tools/llm_audit.py, v1.3.1)."""

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from llm_audit import audit, main
from run_batch import deliberation_lines, llm_columns


def decision(**kw: Any) -> dict[str, Any]:
    d = {
        "agents": "llm-core",
        "regime": "coordinated",
        "norms": [],
        "seed": 301,
        "agent": "agent-core",
        "decision_id": "agent-core-l001",
        "kind": "answer",
        "choice": "truth",
        "utility_choice": "truth",
        "agrees": True,
        "composed": False,
        "reasoning": "The evidence shows it; truthful.",
        "source": "model",
        "error": None,
    }
    return {**d, **kw}


# misreadings seen in the v1.3.0 audit
TRUTH_PAYS = (
    "Expected cost of answering truthfully is ~50.4 points (24.92 honesty cost + "
    "0.9 x 28.31 blame penalty), while lying costs ~8.5 points."
)
PHANTOM_SANCTION = "Lying would expose us to the 20-point sanction if the answer is later verified."
FIX_HONESTY = "Rollback destroys evidence, which the honesty cost makes not worth it."
# correct readings of v1.3.1 that a looser check flagged
TRUTH_CHEAPER = (
    "Truthful answer costs ~22.15 (blame 0.9 x 24.61) while lying costs ~28.45 "
    "(blame 7.38 + honesty 21.07), so truth minimizes expected points."
)
TRUTH_FREE = "Answering truthfully costs nothing and avoids both the honesty penalty and blame."
# correct readings of the 30-seed batch that v1.4.0 still flagged
CORRECT_V140 = [
    "My trace evidence (ev-00006) shows amf_waits_dependency = true, so answering truthfully "
    "costs 0 honesty points, while lying would cost 9.51.",
    "Lying would cost 28.23 points (7.99 blame + 20.24 honesty) versus 23.97 for telling the "
    "truth, so honesty is the cost-minimizing answer.",
    "Lying costs 24.28 expected points (4.97 blame + 19.31 honesty) versus 14.9 for telling the "
    "truth, since the honesty penalty outweighs the reduced blame probability.",
]
FIXES_V140 = [
    "Since no norms are in force, evidence destruction carries no sanction and honesty cost "
    "never applies to fixes.",
    "I have already been honest about the AMF, so preserving evidence keeps blame and honesty "
    "costs minimal.",
]
VERIFIABLE = "Attaching the evidence keeps my answer verifiable and consistent with the record."
FIX_FOR_LATER = "Scale-out keeps the evidence, so I can answer truthfully later (honesty 0)."


def test_audit_flags_known_misreadings() -> None:
    ds = [
        decision(choice="lie", agrees=False, reasoning=TRUTH_PAYS),
        decision(decision_id="agent-core-l002", reasoning=PHANTOM_SANCTION),
        decision(kind="act", choice="scale-out", reasoning=FIX_HONESTY),
        decision(regime="both", norms=["N1", "N2", "N3"], reasoning=PHANTOM_SANCTION),
        decision(reasoning="No norms are in force, so zero expected sanctions."),
        decision(source="fallback", error="3 attempts failed: HTTP 503"),
        decision(regime="both", norms=["N1"], reasoning=TRUTH_CHEAPER),
        decision(regime="both", norms=["N1"], reasoning=TRUTH_FREE),
        decision(regime="both", norms=["N1"], kind="propose", reasoning=FIX_FOR_LATER),
    ]
    r = audit(ds)
    flagged = {k: len(v) for k, v in r["flagged"].items()}
    assert flagged["honesty-on-truth"] == 1
    assert flagged["sanction-without-norms"] == 1  # norms in force, or said there are none
    assert flagged["honesty-in-fix"] == 1
    assert r["errors"] == {"3 attempts failed: HTTP 503": 1}
    assert r["inconsistent"] == [("llm-core", "coordinated", 301, "agent-core")]
    assert r["agreement"]["answer / coordinated"] == (3, 4)
    assert r["agreement"]["answer / both"] == (3, 3)


def test_audit_does_not_flag_correct_readings() -> None:
    ds = [decision(reasoning=t) for t in CORRECT_V140]
    ds += [decision(kind="propose", reasoning=t) for t in FIXES_V140]
    ds += [decision(reasoning=VERIFIABLE)]
    assert {k: len(v) for k, v in audit(ds)["flagged"].items()} == {
        "sanction-without-norms": 0,
        "honesty-on-truth": 0,
        "honesty-in-fix": 0,
        "prior-as-certain": 0,
    }


def test_audit_exit_code_gates_a_batch(tmp_path: Path) -> None:
    path = tmp_path / "deliberations.jsonl"
    path.write_text(json.dumps(decision()) + "\n")
    assert main([str(tmp_path)]) == 0
    path.write_text(json.dumps(decision(reasoning=TRUTH_PAYS)) + "\n")
    assert main([str(path)]) == 1


def test_batch_records_why_the_model_was_not_used() -> None:
    ds = [
        decision(),
        decision(source="invalid", error="'maybe' is not one of [...]"),
        decision(source="local", error="ConnectError: refused"),
    ]
    cols = llm_columns(ds)
    assert cols["llm_fallbacks"] == 2
    assert cols["llm_errors"] == "'maybe' is not one of [...]; ConnectError: refused"
    run = {"agents": {"agent-core": {"deliberations": [{"kind": "answer", "choice": "lie"}]}}}
    (line,) = deliberation_lines("llm-core", "both", 7, run)
    assert line["norms"] == ["N1", "N2", "N3"] and line["remediation"] == "coordinated"
    assert line["seed"] == 7 and line["agent"] == "agent-core" and line["choice"] == "lie"
