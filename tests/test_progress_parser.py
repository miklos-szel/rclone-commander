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


def test_aggregate_progress_uses_known_dir_size_before_discovery_finishes():
    # rclone has only discovered 200 B so far, but rclone size reported 1000 B (5 files)
    step = pp.ProgressData(bytes=100, total_bytes=200, speed=100.0, eta=1.0, transfers=1, total_transfers=2)
    agg = pp.aggregate_progress(
        step,
        step_known_bytes=1000,
        step_known_files=5,
    )
    assert agg.bytes == 100
    assert agg.total_bytes == 1000
    assert agg.percentage == 10
    assert agg.transfers == 1
    assert agg.total_transfers == 5
    assert agg.eta == 9.0


def test_aggregate_progress_across_multiple_steps():
    # Step 1 completed 400 B (2 files); step 2 has 300 B known (3 files); step 3 has 300 B remaining (2 files)
    step = pp.ProgressData(bytes=150, total_bytes=300, speed=50.0, eta=3.0, transfers=1, total_transfers=3)
    agg = pp.aggregate_progress(
        step,
        completed_bytes=400,
        completed_files=2,
        completed_errors=1,
        step_known_bytes=300,
        step_known_files=3,
        remaining_bytes=300,
        remaining_files=2,
    )
    assert agg.bytes == 550
    assert agg.total_bytes == 1000
    assert agg.percentage == 55
    assert agg.transfers == 3
    assert agg.total_transfers == 7
    assert agg.errors == 1
    assert agg.eta == 9.0


def test_aggregate_progress_grows_if_rclone_reports_more_than_known():
    step = pp.ProgressData(bytes=600, total_bytes=1200, speed=200.0, eta=3.0, transfers=3, total_transfers=6)
    agg = pp.aggregate_progress(step, step_known_bytes=1000, step_known_files=4)
    assert agg.total_bytes == 1200
    assert agg.total_transfers == 6
    assert agg.percentage == 50


def test_parse_stats_ignores_booleans():
    s = pp.parse_stats({"bytes": True, "totalBytes": False, "eta": True, "speed": False})
    assert s.bytes == 0
    assert s.total_bytes == 0
    assert s.eta is None
    assert s.speed == 0.0
