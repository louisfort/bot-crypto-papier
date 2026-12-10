import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cryptobot.config import load_config  # noqa: E402


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for var in ("CRYPTOBOT_NTFY_URL", "CRYPTOBOT_TELEGRAM_TOKEN", "CRYPTOBOT_TELEGRAM_CHAT_ID",
                "CRYPTOBOT_LIVE_CONFIRM"):
        monkeypatch.delenv(var, raising=False)
    return load_config(None, {"alerts": {"console": False, "file": str(tmp_path / "alerts.log")}})
