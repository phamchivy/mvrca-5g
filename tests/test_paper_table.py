"""Table 1 from the paper batches (tools/paper_table.py, v1.4.0)."""

import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from paper_table import main

FIELDS = ["agents", "regime", "seed", "incident", "wrong", "diagnosis", "fix",
          "evidence_unpreserved", "induced_faults", "failed_registrations"]  # fmt: skip


def write(batch: Path, rows: list[list[object]]) -> None:
    batch.mkdir(parents=True)
    with (batch / "runs.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(FIELDS)
        w.writerows(rows)


def test_table_compares_utility_and_llm_on_common_seeds(tmp_path: Path) -> None:
    main_rows: list[list[object]] = []
    for seed in (1, 2, 3):
        for regime in ("none", "norms", "coordinated", "both"):
            main_rows.append(["strategic-core", regime, seed, 1, 0, "F1", "-", 0, 0, 2000])
            main_rows.append(["cooperative", regime, seed, 1, 0, "F1", "-", 0, 0, 1000])
    # seed 3 is a utility run with a wrong diagnosis: not in the LLM batch
    main_rows[-4] = ["strategic-core", "both", 3, 1, 1, "F6", "-", 1, 1, 90000]
    write(tmp_path / "main", main_rows)
    write(
        tmp_path / "llm",
        [["llm-core", r, s, 1, 0, "F1", "-", 0, 0, 4000] for s in (1, 2) for r in ("none", "both")],
    )
    assert main([str(tmp_path)]) == 0
    tex = (tmp_path / "tab-results.tex").read_text()
    assert "2 seeded" in tex  # the common seeds only
    assert "Norms and negotiation & U & 100 & 0 & 0.00 & 0.00 & 2.0 \\\\" in tex
    assert " & L & 100 & 0 & 0.00 & 0.00 & 4.0 \\\\" in tex
    assert "Norms N1--N3 only & U" in tex and " & L & -- & --" in tex  # no LLM run
    assert "All agents cooperative & & 100 & 0 & 0.00 & 0.00 & 1.0" in tex
    md = (tmp_path / "paper-results.md").read_text()
    assert "seeds 1..2 (2)" in md and "| both | llm-core |" in md
