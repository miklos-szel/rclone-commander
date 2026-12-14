"""Wrapper for rclone commands.

Copyright (C) 2025 Miklos Mukka Szel <contact@miklos-szel.com>

This program is free software: you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation, either version 3 of the License, or
(at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU General Public License for more details.

You should have received a copy of the GNU General Public License
along with this program.  If not, see <https://www.gnu.org/licenses/>.
"""
import asyncio
import json
import logging
import os
import posixpath
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
from dataclasses import dataclass
from typing import Callable, List, NamedTuple, Optional, Sequence, Tuple

from . import progress_parser

logger = logging.getLogger(__name__)

# rclone prints "2026/01/02 03:04:05 ERROR : msg" on stderr when not using JSON logs.
_LOG_PREFIX = re.compile(r"^\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2} (?:[A-Z]+\s*:\s*)?")
# Stats lines can be long when many files are in flight.
_STREAM_LIMIT = 4 * 1024 * 1024


def cache_dir() -> str:
    """Directory for logs and temporary files (never the user's working directory)."""
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    path = os.path.join(base, "rclone-commander")
    os.makedirs(path, exist_ok=True)
    return path


class RcloneError(Exception):
    """An rclone command failed. ``str(err)`` is the most useful error line."""

    def __init__(self, message: str, returncode: int = 1, stderr: str = ""):
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


class FileEntry(NamedTuple):
    """A file or directory in a listing."""
    name: str
    size: int
    is_dir: bool


# ---------------------------------------------------------------------------
# Path helpers (rclone paths always use "/")
# ---------------------------------------------------------------------------

def is_root(path: str) -> bool:
    """True for the top of a remote ("") or of the local filesystem ("/")."""
    return path in ("", "/")


def join_path(base: str, name: str) -> str:
    if not name:
        return base
    if not base:
        return name
    return posixpath.join(base, name)


def parent_path(path: str) -> str:
    """Path one level up. Absolute paths stop at "/", relative ones at ""."""
    if is_root(path):
        return path
    stripped = path.rstrip("/")
    parent = posixpath.dirname(stripped)
    if stripped.startswith("/"):
        return parent or "/"
    return parent


def format_size(size: int, is_dir: bool = False) -> str:
    """Human-readable size: ``512 B``, ``1.5 KB`` ... ``2.0 PB``."""
    if is_dir:
        return "<DIR>"
    if size < 0:
        return "?"
    if size < 1024:
        return f"{size} B"
    value = float(size)
    for unit in ("KB", "MB", "GB", "TB"):
        value /= 1024.0
        if value < 1024.0:
            return f"{value:.1f} {unit}"
    return f"{value / 1024.0:.1f} PB"


def format_speed(bytes_per_sec: float) -> str:
    return f"{format_size(int(bytes_per_sec))}/s"


def _error_from_stderr(stderr: str, fallback: str) -> str:
    """Pick the most informative line from rclone's stderr."""
    lines = [ln.strip() for ln in stderr.splitlines() if ln.strip()]
    best = ""
    for line in lines:
        parsed = progress_parser.parse_log_line(line)
        if parsed is not None:
            if parsed.level in ("error", "critical") or (parsed.level == "notice" and "Failed" in parsed.msg):
                best = parsed.msg
            continue
        if "ERROR" in line or "Failed" in line or "CRITICAL" in line:
            best = _LOG_PREFIX.sub("", line)
    if not best and lines:
        best = _LOG_PREFIX.sub("", lines[-1])
    return best or fallback


# ---------------------------------------------------------------------------
# Transfers
# ---------------------------------------------------------------------------

@dataclass
class TransferResult:
    returncode: int
    cancelled: bool
    error: str = ""
    stats: Optional[progress_parser.ProgressData] = None

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.cancelled


class Transfer:
    """A running ``rclone copy``/``move`` that reports JSON stats as it goes."""

    def __init__(self, cmd: List[str], cleanup: Sequence[str] = ()):
        self.cmd = cmd
        self._cleanup = list(cleanup)
        self.process: Optional[asyncio.subprocess.Process] = None
        self.cancelled = False

    def cleanup(self) -> None:
        """Remove any temporary files associated with this transfer."""
        while self._cleanup:
            path = self._cleanup.pop()
            try:
                os.remove(path)
            except OSError:
                pass

    async def run(self, on_progress: Optional[Callable[[progress_parser.ProgressData], None]] = None) -> TransferResult:
        logger.debug("transfer: %s", shlex.join(self.cmd))
        last_stats: Optional[progress_parser.ProgressData] = None
        last_error = ""
        tail: List[str] = []
        try:
            if self.cancelled:
                return TransferResult(0, True)
            self.process = await asyncio.create_subprocess_exec(
                *self.cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                limit=_STREAM_LIMIT,
                start_new_session=True,  # Ctrl+C in the TUI must not reach rclone directly
            )
            if self.cancelled:
                self.cancel()
            assert self.process.stderr is not None
            while True:
                try:
                    raw = await self.process.stderr.readline()
                except ValueError:
                    # Single stderr line exceeded _STREAM_LIMIT; skip oversized chunk.
                    logger.warning("Skipping oversized stderr line from rclone transfer")
                    continue
                if not raw:
                    break
                line = raw.decode(errors="replace")
                parsed = progress_parser.parse_log_line(line)
                if parsed is None:
                    if line.strip():
                        tail = (tail + [line.strip()])[-20:]
                    continue
                if parsed.stats is not None:
                    last_stats = parsed.stats
                    if on_progress:
                        on_progress(parsed.stats)
                elif parsed.level in ("error", "critical"):
                    last_error = parsed.msg
            returncode = await self.process.wait()
        except FileNotFoundError:
            return TransferResult(127, False, f"rclone not found: {self.cmd[0]}")
        except asyncio.CancelledError:
            if self.process is not None and self.process.returncode is None:
                try:
                    self.process.kill()
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(self.process.wait(), timeout=1.0)
                except (asyncio.TimeoutError, OSError):
                    pass
            raise
        finally:
            self.cleanup()

        error = ""
        if returncode != 0 and not self.cancelled:
            error = last_error or _error_from_stderr("\n".join(tail), f"rclone exited with code {returncode}")
        logger.debug("transfer finished rc=%s cancelled=%s error=%s", returncode, self.cancelled, error)
        return TransferResult(returncode, self.cancelled, error, last_stats)

    def cancel(self) -> None:
        """Ask rclone to stop (SIGINT lets it clean up), then force-kill after 3 s."""
        self.cancelled = True
        proc = self.process
        if proc is None or proc.returncode is not None:
            return
        try:
            proc.send_signal(signal.SIGINT)
        except ProcessLookupError:
            return

        def _force_kill() -> None:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass

        try:
            asyncio.get_running_loop().call_later(3.0, _force_kill)
        except RuntimeError:
            _force_kill()


# ---------------------------------------------------------------------------
# rclone command runner
# ---------------------------------------------------------------------------

class Rclone:
    """Runs rclone with the configured binary, config file and extra flags."""

    def __init__(self, rclone_path: str = "rclone", config_path: Optional[str] = None,
                 extra_flags: str = "", local_configured: bool = True):
        self.rclone_path = rclone_path
        self.config_path = config_path
        try:
            self.extra_flags = shlex.split(extra_flags) if extra_flags else []
        except ValueError as exc:
            logger.warning("Ignoring invalid extra_rclone_flags %r: %s", extra_flags, exc)
            self.extra_flags = []
        # When rclone.conf has no [local] remote we pass plain paths, which rclone
        # treats as the local filesystem anyway.
        self.local_configured = local_configured

    # -- helpers ------------------------------------------------------------
    def is_available(self) -> bool:
        return (shutil.which(self.rclone_path) is not None
                or (os.path.isfile(self.rclone_path) and os.access(self.rclone_path, os.X_OK)))

    def spec(self, remote: str, path: str = "") -> str:
        """The rclone argument for ``path`` on ``remote``."""
        if remote == "local" and not self.local_configured:
            return path or "/"
        return f"{remote}:{path}"

    def _base(self, extra: bool = True) -> List[str]:
        cmd = [self.rclone_path]
        if self.config_path:
            cmd += ["--config", self.config_path]
        if extra:
            cmd += self.extra_flags
        return cmd

    async def run(self, args: Sequence[str], extra: bool = True) -> str:
        """Run rclone and return stdout, raising RcloneError on failure."""
        cmd = self._base(extra) + list(args)
        logger.debug("rclone: %s", shlex.join(cmd))
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except FileNotFoundError:
            raise RcloneError(f"rclone not found: {self.rclone_path}", 127)
        try:
            stdout, stderr = await proc.communicate()
        except asyncio.CancelledError:
            # e.g. the user navigated elsewhere while a slow listing was running
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(proc.wait(), timeout=1.0)
                except (asyncio.TimeoutError, OSError):
                    pass
            raise
        err_text = stderr.decode(errors="replace")
        if proc.returncode != 0:
            message = _error_from_stderr(err_text, f"rclone {args[0]} failed")
            logger.debug("rclone failed rc=%s: %s", proc.returncode, message)
            raise RcloneError(message, proc.returncode or 1, err_text)
        return stdout.decode(errors="replace")

    def run_sync(self, args: Sequence[str], extra: bool = False,
                 timeout: Optional[float] = 15.0) -> subprocess.CompletedProcess:
        cmd = self._base(extra) + list(args)
        logger.debug("rclone (sync): %s", shlex.join(cmd))
        return subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=timeout)

    # -- operations ---------------------------------------------------------
    async def list_directory(self, remote: str, path: str) -> List[FileEntry]:
        out = await self.run(["lsjson", "--no-mimetype", "--no-modtime", self.spec(remote, path)])
        try:
            items = json.loads(out or "[]")
        except json.JSONDecodeError as exc:
            raise RcloneError(f"Could not parse rclone output: {exc}")
        return [
            FileEntry(name=item.get("Name", ""), size=int(item.get("Size", 0) or 0), is_dir=bool(item.get("IsDir")))
            for item in items
        ]

    async def mkdir(self, remote: str, path: str) -> None:
        await self.run(["mkdir", self.spec(remote, path)])

    async def delete(self, remote: str, path: str, is_dir: bool) -> None:
        if is_dir:
            await self.run(["purge", self.spec(remote, path)])
        else:
            await self.run(["deletefile", self.spec(remote, path)])

    async def rmdir_quiet(self, remote: str, path: str) -> None:
        """Remove an (empty) directory, ignoring errors."""
        try:
            await self.run(["rmdir", self.spec(remote, path)])
        except RcloneError:
            pass

    async def moveto(self, remote: str, src: str, dst: str) -> None:
        await self.run(["moveto", self.spec(remote, src), self.spec(remote, dst)])

    async def size(self, remote: str, path: str) -> Tuple[int, int]:
        """Return (file count, total bytes) for a path."""
        out = await self.run(["size", "--json", self.spec(remote, path)])
        try:
            info = json.loads(out)
        except json.JSONDecodeError as exc:
            raise RcloneError(f"Could not parse rclone output: {exc}")
        return int(info.get("count", 0)), int(info.get("bytes", 0))

    async def find_partials(self, remote: str, path: str, recursive: bool) -> List[str]:
        """Find rclone ``*.partial`` leftovers below ``path``; returns paths relative to the remote."""
        args = ["lsjson", "--files-only", "--no-mimetype", "--no-modtime", "--include", "*.partial"]
        if recursive:
            args.append("-R")
        try:
            out = await self.run(args + [self.spec(remote, path)], extra=False)
            items = json.loads(out or "[]")
        except (RcloneError, json.JSONDecodeError):
            return []
        return [join_path(path, item.get("Path", "")) for item in items if item.get("Path")]

    def transfer(self, op: str, src: str, dst: str, files: Optional[Sequence[str]] = None,
                 stats_interval: str = "1s", extra_args: Sequence[str] = ()) -> Transfer:
        """Build a copy/move Transfer. With ``files``, only those names in ``src`` are transferred."""
        cmd = self._base() + [
            op, src, dst,
            "--use-json-log",
            "--log-level", "INFO",
            "--stats", stats_interval,
            "--stats-log-level", "NOTICE",
        ] + list(extra_args)
        cleanup: List[str] = []
        if files:
            fd, list_path = tempfile.mkstemp(prefix="files-", suffix=".txt", dir=cache_dir())
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write("\n".join(files) + "\n")
            cmd += ["--files-from-raw", list_path]
            cleanup.append(list_path)
        return Transfer(cmd, cleanup)

    # -- config -------------------------------------------------------------
    @staticmethod
    def _parse_listremotes(stdout: str) -> List[Tuple[str, str]]:
        remotes = []
        for line in stdout.splitlines():
            if ":" not in line:
                continue
            name, _, rtype = line.partition(":")
            remotes.append((name.strip(), rtype.strip()))
        return remotes

    def listremotes(self) -> List[Tuple[str, str]]:
        """Configured remotes as (name, type), via ``rclone listremotes --long``."""
        try:
            result = self.run_sync(["listremotes", "--long"])
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return []
        if result.returncode != 0:
            logger.debug("listremotes failed: %s", result.stderr)
            return []
        return self._parse_listremotes(result.stdout)

    async def listremotes_async(self) -> List[Tuple[str, str]]:
        """Async version of ``listremotes`` so UI interactions never block."""
        try:
            stdout = await self.run(["listremotes", "--long"], extra=False)
        except RcloneError as exc:
            logger.debug("listremotes failed: %s", exc)
            return []
        return self._parse_listremotes(stdout)
