import pytest
from netsim.settings import NetsimSettings, load


@pytest.fixture
def settings() -> NetsimSettings:
    """Default settings with telemetry and bus off, smaller population for speed."""
    s = load({})
    s.telemetry.enabled = False
    s.sim.autostart = False
    s.ue.population = 30_000
    return s
