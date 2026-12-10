from rclone_commander.rclone_wrapper import Rclone, format_size, is_root, join_path, parent_path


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
