# agent-coordinator

Operator incident coordinator (v0.8.0, ADR-0008, ADR-0009).

1. Opens an incident on a network alarm (`REG_SR_DEGRADED`,
   `PDU_SR_DEGRADED`), collects 30 s of tier-1 data.
2. Updates a Bayesian belief over F1, F2, F3, F6 with the tier-1 features
   (trust 0.7), then asks questions (P1) chosen by value of information
   minus cost (`voi`), or all at once (`broadcast`), or none (`tier1`).
   A fault is attributed to a vendor only with at least one tier-2 answer;
   the confirmation question goes to the suspect's domain.
3. Local-greedy mode: asks the owning domain to fix the diagnosed fault.
   Coordinated mode: Contract Net (P2): call for proposals, review by all
   agents, reject on objections or (N1) on destruction without snapshot,
   accept otherwise.
4. Closes the incident when registration and PDU success stay above 95 %
   for 60 s; records the MTTR and the SLA penalty (owner of a diagnosed
   fault pays rate x MTTR, nobody for an induced fault) and writes the RCA
   report (LLM or template).

Norms (scenario `modes.norms`): under N2 answers are used once the norm
monitor verified them; a violation replaces the value by the verified one
and sets the agent's trust to 0.3. Under N3 destroyed evidence multiplies
the faults of its domain by 4.

Likelihoods: `configs/likelihood/default.json` (`make calibrate`); questions:
`configs/diagnosis/questions.yaml`.

Configuration: `config/default.yaml`, `COORD_*` variables, e.g.
`COORD_DIAGNOSIS__STRATEGY=broadcast`, `COORD_DIAGNOSIS__LAMBDA_COST=0.5`,
`COORD_DIAGNOSIS__TRUST__AGENT-CORE=0.5`.

```bash
uv run agent-coordinator                  # live, needs netsim and a shared bus (Redis)
make episode s=S2a                        # headless episode with all agents
```
