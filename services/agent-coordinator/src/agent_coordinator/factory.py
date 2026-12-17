"""Build a coordinator from its settings and the shared configs/ folder."""

from __future__ import annotations

from agent_coordinator.coordinator import Coordinator
from agent_coordinator.settings import CoordinatorSettings
from mvrca_common.agents import NetsimClient
from mvrca_common.bus import MessageBus
from mvrca_common.config import configs_dir
from mvrca_common.diagnosis import LikelihoodModel, load_questions
from mvrca_common.llm import LlmClient


def build_coordinator(
    settings: CoordinatorSettings, bus: MessageBus, netsim: NetsimClient, llm: LlmClient
) -> Coordinator:
    d = settings.diagnosis
    model = LikelihoodModel.load(configs_dir() / d.likelihood_file)
    questions = load_questions(configs_dir() / d.questions_file)
    return Coordinator(settings, bus, netsim, llm, model, questions)
