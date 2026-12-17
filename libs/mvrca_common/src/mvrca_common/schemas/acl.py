"""Agent communication messages (FIPA-ACL style, carried over an A2A-like bus)."""

from __future__ import annotations

import time
import uuid
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

ACL_SCHEMA_VERSION: Literal["1.0"] = "1.0"
BROADCAST = "*"


class Performative(StrEnum):
    QUERY_REF = "query-ref"  # ask for an observation
    REQUEST = "request"  # ask for an action (e.g. a tier-2 probe)
    INFORM = "inform"  # answer with content, confidence and evidence hash
    REFUSE = "refuse"
    FAILURE = "failure"
    PROPOSE = "propose"  # propose a remediation action
    OBJECT = "object"  # object to a proposal, with predicted impact
    ACCEPT_PROPOSAL = "accept-proposal"
    REJECT_PROPOSAL = "reject-proposal"
    COMMIT = "commit"  # commit to preserve evidence before acting


class Protocol(StrEnum):
    P1_DIAGNOSIS = "p1-diagnosis"
    P2_REMEDIATION = "p2-remediation"
    P3_COMMITMENT = "p3-commitment"
    NORMS = "norms"  # violations, sanctions, adverse inferences (norm monitor)
    GAME = "game"  # decisions of a human player (game master), ADR-0010


def _new_id() -> str:
    return uuid.uuid4().hex


class AclMessage(BaseModel):
    """One message between agents. ``content`` is protocol-specific."""

    schema_version: Literal["1.0"] = ACL_SCHEMA_VERSION
    msg_id: str = Field(default_factory=_new_id)
    conv_id: str = Field(default_factory=_new_id)
    in_reply_to: str | None = None
    protocol: Protocol
    performative: Performative
    sender: str
    receiver: str = BROADCAST
    sim_time: float = 0.0
    wall_time: float = Field(default_factory=time.time)
    content: dict[str, Any] = Field(default_factory=dict)
    confidence: float | None = None
    evidence_hash: str | None = None
    text: str | None = None  # natural-language rendering for the dashboard

    @field_validator("confidence")
    @classmethod
    def _check_confidence(cls, v: float | None) -> float | None:
        if v is not None and not 0.0 <= v <= 1.0:
            raise ValueError("confidence must be in [0, 1]")
        return v

    def reply(
        self,
        performative: Performative,
        sender: str,
        content: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> AclMessage:
        """Build a reply in the same conversation, addressed to the original sender."""
        return AclMessage(
            conv_id=self.conv_id,
            in_reply_to=self.msg_id,
            protocol=self.protocol,
            performative=performative,
            sender=sender,
            receiver=self.sender,
            content=content or {},
            **kwargs,
        )
