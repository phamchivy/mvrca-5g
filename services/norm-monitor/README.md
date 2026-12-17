# norm-monitor

Norm monitor (v0.8.0, ADR-0009). Observes every message on `mas.acl` and
netsim's evidence register; the norms in force come from the scenario
(`modes.norms`, definitions in `configs/norms/default.yaml`).

- **N1 Preserve before fixing:** evidence destroyed by a rollback/restart
  without a snapshot is a violation of the acting domain, sanctioned (20).
- **N2 Verifiable answers:** each answer's evidence id and hash are checked
  against the register and the feature is re-extracted; the coordinator gets
  `verified` or a `violation` with the verified value; sanction (20).
- **N3 Adverse inference:** destroyed, unpreserved evidence is reported to
  the coordinator, which raises the hypotheses of that domain.
- **P3 commitments:** `COMMIT` after a snapshot is recorded and acknowledged.

Findings are published as `NormEvent`s on `norm.events` and kept in a
ledger (`summary()`: counts, penalties per agent).

Configuration: `config/default.yaml`, `NORMS_*` variables, e.g.
`NORMS_SANCTIONS__N1=50`, `NORMS_CHECK_EVERY_S=5`.

```bash
uv run norm-monitor          # live, needs netsim and a shared bus (Redis)
make episode s=S4            # headless episode with all agents and the monitor
```
