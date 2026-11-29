"""Shared test setup."""

import pytest


@pytest.fixture(autouse=True)
def _private_shoot_store(tmp_path, monkeypatch):
    """
    Every test gets its own Full shoot store, so none can touch the real one
    in /var/lib/photorank (the app's startup sweep runs in any test that
    starts it with `with TestClient(app)`).
    """
    monkeypatch.setenv("PHOTORANK_SHOOT_STORE", str(tmp_path / "shoot-store"))
    monkeypatch.delenv("STATE_DIRECTORY", raising=False)
