"""Remediation actions with side effects (plugin registry of handlers)."""

from netsim.actions.catalog import load_actions, load_probes
from netsim.actions.executor import ActionError, ActionExecutor, ActionForbiddenError
from netsim.actions.handlers import HANDLERS, handler

__all__ = [
    "HANDLERS",
    "ActionError",
    "ActionExecutor",
    "ActionForbiddenError",
    "handler",
    "load_actions",
    "load_probes",
]
