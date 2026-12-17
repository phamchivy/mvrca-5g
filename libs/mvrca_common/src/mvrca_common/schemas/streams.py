"""Names of the bus streams (see docs/architecture.md)."""

from enum import StrEnum


class Streams(StrEnum):
    MAS_ACL = "mas.acl"
    SIM_EVENTS = "sim.events"  # tier-1 observable events (KPIs, alarms, actions)
    SIM_TRUTH = "sim.truth"  # ground truth (faults); game master and recorder only
    NORM_EVENTS = "norm.events"
    GAME_CONTROL = "game.control"
