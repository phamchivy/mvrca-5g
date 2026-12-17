from agent_coordinator.settings import load

from mvrca_common.config import configs_dir
from mvrca_common.diagnosis import Belief, LikelihoodModel, load_questions


def test_settings() -> None:
    s = load({})
    assert s.diagnosis.strategy == "voi" and s.agents["core"] == "agent-core"
    s = load({"COORD_DIAGNOSIS__STRATEGY": "broadcast", "COORD_DIAGNOSIS__LAMBDA_COST": "0"})
    assert s.diagnosis.strategy == "broadcast" and s.diagnosis.lambda_cost == 0


def test_default_model_and_questions_are_consistent() -> None:
    model = LikelihoodModel.load(configs_dir() / "likelihood" / "default.json")
    questions = load_questions(configs_dir() / "diagnosis" / "questions.yaml")
    assert set(model.hypotheses) == {"F1", "F2", "F3", "F6"}
    usable = [q for q in questions.values() if q.feature in model.features]
    assert {q.domain for q in usable} == {"ran", "transport", "core", "subdata"}
    # context features (changes) are not evidence
    assert "n2_route_changed" not in model.features
    # tier-2 evidence separates the hypotheses that tier 1 confuses (F1 vs F6)
    b = Belief(model, {"F1": 0.5, "F6": 0.5})
    assert b.voi("amf_processing_slow") > 0.8
