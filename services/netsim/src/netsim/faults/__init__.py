"""Fault injection: catalogue, injectors (plugin registry), manager, scenarios."""

from netsim.faults.catalog import load_catalog, load_scenarios
from netsim.faults.injectors import INJECTORS, Injector, register
from netsim.faults.manager import FaultError, FaultManager
from netsim.faults.scenario import ScenarioRun

__all__ = [
    "INJECTORS",
    "FaultError",
    "FaultManager",
    "Injector",
    "ScenarioRun",
    "load_catalog",
    "load_scenarios",
    "register",
]
