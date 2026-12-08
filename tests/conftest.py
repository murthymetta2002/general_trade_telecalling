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
