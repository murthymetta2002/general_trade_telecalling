"""Full scenario suite against the real LLM (#31). Runs only with a key:  pytest -m live"""
import pytest

from gtt import config
from gtt.eval.run import run_scenario
from gtt.eval.scenarios import SCENARIOS

pytestmark = [pytest.mark.live, pytest.mark.scenarios,
              pytest.mark.skipif(not config.GEMINI_API_KEY, reason="GEMINI_API_KEY not set")]


@pytest.fixture(scope="module")
def provider():
    from gtt.agent.llm import get_provider
    return get_provider()


@pytest.mark.parametrize("sid", list(SCENARIOS))
def test_scenario(sid, provider, db_path):
    fs = run_scenario(SCENARIOS[sid], provider, db_path)
    transcript = "\n".join(f"{r}: {t}" for r, t in fs.turns)
    assert fs.passed, f"{sid} failed: {fs.failures}\n{transcript}"
