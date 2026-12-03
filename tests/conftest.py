import pytest


@pytest.fixture(autouse=True)
def isolated_local_appdata(tmp_path, monkeypatch):
    """Exports and CLI subprocesses must never reach the user's real inbox."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local-appdata"))
