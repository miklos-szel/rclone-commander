import pytest

from rclone_commander.progress_parser import FileProgress, parse_log_content

OLD = """
Transferred:   	   15.031 MiB / 233.367 MiB, 6%, 817.606 KiB/s, ETA 4m33s
Transferred:            0 / 1, 0%
Transferring:
 *                        big: file.bin:  6% /233.367Mi, 817.618Ki/s, 4m33s
"""
NEW = """
Transferred:   	    3.113 MiB / 25.749 MiB, 12%, 0 B/s, ETA -
Checks:                 0 / 0, -, Listed 3
Transferred:            0 / 3, 0%
Transferring:
 *                                      big1.bin: 12% / 8.583 MiB, 1.090 MiB/s, 6s
 *                                      big2.bin:  0% / 8.583 MiB, 0/s, -
"""


@pytest.mark.parametrize("log, percentage, files", [
    (OLD, 6, (FileProgress("big: file.bin", 6, "233.367Mi", "817.618Ki/s", "4m33s"),)),
    (NEW, 12, (FileProgress("big1.bin", 12, "8.583 MiB", "1.090 MiB/s", "6s"),
               FileProgress("big2.bin", 0, "8.583 MiB", "0/s", "-"))),
])
def test_both_rclone_formats(log, percentage, files):
    progress = parse_log_content(log)
    assert progress.overall_percentage == percentage
    assert progress.transferring_files == files
