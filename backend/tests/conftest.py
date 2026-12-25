import getpass
import os
import re
from pathlib import Path

import pytest
from tests.auth_client import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services.task_store import InMemoryTaskStore


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    # On Windows, an agent and a normal terminal may inherit the same USERNAME
    # while running as different OS users. Python 3.13 makes pytest's mode-0700
    # directories private, so using getpass alone can cause access-denied errors.
    try:
        login = os.getlogin()
    except OSError:
        login = getpass.getuser()
    safe_login = re.sub(r"[^\w.-]", "_", login)
    # pytest expands environment variables in cache_dir after this early hook.
    os.environ["NEWSROOM_PYTEST_USER"] = safe_login
    runtime = Path(__file__).resolve().parents[1] / ".pytest_runtime"
    user_runtime = runtime / f"user-{safe_login}"
    # The shared parent inherits workspace permissions; only the per-user leaf
    # is private. No global TEMP permissions need to change.
    runtime.mkdir(exist_ok=True)
    user_runtime.mkdir(mode=0o700, exist_ok=True)
    if config.option.basetemp is None:
        config.option.basetemp = str(user_runtime / "tmp")


@pytest.fixture()
def app():
    return create_app(task_store=InMemoryTaskStore())


@pytest.fixture()
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def db_settings(tmp_path):
    return Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'newsroom-test.db'}",
        database_echo=False,
    )


@pytest.fixture()
def db_client(db_settings, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # Keep knowledge uploads out of the development data folder.
    with TestClient(create_app(settings=db_settings)) as test_client:
        yield test_client
