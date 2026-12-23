"""Run the real app headlessly against real rclone, inside a temporary directory."""
import asyncio
import shutil
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rclone_commander import config, main  # noqa: E402

RCLONE = shutil.which("rclone")


class Env:
    """A home directory with src/ and dst/ directories, and an app looking at them."""

    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.src = tmp_path / "src"
        self.dst = tmp_path / "dst"
        self.src.mkdir()
        self.dst.mkdir()

    def files(self, *names, where=None):
        for name in names:
            path = (where or self.src) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x")

    @asynccontextmanager
    async def app(self, **settings):
        app = main.RcloneCommander()
        app.app_config = app.app_config._replace(
            local_remote_prompted=True, extra_rclone_flags="", **settings)
        app.left_remote = app.right_remote = "local"
        async with app.run_test(size=(120, 40)) as pilot:
            left, right = app.left_panel.file_list, app.right_panel.file_list
            await settle(app, pilot)
            left.load(path=str(self.src))
            right.load(path=str(self.dst))
            await settle(app, pilot)
            yield app, pilot, left, right


async def settle(app, pilot):
    """Wait for background work and the resulting repaints."""
    await pilot.pause()
    await app.workers.wait_for_complete()
    await pilot.pause()
    await pilot.pause()


async def wait_until(condition, timeout=10):
    for _ in range(int(timeout / 0.02)):
        if condition():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("timed out")


@pytest.fixture
def env(tmp_path, monkeypatch):
    if not RCLONE:
        pytest.skip("rclone is not installed")
    home = tmp_path / "home"
    home.mkdir()
    conf = tmp_path / "rclone.conf"
    conf.write_text("[local]\ntype = local\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("RCLONE_CONFIG", str(conf))
    monkeypatch.setenv("RCLONE_PATH", RCLONE)
    monkeypatch.chdir(tmp_path)  # The app writes logs/ to the current directory
    return Env(tmp_path)


def fake_rclone(env, monkeypatch, script):
    """Replace rclone with a shell script; "$RCLONE" in it is the real one."""
    path = env.tmp / "fake-rclone"
    path.write_text(f"#!/bin/sh\nRCLONE='{RCLONE}'\n{script}\n")
    path.chmod(0o755)
    monkeypatch.setenv("RCLONE_PATH", str(path))
    return path
