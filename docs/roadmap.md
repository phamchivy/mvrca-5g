# Roadmap

| Version | Content |
|---|---|
| v0.1.0 | Repository skeleton, tooling, message bus and observability infrastructure |
| v0.2.0 | `mvrca_common`: schemas, bus (memory + Redis Streams), config loader, telemetry |
| v0.3.0 | `netsim` core: NFs, UE population and timers, Registration/PDU/NRF procedures, tier-1 telemetry |
| v0.4.0 | Faults F1-F3, retry/storm dynamics, scenario files, fault injection API |
| v0.5.0 | Tier-2 probes and costs, evidence lifecycle and hashes, remediation actions with side effects, F6 |
| v0.6.0 | `llm-gateway`: GLM provider, prompt templates, cache, replay |
| v0.7.0 | Cooperative domain agents, protocol P1, coordinator (Bayes, VOI, trust), calibration tool; S1-S2 end to end |
| v0.8.0 | Strategic agents, norm monitor N1-N3, protocols P2-P3; S3-S4 end to end; 2x2 batch |
| v0.9.0 | `game-master` and NiceGUI dashboard, human take-over, replay |
| v1.0.0 | Demo release: documentation, results, offline replay bundle (done 2026-12-01) |
| v1.1.0 | Explicit BDI domain agents: beliefs, goals, plan library with context conditions, intentions (done 2026-12-08) |
| v1.2.0 | Seeded variation (faults, action outcomes, probe noise, agent parameters); impact estimates learned from experience (done 2026-12-08) |
| v1.2.2 | Consequences learned per primitive, situation and institution; exploration (done 2026-12-10) |
| v1.2.3 | Bootstrap intervals, robustness over seed ranges (done 2026-12-10) |
| v1.3.0 | LLM-driven deliberation: an `llm` agent type choosing or composing plans, validated, with fallback (done 2026-12-10) |
| v1.3.1 | LLM prompt semantics (when each cost applies), memory of earlier decisions, retries, audit tool (done 2026-12-11) |
| v1.4.0 | Paper runs in one command (`make paper-runs`), Table 1 generator, LLM demo scenes, audit fix (done 2026-12-11) |
| later | F4 (certificate expiry), F5 (stale NRF profile) |
