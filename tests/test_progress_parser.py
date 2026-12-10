import json

from rclone_commander import progress_parser as pp

LINE = json.dumps({
    "level": "notice", "msg": "\nTransferred: ...",
    "stats": {
        "bytes": 1177920, "totalBytes": 3000000, "speed": 0, "eta": None, "errors": 0,
        "transfers": 0, "totalTransfers": 1, "elapsedTime": 1.0,
        "transferring": [{"bytes": 1177920, "eta": 2, "name": "f.bin", "percentage": 39,
                          "size": 3000000, "speed": 1178251.0}],
    },
})


def test_parse_stats_line():
    line = pp.parse_log_line(LINE)
    assert line.level == "notice"
    s = line.stats
    assert s.percentage == 39
    assert s.total_transfers == 1
    assert s.speed == 1178251.0  # falls back to the sum of per-file speeds
    assert s.eta is None
    f = s.transferring[0]
    assert (f.name, f.percentage, f.size, f.eta) == ("f.bin", 39, 3000000, 2)


def test_non_json_and_error_lines():
    assert pp.parse_log_line("2026/01/01 00:00:00 ERROR : boom") is None
    assert pp.parse_log_line("{not json") is None
    err = pp.parse_log_line('{"level":"error","msg":"permission denied"}')
    assert err.level == "error" and err.msg == "permission denied" and err.stats is None


def test_zero_total():
    assert pp.ProgressData().percentage == 0


def test_format_duration():
    assert pp.format_duration(None) == "-"
    assert pp.format_duration(5) == "5s"
    assert pp.format_duration(273) == "4m33s"
    assert pp.format_duration(3720) == "1h02m"
