import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

requires_rclone = pytest.mark.skipif(shutil.which(os.environ.get("RCLONE_PATH", "rclone")) is None,
                                     reason="rclone not installed")


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """Never touch the real user config, rclone.conf or cache."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg-cache"))
    rclone_conf = tmp_path / "rclone.conf"
    rclone_conf.write_text("")
    monkeypatch.setenv("RCLONE_CONFIG", str(rclone_conf))
    monkeypatch.delenv("RCLONE_DEBUG", raising=False)
    return tmp_path
