import json
import logging

import pytest

from mvrca_common.telemetry import JsonFormatter, OtelSettings, setup_telemetry


def test_json_formatter_includes_extra_fields() -> None:
    record = logging.LogRecord("netsim.amf", logging.ERROR, "", 0, "boom %s", ("x",), None)
    record.nf = "amf"
    out = json.loads(JsonFormatter("netsim").format(record))
    assert out["msg"] == "boom x"
    assert out["nf"] == "amf"
    assert out["service"] == "netsim"


def test_disabled_telemetry_is_noop() -> None:
    tel = setup_telemetry(OtelSettings(enabled=False))
    assert tel.tracer("amf") is None
    assert tel.log_handler("amf") is None


def test_enabled_telemetry_creates_per_service_providers(monkeypatch: pytest.MonkeyPatch) -> None:
    tel = setup_telemetry(OtelSettings(enabled=True, endpoint="http://127.0.0.1:9"))
    assert tel.tracer("amf") is not None
    assert tel.tracer("smf") is not None
    assert tel.log_handler("amf") is not None
    assert set(tel._tracers) == {"amf", "smf"}
    tel.shutdown()
