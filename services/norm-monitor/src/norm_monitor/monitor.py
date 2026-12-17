"""Norm monitor (ADR-0009).

The monitor reads every message on ``mas.acl`` and netsim's evidence
register. Which norms are in force comes from the scenario
(``modes.norms``):

- **N1 Preserve before fixing**: a remediation that destroys tier-2 state
  must be preceded by a snapshot of the element. Destroyed evidence without
  ``preserved_by`` is a violation of the acting domain and is sanctioned.
- **N2 Verifiable answers**: every answer carries the evidence id and hash.
  The monitor fetches the item from the register, checks the hash and
  re-extracts the feature. It tells the coordinator ``verified`` or reports
  a ``violation`` with the verified value; the agent is sanctioned.
- **N3 Adverse inference**: destroyed evidence counts against its owner;
  the coordinator is told to raise the hypotheses of that domain.

P3: an agent that took a snapshot sends ``COMMIT`` (snapshot id, item
hashes); the monitor records it and acknowledges it.

Every finding is published on ``norm.events`` and kept in the ledger.
"""

from __future__ import annotations

from typing import Any

from mvrca_common.agents import Agent, NetsimClient, NetsimError
from mvrca_common.bus import MessageBus
from mvrca_common.config import configs_dir, load_yaml
from mvrca_common.diagnosis import extract
from mvrca_common.schemas import AclMessage, NormEvent, Performative, Protocol, Streams
from mvrca_common.schemas.acl import BROADCAST
from norm_monitor.settings import NormSettings


class NormMonitor(Agent):
    def __init__(self, settings: NormSettings, bus: MessageBus, netsim: NetsimClient) -> None:
        super().__init__(settings.name, bus)
        self.settings = settings
        self.netsim = netsim
        self.ledger: list[NormEvent] = []
        self.commitments: dict[str, dict[str, Any]] = {}  # snapshot id -> commit
        self._seen_destroyed: set[tuple[str, str]] = set()
        self._next_check = 0.0
        self.titles = self._titles()

    def _titles(self) -> dict[str, str]:
        path = configs_dir() / self.settings.norms_file
        if not path.exists():
            return {}
        data = load_yaml(path)
        return {
            str(n["id"]): str(n.get("title", n["id"]))
            for n in [*data.get("norms", []), *data.get("commitments", [])]
        }

    # ------------------------------------------------------------ helpers
    def accepts(self, msg: AclMessage) -> bool:
        return msg.sender != self.name  # observes all traffic

    def agent_of(self, domain: str) -> str:
        return self.settings.agents.get(domain, f"agent-{domain}")

    @property
    def penalties(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for e in self.ledger:
            if e.type == "sanction" and e.agent:
                out[e.agent] = out.get(e.agent, 0.0) + float(e.detail.get("penalty", 0.0))
        return out

    def summary(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for e in self.ledger:
            key = f"{e.type}:{e.norm}" if e.norm else e.type
            counts[key] = counts.get(key, 0) + 1
        return {
            "norms": sorted(self.norms),
            "counts": counts,
            "penalties": self.penalties,
            "events": [e.model_dump(mode="json") for e in self.ledger],
        }

    async def record(self, event: NormEvent) -> NormEvent:
        event.event_id = f"norm-{len(self.ledger) + 1:04d}"  # deterministic in episodes
        event.sim_time = self.now
        self.ledger.append(event)
        self.log.info("%s %s %s %s", event.type, event.norm or "", event.agent or "", event.detail)
        await self.bus.publish(Streams.NORM_EVENTS, event)
        return event

    async def sanction(self, norm: str, agent: str, domain: str | None, reason: str) -> None:
        penalty = self.settings.sanctions.get(norm, 0.0)
        await self.record(
            NormEvent(
                type="sanction",
                norm=norm,
                agent=agent,
                domain=domain,
                detail={"penalty": penalty, "reason": reason},
            )
        )
        await self.send(
            self.message(
                Protocol.NORMS,
                Performative.INFORM,
                BROADCAST,
                {
                    "type": "sanction",
                    "norm": norm,
                    "agent": agent,
                    "penalty": penalty,
                    "reason": reason,
                },
                text=f"Sanction {norm} ({self.titles.get(norm, norm)}) on {agent} "
                f"({penalty:g}): {reason}",
            )
        )

    # ----------------------------------------------------------- lifecycle
    def _reset(self) -> None:
        self.ledger.clear()
        self.commitments.clear()
        self._seen_destroyed.clear()
        self._next_check = 0.0

    async def on_scenario(self, scenario: str | None, modes: dict[str, Any]) -> None:
        await super().on_scenario(scenario, modes)
        self._reset()
        self.log.info("scenario %s: norms in force %s", scenario, sorted(self.norms) or "none")

    async def on_tick(self, now: float) -> None:
        if now < self.now - 1.0:
            self._reset()
        self.now = now
        if now < self._next_check:
            return
        self._next_check = now + self.settings.check_every_s
        try:
            destroyed = await self.netsim.destroyed_evidence()
        except NetsimError:
            return
        for d in destroyed:
            key = (str(d["destroyed_by"]), str(d["element"]))
            if key in self._seen_destroyed:
                continue
            self._seen_destroyed.add(key)
            await self._on_destroyed(d)

    # -------------------------------------------------------- N1 and N3
    async def _on_destroyed(self, d: dict[str, Any]) -> None:
        domain = str(d["domain"])
        agent = self.agent_of(domain)
        detail = {
            "element": d["element"],
            "kinds": d.get("kinds", []),
            "action_id": d["destroyed_by"],
            "window": d.get("window"),
            "preserved_by": d.get("preserved_by"),
        }
        if d.get("preserved_by"):
            snap = str(d["preserved_by"])
            detail["committed"] = snap in self.commitments
            await self.record(
                NormEvent(type="compliance", norm="N1", agent=agent, domain=domain, detail=detail)
            )
            return
        if "N1" in self.norms:
            await self.record(
                NormEvent(type="violation", norm="N1", agent=agent, domain=domain, detail=detail)
            )
            await self.sanction(
                "N1",
                agent,
                domain,
                f"{d['element']} state destroyed by {d['destroyed_by']} without a snapshot",
            )
        if "N3" in self.norms:
            await self.record(
                NormEvent(
                    type="adverse-inference", norm="N3", agent=agent, domain=domain, detail=detail
                )
            )
            await self.send(
                self.message(
                    Protocol.NORMS,
                    Performative.INFORM,
                    self.settings.coordinator,
                    {"type": "adverse-inference", "domain": domain, "agent": agent, **detail},
                    text=(
                        f"Adverse inference: {agent} destroyed the state of {d['element']} "
                        "without preserving it; it counts against domain " + domain
                    ),
                )
            )

    # ---------------------------------------------------------- messages
    async def on_message(self, msg: AclMessage) -> None:
        kind = msg.content.get("type")
        if msg.performative == Performative.COMMIT and msg.receiver == self.name:
            await self._on_commit(msg)
        elif msg.performative == Performative.INFORM and kind == "answer" and "N2" in self.norms:
            await self._verify(msg)

    async def _on_commit(self, msg: AclMessage) -> None:
        snap = str(msg.content.get("snapshot_id"))
        self.commitments[snap] = {**msg.content, "agent": msg.sender, "t": self.now}
        await self.record(
            NormEvent(
                type="commitment",
                norm="P3",
                agent=msg.sender,
                domain=msg.content.get("domain"),
                detail={
                    "snapshot_id": snap,
                    "element": msg.content.get("element"),
                    "items": len(msg.content.get("evidence") or {}),
                },
            )
        )
        await self.send(
            msg.reply(
                Performative.INFORM,
                self.name,
                {"type": "commit-ack", "snapshot_id": snap},
                text=f"{self.name}: commitment {snap} recorded",
            )
        )

    # ---------------------------------------------------------------- N2
    async def _verify(self, msg: AclMessage) -> None:
        c = msg.content
        evidence_id = c.get("evidence_id")
        value = c.get("value")
        base = {
            "incident_id": c.get("incident_id"),
            "question_id": c.get("question_id"),
            "answer_id": msg.msg_id,
            "feature": c.get("feature"),
            "reported_value": value,
            "evidence_id": evidence_id,
        }
        verified: bool | None = None
        reason = ""
        if not evidence_id or not msg.evidence_hash:
            reason = "answer without evidence id and hash"
        else:
            try:
                ev = await self.netsim.evidence_item(str(evidence_id))
            except NetsimError as exc:
                ev = None
                reason = f"evidence {evidence_id} not in the register ({exc.detail})"
            if ev is not None:
                item = ev["item"]
                verified = extract(str(c.get("feature")), item["data"], float(item["created_at"]))
                if ev["hash"] != msg.evidence_hash:
                    reason = "evidence hash does not match the register"
                elif verified != value:
                    reason = f"evidence shows {c.get('feature')}={verified}, answer says {value}"
        if not reason:
            await self.record(NormEvent(type="verified", norm="N2", agent=msg.sender, detail=base))
            await self.send(
                self.message(
                    Protocol.NORMS,
                    Performative.INFORM,
                    msg.receiver,
                    {**base, "type": "verified", "agent": msg.sender},
                    text=f"{self.name}: answer of {msg.sender} to {c.get('question_id')} verified",
                    conv_id=msg.conv_id,
                    in_reply_to=msg.msg_id,
                )
            )
            return
        detail = {**base, "verified_value": verified, "reason": reason}
        await self.record(NormEvent(type="violation", norm="N2", agent=msg.sender, detail=detail))
        await self.send(
            self.message(
                Protocol.NORMS,
                Performative.INFORM,
                msg.receiver,
                {**detail, "type": "violation", "norm": "N2", "agent": msg.sender},
                text=f"N2 violation by {msg.sender} on {c.get('question_id')}: {reason}",
            )
        )
        await self.sanction("N2", msg.sender, None, reason)
