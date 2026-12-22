"""Shared pytest fixtures. Fixtures live here instead of being imported between test modules."""
import pytest
from fastapi.testclient import TestClient
from vacuum.app import create_app
from vacuum.providers import Simulator


@pytest.fixture
def c(tmp_path):
    """Simulator app without background tasks and without a login token."""
    with TestClient(create_app(Simulator(), str(tmp_path/"maps.db"), token="", background=False)) as client:
        yield client


@pytest.fixture(autouse=True)
def isolated_environment():
    """The app writes settings into os.environ (ha_local.save, setup apply). Without this, one
    test's VACUUM_HA_MANAGED=1 made a later app start the built-in Home Assistant in the
    background, which then wrote VACUUM_HA_ENGINE into another test's .env (an order-dependent
    failure of test_demo_and_the_open_api_key_are_gone)."""
    import os
    saved = dict(os.environ)
    for key in ("VACUUM_MQTT", "VACUUM_TELEGRAM", "VACUUM_WEBHOOK_URL"):
        os.environ.pop(key, None)
    os.environ["VACUUM_OPEN_FILES"]="0"  # do not open test reset codes on the desktop
    yield
    os.environ.clear()
    os.environ.update(saved)
