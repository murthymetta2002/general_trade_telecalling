import pytest

from gtt.data import load as loader


@pytest.fixture(scope="session")
def db_path(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "test.db"
    loader.load(db_path=path)
    return path


@pytest.fixture()
def conn(db_path):
    c = loader.connect(db_path)
    yield c
    c.close()


@pytest.fixture(autouse=True)
def _no_real_llm_keys(request, monkeypatch):
    """Offline tests never see a developer's real keys from .env: "no key" behaviour is tested the same on every
    machine, and no test can spend real quota by accident. Tests marked `live` keep the real keys."""
    if request.node.get_closest_marker("live"):
        return
    from gtt import config
    monkeypatch.setattr(config, "OPENCODE_API_KEY", None)
    monkeypatch.setattr(config, "GEMINI_API_KEY", None)
    monkeypatch.setattr(config, "SARVAM_API_KEY", None)   # voice tests use a mocked Sarvam, never the real one
    for var in ("OPENCODE_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "SARVAM_API_KEY"):
        monkeypatch.setenv(var, "")   # also for subprocesses (python-dotenv won't override a set variable)


@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Record each phase's report on the test item, so fixtures can see whether the test failed (the browser tests
    save a screenshot then). Hooks only load from conftest.py or plugins, not from test modules."""
    outcome = yield
    rep = outcome.get_result()
    setattr(item, f"rep_{rep.when}", rep)
