from pathlib import Path

from pydantic import BaseModel

from mvrca_common.config import configs_dir, deep_merge, env_overrides, load_settings


class Inner(BaseModel):
    tick_s: float = 1.0
    seed: int = 0


class Settings(BaseModel):
    name: str = "x"
    sim: Inner = Inner()


def test_deep_merge() -> None:
    assert deep_merge({"a": {"b": 1, "c": 2}}, {"a": {"c": 3}}) == {"a": {"b": 1, "c": 3}}


def test_env_overrides_parse_nested_and_types() -> None:
    env = {"NETSIM_SIM__TICK_S": "0.5", "NETSIM_NAME": "n", "OTHER_X": "1"}
    assert env_overrides("NETSIM", env) == {"sim": {"tick_s": 0.5}, "name": "n"}


def test_layering(tmp_path: Path) -> None:
    (tmp_path / "default.yaml").write_text("name: base\nsim:\n  tick_s: 1.0\n  seed: 1\n")
    (tmp_path / "demo.yaml").write_text("sim:\n  seed: 7\n")
    env = {"MVRCA_ENV": "demo", "SVC_SIM__TICK_S": "2"}
    s = load_settings(Settings, tmp_path, "SVC", env)
    assert s.name == "base"
    assert s.sim.seed == 7
    assert s.sim.tick_s == 2.0


def test_configs_dir_finds_repository_folder() -> None:
    assert (configs_dir() / "README.md").exists()
