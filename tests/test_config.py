from rclone_commander import config


def test_defaults_without_files():
    cfg = config.load_app_config(paths=[])
    assert cfg.key_copy == "f5"
    assert cfg.key_show_dir_size == "f3"
    assert cfg.confirm_delete is True


def test_user_overrides_package(tmp_path):
    pkg = tmp_path / "pkg.ini"
    pkg.write_text("[General]\nextra_rclone_flags = --transfers 6\napp_title = pkg\n")
    user = tmp_path / "user.ini"
    user.write_text("[General]\napp_title = mine\n")
    cfg = config.load_app_config(paths=[str(pkg), str(user)])
    assert cfg.app_title == "mine"
    assert cfg.extra_rclone_flags == "--transfers 6"  # not lost because the user file exists


def test_percent_sign_is_not_interpolated(tmp_path):
    f = tmp_path / "c.ini"
    f.write_text("[General]\napp_title = 100% rclone\n")
    assert config.load_app_config(paths=[str(f)]).app_title == "100% rclone"


def test_ctrl_i_binding_is_migrated(tmp_path):
    f = tmp_path / "c.ini"
    f.write_text("[KeyBindings]\nshow_dir_size = ctrl+i\n")
    assert config.load_app_config(paths=[str(f)]).key_show_dir_size == "f3"


def test_set_user_option_keeps_comments(tmp_path):
    f = tmp_path / "u.ini"
    f.write_text("# my comment\n[General]\napp_title = x\n\n[Display]\nshow_hidden = true\n")
    assert config.set_user_option("General", "debug", "true", str(f))
    assert config.set_user_option("Display", "show_hidden", "false", str(f))
    assert config.set_user_option("Behavior", "confirm_copy", "false", str(f))
    text = f.read_text()
    assert "# my comment" in text
    cfg = config.load_app_config(paths=[str(f)])
    assert cfg.debug is True and cfg.show_hidden is False and cfg.confirm_copy is False
    assert text.index("debug = true") < text.index("[Display]")


def test_malformed_config_falls_back_to_defaults(tmp_path):
    bad = tmp_path / "bad.ini"
    bad.write_text("not a valid ini header\nkey = val\n")
    cfg = config.load_app_config(paths=[str(bad)])
    assert cfg.key_copy == "f5"
    assert cfg.confirm_delete is True


def test_relative_local_default_path_is_normalized(tmp_path):
    f = tmp_path / "c.ini"
    f.write_text("[General]\nlocal_default_path = .\n")
    cfg = config.load_app_config(paths=[str(f)])
    assert cfg.local_default_path.startswith("/")


def test_set_user_option_case_insensitive_and_bare_filename(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    f = tmp_path / "bare.ini"
    f.write_text("[Display]\nShow_Hidden = true\n")
    assert config.set_user_option("Display", "show_hidden", "false", "bare.ini")
    assert f.read_text().count("hidden") == 1
    assert config.load_app_config(paths=[str(f)]).show_hidden is False
