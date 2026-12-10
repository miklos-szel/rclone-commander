"""Parser for rclone JSON log / stats output.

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
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class FileProgress:
    """Progress of a single file being transferred."""
    name: str = ""
    percentage: int = 0
    bytes: int = 0
    size: int = 0
    speed: float = 0.0
    eta: Optional[float] = None


@dataclass
class ProgressData:
    """Overall transfer progress, built from rclone's ``stats`` JSON object."""
    bytes: int = 0
    total_bytes: int = 0
    speed: float = 0.0
    eta: Optional[float] = None
    transfers: int = 0
    total_transfers: int = 0
    deletes: int = 0
    errors: int = 0
    elapsed: float = 0.0
    transferring: List[FileProgress] = field(default_factory=list)

    @property
    def percentage(self) -> int:
        if self.total_bytes <= 0:
            return 0
        return min(100, int(self.bytes * 100 / self.total_bytes))


@dataclass
class LogLine:
    """One line of rclone ``--use-json-log`` output."""
    level: str = ""
    msg: str = ""
    stats: Optional[ProgressData] = None


def _num(value: Any, default: float = 0) -> float:
    return value if isinstance(value, (int, float)) else default


def parse_stats(stats: Dict[str, Any]) -> ProgressData:
    """Convert rclone's ``stats`` object into ProgressData."""
    transferring = []
    for item in stats.get("transferring") or []:
        transferring.append(FileProgress(
            name=str(item.get("name", "")),
            percentage=int(_num(item.get("percentage"))),
            bytes=int(_num(item.get("bytes"))),
            size=int(_num(item.get("size"))),
            speed=float(_num(item.get("speed"))),
            eta=item.get("eta") if isinstance(item.get("eta"), (int, float)) else None,
        ))

    speed = float(_num(stats.get("speed")))
    if speed <= 0 and transferring:
        # rclone reports 0 overall speed for the first few ticks; use the sum of the files.
        speed = sum(f.speed for f in transferring)

    eta = stats.get("eta")
    return ProgressData(
        bytes=int(_num(stats.get("bytes"))),
        total_bytes=int(_num(stats.get("totalBytes"))),
        speed=speed,
        eta=eta if isinstance(eta, (int, float)) else None,
        transfers=int(_num(stats.get("transfers"))),
        total_transfers=int(_num(stats.get("totalTransfers"))),
        deletes=int(_num(stats.get("deletes"))),
        errors=int(_num(stats.get("errors"))),
        elapsed=float(_num(stats.get("elapsedTime"))),
        transferring=transferring,
    )


def parse_log_line(line: str) -> Optional[LogLine]:
    """Parse one JSON log line. Returns None for non-JSON lines."""
    line = line.strip()
    if not line.startswith("{"):
        return None
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None
    stats = obj.get("stats")
    return LogLine(
        level=str(obj.get("level", "")),
        msg=str(obj.get("msg", "")).strip(),
        stats=parse_stats(stats) if isinstance(stats, dict) else None,
    )


def format_duration(seconds: Optional[float]) -> str:
    """Format seconds as a compact duration such as ``1h02m`` or ``4m33s``."""
    if seconds is None or seconds < 0:
        return "-"
    seconds = int(round(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h{minutes:02d}m"
    if minutes:
        return f"{minutes}m{secs:02d}s"
    return f"{secs}s"
