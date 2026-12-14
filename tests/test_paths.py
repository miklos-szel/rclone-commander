import asyncio
import sys

import pytest

from rclone_commander.rclone_wrapper import Rclone, RcloneError, Transfer, format_size, is_root, join_path, parent_path


def test_parent_path():
    assert parent_path("/Users/me") == "/Users"
    assert parent_path("/Users") == "/"
    assert parent_path("/") == "/"
    assert parent_path("a/b/c") == "a/b"
    assert parent_path("a") == ""
    assert parent_path("") == ""
    assert parent_path("/Users/me/") == "/Users"


def test_join_and_root():
    assert join_path("", "x") == "x"
    assert join_path("/", "x") == "/x"
    assert join_path("a/b", "c") == "a/b/c"
    assert join_path("a", "") == "a"
    assert is_root("") and is_root("/") and not is_root("/x")


def test_format_size():
    assert format_size(0) == "0 B"
    assert format_size(512) == "512 B"
    assert format_size(1536) == "1.5 KB"
    assert format_size(5 * 1024 ** 3) == "5.0 GB"
    assert format_size(3 * 1024 ** 5) == "3.0 PB"
    assert format_size(10, is_dir=True) == "<DIR>"


def test_spec_local_fallback():
    r = Rclone(local_configured=False)
    assert r.spec("local", "/tmp/x") == "/tmp/x"
    assert r.spec("local", "") == "/"
    assert r.spec("gdrive", "a") == "gdrive:a"
    r.local_configured = True
    assert r.spec("local", "/tmp") == "local:/tmp"


def test_extra_flags_quoting():
    r = Rclone(extra_flags='--transfers 6 --exclude "my dir/**"')
    assert r.extra_flags == ["--transfers", "6", "--exclude", "my dir/**"]


def test_extra_flags_invalid_quoting():
    r = Rclone(extra_flags='--exclude "unclosed')
    assert r.extra_flags == []


@pytest.mark.asyncio
async def test_size_invalid_json(monkeypatch):
    r = Rclone()

    async def fake_run(*args, **kwargs):
        return "not json"

    monkeypatch.setattr(r, "run", fake_run)
    with pytest.raises(RcloneError):
        await r.size("local", "/tmp")


@pytest.mark.asyncio
async def test_transfer_cancelled_error_kills_process(tmp_path):
    marker = tmp_path / "cleanup.txt"
    marker.write_text("x")
    t = Transfer([sys.executable, "-c", "import time; time.sleep(30)"], cleanup=[str(marker)])
    task = asyncio.create_task(t.run())
    for _ in range(50):
        if t.process is not None:
            break
        await asyncio.sleep(0.01)
    assert t.process is not None
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not marker.exists()
    await asyncio.wait_for(t.process.wait(), timeout=2.0)
    assert t.process.returncode is not None


@pytest.mark.asyncio
async def test_transfer_cancel_before_run_skips_spawn_and_cleans_up(tmp_path):
    marker = tmp_path / "files.txt"
    marker.write_text("a.txt\n")
    t = Transfer([sys.executable, "-c", "raise SystemExit(1)"], cleanup=[str(marker)])
    t.cancel()
    result = await t.run()
    assert result.cancelled is True
    assert t.process is None
    assert not marker.exists()


def test_is_available_requires_executable(tmp_path):
    non_exec = tmp_path / "fake-rclone"
    non_exec.write_text("#!/bin/sh\n")
    non_exec.chmod(0o644)
    assert not Rclone(str(non_exec)).is_available()
    non_exec.chmod(0o755)
    assert Rclone(str(non_exec)).is_available()
