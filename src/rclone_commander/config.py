"""Configuration management for rclone commander.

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
import configparser
import logging
import os
import re
from dataclasses import dataclass
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

PACKAGE_CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "rclone-commander.ini")

# section -> option -> default. Everything the app reads lives here, once.
DEFAULTS: Dict[str, Dict[str, str]] = {
    "General": {
        "default_left_remote": "",
        "default_right_remote": "",
        "local_default_path": "",
        "app_title": "rclone-commander",
        "debug": "false",
        "extra_rclone_flags": "",
    },
    "Display": {
        "show_hidden": "true",
    },
    "Behavior": {
        "confirm_copy": "true",
        "confirm_move": "true",
        "confirm_delete": "true",
        "confirm_overwrite": "true",
        "progress_stats_interval": "1s",
    },
    "KeyBindings": {
        "quit": "q",
        "switch_panel": "tab",
        "swap_panels": "ctrl+u",
        "rename": "f2",
        "show_dir_size": "f3",
        "copy": "f5",
        "move": "f6",
        "make_directory": "f7",
        "delete": "f8,delete",
        "select_remote": "f10",
        "refresh_panel": "ctrl+r",
        "quick_search": "slash",
        "parent_directory": "backspace",
        "select_all": "ctrl+a",
        "invert_selection": "asterisk",
        "toggle_hidden": "full_stop",
    },
    "StatusBar": {
        "copy_label": "Copy",
        "move_label": "Move",
        "delete_label": "Delete",
        "remotes_label": "Remotes",
        "switch_label": "Switch",
        "quit_label": "Quit",
    },
}


@dataclass(frozen=True)
class AppConfig:
    """Application configuration settings."""
    # General
    default_left_remote: str
    default_right_remote: str
    local_default_path: str
    app_title: str
    debug: bool
    extra_rclone_flags: str
    # Display
    show_hidden: bool
    # Behavior
    confirm_copy: bool
    confirm_move: bool
    confirm_delete: bool
    confirm_overwrite: bool
    progress_stats_interval: str
    # Key bindings
    key_quit: str
    key_switch_panel: str
    key_swap_panels: str
    key_rename: str
    key_show_dir_size: str
    key_copy: str
    key_move: str
    key_make_directory: str
    key_delete: str
    key_select_remote: str
    key_refresh_panel: str
    key_quick_search: str
    key_parent_directory: str
    key_select_all: str
    key_invert_selection: str
    key_toggle_hidden: str
    # Footer labels
    label_copy: str
    label_move: str
    label_delete: str
    label_remotes: str
    label_switch: str
    label_quit: str


def get_rclone_path() -> str:
    """Get rclone executable path from environment or default."""
    return os.environ.get("RCLONE_PATH", "rclone")


def get_config_path() -> Optional[str]:
    """rclone config file from RCLONE_CONFIG; None lets rclone use its own default."""
    return os.environ.get("RCLONE_CONFIG") or None


def get_user_app_config_path() -> str:
    """User config: $XDG_CONFIG_HOME/rclone-commander/rclone-commander.ini."""
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "rclone-commander", "rclone-commander.ini")


def get_app_config_paths() -> List[str]:
    """Config files in the order they are applied; later files override earlier ones."""
    return [p for p in (PACKAGE_CONFIG, get_user_app_config_path()) if os.path.exists(p)]


def load_app_config(paths: Optional[List[str]] = None) -> AppConfig:
    """Load defaults, then the bundled ini, then the user's ini on top."""
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_dict(DEFAULTS)
    for path in (get_app_config_paths() if paths is None else paths):
        try:
            with open(path, encoding="utf-8") as fh:
                parser.read_file(fh, source=path)
        except (configparser.Error, OSError, UnicodeDecodeError) as exc:
            logger.warning("Ignoring unreadable/invalid config file %s: %s", path, exc)

    def get(section: str, key: str) -> str:
        return parser.get(section, key).strip()

    def flag(section: str, key: str) -> bool:
        try:
            return parser.getboolean(section, key)
        except ValueError:
            return DEFAULTS[section][key] == "true"

    def key(name: str) -> str:
        keys = [k for k in get("KeyBindings", name).replace(" ", "").split(",") if k]
        if name != "switch_panel":
            # Terminals send Ctrl+I as Tab, so it can never reach the app as its own key
            # (older configs bound show_dir_size to it).
            keys = [k for k in keys if k != "ctrl+i"]
        return ",".join(keys) or DEFAULTS["KeyBindings"][name]

    raw_local_path = get("General", "local_default_path")
    local_default_path = os.path.abspath(os.path.expanduser(raw_local_path)) if raw_local_path else ""

    return AppConfig(
        default_left_remote=get("General", "default_left_remote"),
        default_right_remote=get("General", "default_right_remote"),
        local_default_path=local_default_path,
        app_title=get("General", "app_title"),
        debug=flag("General", "debug"),
        extra_rclone_flags=get("General", "extra_rclone_flags"),
        show_hidden=flag("Display", "show_hidden"),
        confirm_copy=flag("Behavior", "confirm_copy"),
        confirm_move=flag("Behavior", "confirm_move"),
        confirm_delete=flag("Behavior", "confirm_delete"),
        confirm_overwrite=flag("Behavior", "confirm_overwrite"),
        progress_stats_interval=get("Behavior", "progress_stats_interval") or "1s",
        key_quit=key("quit"),
        key_switch_panel=key("switch_panel"),
        key_swap_panels=key("swap_panels"),
        key_rename=key("rename"),
        key_show_dir_size=key("show_dir_size"),
        key_copy=key("copy"),
        key_move=key("move"),
        key_make_directory=key("make_directory"),
        key_delete=key("delete"),
        key_select_remote=key("select_remote"),
        key_refresh_panel=key("refresh_panel"),
        key_quick_search=key("quick_search"),
        key_parent_directory=key("parent_directory"),
        key_select_all=key("select_all"),
        key_invert_selection=key("invert_selection"),
        key_toggle_hidden=key("toggle_hidden"),
        label_copy=get("StatusBar", "copy_label"),
        label_move=get("StatusBar", "move_label"),
        label_delete=get("StatusBar", "delete_label"),
        label_remotes=get("StatusBar", "remotes_label"),
        label_switch=get("StatusBar", "switch_label"),
        label_quit=get("StatusBar", "quit_label"),
    )


def set_user_option(section: str, key: str, value: str, path: Optional[str] = None) -> bool:
    """Set one option in the user's ini, keeping the rest of the file (and its comments) intact."""
    path = path or get_user_app_config_path()
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        text = ""
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        lines = text.splitlines()

        header = re.compile(r"^\s*\[(.+?)\]\s*$")
        option = re.compile(rf"^\s*{re.escape(key)}\s*[=:]", re.IGNORECASE)
        in_section = False
        section_end = None
        found = False
        for i, line in enumerate(lines):
            m = header.match(line)
            if m:
                if in_section:
                    section_end = i
                    break
                in_section = m.group(1) == section
                if in_section:
                    section_end = len(lines)
                continue
            if in_section and option.match(line):
                lines[i] = f"{key} = {value}"
                found = True
                break
        if not found:
            if section_end is None:
                if lines and lines[-1].strip():
                    lines.append("")
                lines += [f"[{section}]", f"{key} = {value}"]
            else:
                # Insert before trailing blank lines of the section.
                insert_at = section_end
                while insert_at > 0 and not lines[insert_at - 1].strip():
                    insert_at -= 1
                lines.insert(insert_at, f"{key} = {value}")

        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        return True
    except OSError:
        return False

