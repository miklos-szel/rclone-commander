#!/usr/bin/env python3
"""rclone-commander - A dual-pane TUI file manager for rclone.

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
import argparse
import asyncio
import logging
import os
import sys
import time
from typing import Callable, Dict, List, Optional, Set, Tuple

from rich.markup import escape
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Footer, Header, Input, OptionList, ProgressBar, Static
from textual.widgets.option_list import Option

from . import __version__
from . import config
from . import progress_parser
from .rclone_wrapper import (
    FileEntry, Rclone, RcloneError, Transfer, cache_dir, format_size, format_speed,
    is_root, join_path, parent_path,
)

logger = logging.getLogger("rclone_commander")

SIZE_COLUMN_WIDTH = 15
MAX_FILE_ROWS = 8  # per-file progress rows in the progress dialog
PANEL_ACTIONS = {
    "copy", "move", "delete", "make_directory", "rename", "select_remote", "refresh_panel",
    "quick_search", "show_dir_size", "switch_panel", "swap_panels", "parent_directory",
    "select_all", "invert_selection", "toggle_hidden",
}


def setup_debug_logging(enabled: bool) -> Optional[str]:
    """Log to the cache directory when enabled by config, --debug or RCLONE_DEBUG=1."""
    if not (enabled or os.environ.get("RCLONE_DEBUG", "").lower() in ("1", "true", "yes")):
        logging.getLogger().addHandler(logging.NullHandler())
        return None
    path = os.path.join(cache_dir(), "debug.log")
    logging.basicConfig(
        filename=path,
        level=logging.DEBUG,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        force=True,
    )
    logger.info("rclone-commander %s debug logging enabled", __version__)
    return path


def plural(count: int, word: str, plural_word: Optional[str] = None) -> str:
    return f"{count} {word if count == 1 else (plural_word or word + 's')}"


def describe_items(entries: List[FileEntry]) -> str:
    files = sum(1 for e in entries if not e.is_dir)
    dirs = len(entries) - files
    parts = []
    if files:
        parts.append(plural(files, "file"))
    if dirs:
        parts.append(plural(dirs, "directory", "directories"))
    return " and ".join(parts) or "nothing"


# ---------------------------------------------------------------------------
# File panel
# ---------------------------------------------------------------------------

class FileListView(DataTable):
    """One side of the commander: a directory listing on a remote."""

    BINDINGS = [
        Binding("space,insert", "toggle_select", "Select", show=False),
        Binding("shift+up", "toggle_select_up", "Select up", show=False),
        Binding("shift+down", "toggle_select_down", "Select down", show=False),
        Binding("left", "half_page_up", "Half page up", show=False),
        Binding("right", "half_page_down", "Half page down", show=False),
    ]

    def __init__(self, rclone: Rclone, remote: str, path: str, show_hidden: bool = True, **kwargs):
        super().__init__(cursor_type="row", show_header=False, zebra_stripes=False, **kwargs)
        self.rclone = rclone
        self.remote = remote
        self.path = path
        self.show_hidden = show_hidden
        self.all_entries: List[FileEntry] = []
        self.entries: List[FileEntry] = []   # visible entries, in display order
        self._row_keys: List[str] = []
        self.selected: Set[str] = set()
        self.error = ""
        self.loaded = False
        self._name_col = self.add_column("Name", key="name")
        self._size_col = self.add_column("Size", width=SIZE_COLUMN_WIDTH, key="size")
        self._loading_timer = None
        self._load_gen = 0
        self._update_title()

    # -- geometry -----------------------------------------------------------
    def on_mount(self) -> None:
        self.load(self.path)

    def on_resize(self) -> None:
        self._fit_columns()
        self._update_title()

    def _fit_columns(self) -> None:
        """Give the name column all the width the size column doesn't use."""
        width = self.scrollable_content_region.width
        if width <= 0:
            return
        name_width = max(8, width - SIZE_COLUMN_WIDTH - 4 * self.cell_padding)
        column = self.columns.get(self._name_col)
        if column is None or (column.width == name_width and not column.auto_width):
            return
        column.width = name_width
        column.auto_width = False
        self._require_update_dimensions = True
        self._clear_caches()
        self.refresh()

    # -- helpers ------------------------------------------------------------
    @property
    def has_parent(self) -> bool:
        return not is_root(self.path)

    @property
    def offset(self) -> int:
        return 1 if self.has_parent else 0

    def entry_at(self, row: int) -> Optional[FileEntry]:
        index = row - self.offset
        if 0 <= index < len(self.entries):
            return self.entries[index]
        return None

    def row_of(self, name: str) -> Optional[int]:
        for i, entry in enumerate(self.entries):
            if entry.name == name:
                return i + self.offset
        return None

    @property
    def current_entry(self) -> Optional[FileEntry]:
        return self.entry_at(self.cursor_row) if self.row_count else None

    def spec(self, name: str = "") -> str:
        return self.rclone.spec(self.remote, join_path(self.path, name))

    def location(self) -> str:
        return f"{self.remote}:{self.path or '/'}"

    def get_selected_entries(self) -> List[FileEntry]:
        """Selected entries, or the one under the cursor when nothing is selected."""
        if self.selected:
            return [e for e in self.entries if e.name in self.selected]
        entry = self.current_entry
        return [entry] if entry else []

    # -- loading ------------------------------------------------------------
    def load(self, path: Optional[str] = None, focus: Optional[str] = None, keep_state: bool = False) -> None:
        """List ``path`` (default: current) in the background."""
        target = self.path if path is None else path
        self.run_worker(self._load(target, focus, keep_state), group=f"list-{self.id}", exclusive=True,
                        exit_on_error=False)

    async def _load(self, path: str, focus: Optional[str], keep_state: bool) -> None:
        self._load_gen += 1
        gen = self._load_gen
        self._show_loading_soon()
        try:
            entries = await self.rclone.list_directory(self.remote, path)
        except RcloneError as err:
            self.app.notify(f"{self.remote}:{path or '/'}\n{err}", title="Cannot open", severity="error")
            if path == self.path or not self.loaded:
                # Refresh of the current dir failed (or first load): show the error in place.
                self.path = path
                self.error = str(err)
                self._populate([], None, keep_state=False)
            return
        finally:
            if self._load_gen == gen:
                self._hide_loading()
        navigated = path != self.path
        self.path = path
        self.error = ""
        self.loaded = True
        self._populate(entries, focus, keep_state=keep_state and not navigated)

    def _show_loading_soon(self) -> None:
        # Only show the spinner for slow (remote) listings, to avoid flicker locally.
        if self._loading_timer is None:
            self._loading_timer = self.set_timer(0.25, lambda: setattr(self, "loading", True))

    def _hide_loading(self) -> None:
        if self._loading_timer is not None:
            self._loading_timer.stop()
            self._loading_timer = None
        self.loading = False

    def set_remote(self, remote: str, path: str) -> None:
        self.remote = remote
        self.selected.clear()
        self.loaded = False
        self.load(path)

    def _populate(self, entries: List[FileEntry], focus: Optional[str], keep_state: bool) -> None:
        previous_entry = self.current_entry if keep_state else None
        previous_row = self.cursor_row if keep_state else 0

        self.all_entries = entries
        visible = entries if self.show_hidden else [e for e in entries if not e.name.startswith(".")]
        self.entries = sorted(visible, key=lambda e: (not e.is_dir, e.name.lower(), e.name))
        names = {e.name for e in self.entries}
        self.selected = (self.selected & names) if keep_state else set()

        self.clear()
        rows = []
        keys = []
        self._row_keys = []
        used_keys: Set[str] = set()
        if self.has_parent:
            rows.append((Text("..", style="bold cyan"), Text("")))
            keys.append("\x00parent")
            used_keys.add("\x00parent")
        for idx, entry in enumerate(self.entries):
            key = entry.name if entry.name not in used_keys else f"{entry.name}\x00{idx}"
            used_keys.add(key)
            rows.append(self._cells(entry))
            keys.append(key)
            self._row_keys.append(key)
        for cells, key in zip(rows, keys):
            self.add_row(*cells, key=key)

        target = 0
        if focus is not None and self.row_of(focus) is not None:
            target = self.row_of(focus)
        elif previous_entry is not None and self.row_of(previous_entry.name) is not None:
            target = self.row_of(previous_entry.name)
        elif keep_state:
            target = min(previous_row, max(0, self.row_count - 1))
        if self.row_count:
            self.move_cursor(row=target, animate=False)
        self._fit_columns()
        self._update_title()
        self._update_subtitle()

    # -- rendering ----------------------------------------------------------
    def _cells(self, entry: FileEntry, size_override: Optional[str] = None) -> Tuple[Text, Text]:
        selected = entry.name in self.selected
        if entry.is_dir:
            style = "black on blue" if selected else "bold blue"
            name = Text(entry.name + "/", style=style, no_wrap=True, overflow="ellipsis")
        else:
            style = "black on white" if selected else ""
            name = Text(entry.name, style=style, no_wrap=True, overflow="ellipsis")
        size = size_override if size_override is not None else ("" if entry.is_dir else format_size(entry.size))
        return name, Text(size, style="dim", justify="left", no_wrap=True)

    def _refresh_row(self, entry: FileEntry, size_override: Optional[str] = None) -> None:
        name, size = self._cells(entry, size_override)
        for e, key in zip(self.entries, self._row_keys):
            if e.name == entry.name:
                self.update_cell(key, self._name_col, name)
                if size_override is not None or not entry.is_dir:
                    self.update_cell(key, self._size_col, size)

    def show_dir_size(self, entry: FileEntry, text: str) -> None:
        if self.row_of(entry.name) is not None:
            self._refresh_row(entry, size_override=text)

    def _update_title(self) -> None:
        title = self.location()
        room = self.size.width - 6
        if room > 10 and len(title) > room:
            # Keep the end of long paths visible: it's the part that changes.
            title = "…" + title[-(room - 1):]
        self.border_title = escape(title)

    def _update_subtitle(self) -> None:
        if self.error:
            self.border_subtitle = f"[red]{escape(self.error[:80])}[/red]"
            return
        if self.selected:
            chosen = [e for e in self.entries if e.name in self.selected]
            size = sum(e.size for e in chosen if not e.is_dir)
            self.border_subtitle = f"[b]{len(chosen)} selected[/b] · {format_size(size)}"
            return
        dirs = sum(1 for e in self.entries if e.is_dir)
        files = len(self.entries) - dirs
        hidden = len(self.all_entries) - len(self.entries)
        text = f"{plural(dirs, 'dir')}, {plural(files, 'file')}"
        if hidden:
            text += f" · {hidden} hidden"
        self.border_subtitle = text

    # -- selection ----------------------------------------------------------
    def _toggle(self, entry: FileEntry) -> None:
        if entry.name in self.selected:
            self.selected.discard(entry.name)
        else:
            self.selected.add(entry.name)
        self._refresh_row(entry)

    def toggle_at_cursor(self) -> None:
        entry = self.current_entry
        if entry is not None:
            self._toggle(entry)
            self._update_subtitle()

    def set_selection(self, names: Set[str]) -> None:
        changed = self.selected ^ names
        self.selected = set(names)
        for entry in self.entries:
            if entry.name in changed:
                self._refresh_row(entry)
        self._update_subtitle()

    def clear_selection(self) -> None:
        self.set_selection(set())

    def action_toggle_select(self) -> None:
        self.toggle_at_cursor()
        self.action_cursor_down()

    def action_toggle_select_down(self) -> None:
        self.action_toggle_select()

    def action_toggle_select_up(self) -> None:
        self.toggle_at_cursor()
        self.action_cursor_up()

    def select_all(self) -> None:
        self.set_selection({e.name for e in self.entries})

    def invert_selection(self) -> None:
        self.set_selection({e.name for e in self.entries} - self.selected)

    def toggle_hidden(self) -> None:
        self.show_hidden = not self.show_hidden
        self._populate(self.all_entries, None, keep_state=True)

    # -- navigation ---------------------------------------------------------
    def action_half_page_up(self) -> None:
        step = max(1, self.scrollable_content_region.height // 2)
        self.move_cursor(row=max(0, self.cursor_row - step))

    def action_half_page_down(self) -> None:
        if not self.row_count:
            return
        step = max(1, self.scrollable_content_region.height // 2)
        self.move_cursor(row=min(self.row_count - 1, self.cursor_row + step))

    def go_parent(self) -> None:
        if self.has_parent:
            leaving = self.path.rstrip("/").rsplit("/", 1)[-1]
            self.load(parent_path(self.path), focus=leaving)

    def jump_to(self, text: str) -> bool:
        """Move the cursor to the first name starting with (else containing) ``text``."""
        needle = text.lower()
        if not needle:
            return False
        for matcher in (str.startswith, str.__contains__):
            for entry in self.entries:
                if matcher(entry.name.lower(), needle):
                    self.move_cursor(row=self.row_of(entry.name))
                    return True
        return False

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        if self.has_parent and event.cursor_row == 0:
            self.go_parent()
            return
        entry = self.entry_at(event.cursor_row)
        if entry is not None and entry.is_dir:
            self.load(join_path(self.path, entry.name))

    def on_focus(self) -> None:
        app = self.app
        if isinstance(app, RcloneCommander):
            app.active_panel = self


# ---------------------------------------------------------------------------
# Dialogs
# ---------------------------------------------------------------------------

DIALOG_CSS = """
.dialog {
    width: 70;
    max-width: 95%;
    height: auto;
    max-height: 90%;
    border: thick $primary;
    background: $surface;
    padding: 1 2;
}
.dialog-title {
    width: 100%;
    content-align: center middle;
    text-style: bold;
    color: $accent;
    margin-bottom: 1;
}
.dialog-hint {
    width: 100%;
    content-align: center middle;
    color: $text-muted;
    margin-top: 1;
}
.dialog-buttons {
    width: 100%;
    height: auto;
    align: center middle;
    margin-top: 1;
}
.dialog-buttons Button {
    margin: 0 1;
}
"""


class ConfirmModal(ModalScreen[bool]):
    """Yes/No question."""

    DEFAULT_CSS = DIALOG_CSS + """
    ConfirmModal { align: center middle; }
    #confirm-body { width: 100%; }
    """

    BINDINGS = [
        Binding("escape,n,q", "answer(False)", "No", show=False),
        Binding("y", "answer(True)", "Yes", show=False),
    ]

    def __init__(self, title: str, body: Text, yes_label: str = "Yes", danger: bool = False):
        super().__init__()
        self._title = title
        self._body = body
        self._yes_label = yes_label
        self._danger = danger

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(self._title, classes="dialog-title", markup=False)
            yield Static(self._body, id="confirm-body")
            with Horizontal(classes="dialog-buttons"):
                yield Button(f"{self._yes_label} (y)", variant="error" if self._danger else "primary", id="yes")
                yield Button("Cancel (n)", id="no")

    def on_mount(self) -> None:
        # Destructive actions default to Cancel so a stray Enter is harmless.
        self.query_one("#no" if self._danger else "#yes", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")

    def action_answer(self, value: bool) -> None:
        self.dismiss(value)


class InputModal(ModalScreen[Optional[str]]):
    """Ask for a single line of text (new directory, rename)."""

    DEFAULT_CSS = DIALOG_CSS + """
    InputModal { align: center middle; }
    """

    BINDINGS = [Binding("escape", "cancel", "Cancel", show=False)]

    def __init__(self, title: str, value: str = "", placeholder: str = "", hint: str = "Enter to confirm, Esc to cancel"):
        super().__init__()
        self._title = title
        self._value = value
        self._placeholder = placeholder
        self._hint = hint

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(self._title, classes="dialog-title", markup=False)
            yield Input(value=self._value, placeholder=self._placeholder)
            yield Static(self._hint, classes="dialog-hint", markup=False)

    def on_mount(self) -> None:
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        value = event.value.strip()
        self.dismiss(value or None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class QuickSearchModal(ModalScreen[bool]):
    """Type-ahead search: the cursor follows as you type. Enter keeps it, Esc goes back."""

    DEFAULT_CSS = DIALOG_CSS + """
    QuickSearchModal { align: center top; background: transparent; }
    QuickSearchModal .dialog { width: 50; margin-top: 3; padding: 0 1; }
    #search-status { color: $text-muted; height: 1; }
    """

    BINDINGS = [Binding("escape", "cancel", "Cancel", show=False)]

    def __init__(self, on_change: Callable[[str], bool]):
        super().__init__()
        self._on_change = on_change

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Input(placeholder="Search: type a name…")
            yield Static("Enter: keep · Esc: back", id="search-status")

    def on_mount(self) -> None:
        self.query_one(Input).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        status = self.query_one("#search-status", Static)
        if not event.value:
            status.update("Enter: keep · Esc: back")
        elif self._on_change(event.value):
            status.update("Enter: keep · Esc: back")
        else:
            status.update(Text("No match", style="red"))

    def on_input_submitted(self) -> None:
        self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(False)


class RemoteSelectionScreen(ModalScreen[Optional[str]]):
    """Pick a remote for the active panel."""

    DEFAULT_CSS = DIALOG_CSS + """
    RemoteSelectionScreen { align: center middle; }
    RemoteSelectionScreen .dialog { width: 60; }
    #remote-list { height: auto; max-height: 20; border: solid $primary; }
    """

    BINDINGS = [Binding("escape,q", "cancel", "Cancel", show=False)]

    def __init__(self, remotes: List[Tuple[str, str]], current: str):
        super().__init__()
        self._remotes = remotes
        self._current = current

    def compose(self) -> ComposeResult:
        options = []
        for name, rtype in self._remotes:
            label = Text(name, style="bold" if name == self._current else "")
            if rtype:
                label.append(f"  ({rtype})", style="dim")
            if name == self._current:
                label.append("  ◀ current", style="green")
            options.append(Option(label, id=name))
        with Vertical(classes="dialog"):
            yield Static("Select remote", classes="dialog-title")
            yield OptionList(*options, id="remote-list")
            yield Static("Enter to select, Esc to cancel", classes="dialog-hint")

    def on_mount(self) -> None:
        option_list = self.query_one(OptionList)
        for index, (name, _) in enumerate(self._remotes):
            if name == self._current:
                option_list.highlighted = index
        option_list.focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)

    def action_cancel(self) -> None:
        self.dismiss(None)


class ProgressModal(ModalScreen[None]):
    """Live progress of a transfer or delete. The work itself runs in an app worker."""

    DEFAULT_CSS = DIALOG_CSS + """
    ProgressModal { align: center middle; }
    ProgressModal .dialog { width: 90; }
    #progress-step { width: 100%; color: $text-muted; }
    ProgressModal ProgressBar { width: 100%; }
    ProgressModal ProgressBar Bar { width: 1fr; }
    ProgressModal Bar > .bar--bar { background: $panel; }
    ProgressModal Bar > .bar--complete { background: $panel; }
    #progress-overall { margin-top: 1; }
    #progress-stats { width: 100%; margin-bottom: 1; }
    .file-row { height: 2; width: 100%; }
    .file-name { height: 1; width: 100%; color: $accent; }
    #progress-more { color: $text-muted; height: auto; }
    """

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, title: str, on_cancel: Callable[[], None]):
        super().__init__()
        self._title = title
        self._on_cancel = on_cancel

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(self._title, id="progress-title", classes="dialog-title", markup=False)
            yield Static("", id="progress-step", markup=False)
            yield ProgressBar(total=100, show_eta=False, id="progress-overall")
            yield Static("", id="progress-stats", markup=False)
            for i in range(MAX_FILE_ROWS):
                with Vertical(classes="file-row", id=f"file-row-{i}"):
                    yield Static("", classes="file-name", markup=False)
                    yield ProgressBar(total=100, show_eta=False, classes="file-bar")
            yield Static("", id="progress-more", markup=False)
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel (Esc)", variant="error", id="cancel")

    def on_mount(self) -> None:
        for i in range(MAX_FILE_ROWS):
            self.query_one(f"#file-row-{i}").display = False

    def set_step(self, text: str) -> None:
        if not self.is_mounted:
            return
        self.query_one("#progress-step", Static).update(text)

    def set_overall(self, percentage: float, stats: str) -> None:
        if not self.is_mounted:
            return
        self.query_one("#progress-overall", ProgressBar).update(progress=percentage)
        self.query_one("#progress-stats", Static).update(stats)

    def update_transfer(self, data: progress_parser.ProgressData) -> None:
        if not self.is_mounted:
            return
        parts = [f"{format_size(data.bytes)} / {format_size(data.total_bytes)}"]
        if data.speed:
            parts.append(format_speed(data.speed))
        if data.eta is not None:
            parts.append(f"ETA {progress_parser.format_duration(data.eta)}")
        if data.total_transfers:
            parts.append(f"{data.transfers}/{data.total_transfers} files")
        if data.errors:
            parts.append(f"{plural(data.errors, 'error')}")
        self.set_overall(data.percentage, " · ".join(parts))

        files = data.transferring
        for i in range(MAX_FILE_ROWS):
            row = self.query_one(f"#file-row-{i}")
            if i < len(files):
                f = files[i]
                detail = f"{format_size(f.size)}"
                if f.speed:
                    detail += f" · {format_speed(f.speed)}"
                if f.eta is not None:
                    detail += f" · ETA {progress_parser.format_duration(f.eta)}"
                row.query_one(".file-name", Static).update(Text.assemble(
                    (f.name, "bold"), ("  " + detail, "dim")))
                row.query_one(ProgressBar).update(progress=f.percentage)
                row.display = True
            else:
                row.display = False
        extra = len(files) - MAX_FILE_ROWS
        self.query_one("#progress-more", Static).update(f"…and {extra} more" if extra > 0 else "")

    def clear_files(self) -> None:
        if not self.is_mounted:
            return
        for i in range(MAX_FILE_ROWS):
            self.query_one(f"#file-row-{i}").display = False
        self.query_one("#progress-more", Static).update("")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.action_cancel()

    def action_cancel(self) -> None:
        self.query_one("#progress-title", Static).update(f"{self._title} — cancelling…")
        self.query_one("#cancel", Button).disabled = True
        self._on_cancel()


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------

class RcloneCommander(App):
    """Main TUI application for rclone."""

    ENABLE_COMMAND_PALETTE = False
    TITLE = "rclone-commander"

    CSS = """
    Screen { background: $surface; }
    #panels { height: 1fr; }
    FileListView {
        border: solid $primary;
        border-title-align: left;
        border-subtitle-align: right;
        height: 100%;
        width: 1fr;
    }
    FileListView:focus {
        border: solid $accent;
        border-title-style: bold;
    }
    """

    def __init__(self, left_remote: Optional[str] = None, right_remote: Optional[str] = None,
                 app_config: Optional[config.AppConfig] = None):
        super().__init__()
        self.app_config = app_config or config.load_app_config()
        self.rclone = Rclone(config.get_rclone_path(), config.get_config_path(), self.app_config.extra_rclone_flags)
        self.remotes = self.rclone.listremotes()
        self.rclone.local_configured = any(name == "local" for name, _ in self.remotes)

        names = [name for name, _ in self.remotes if name != "local"]
        self.left_remote = left_remote or self.app_config.default_left_remote or "local"
        self.right_remote = (right_remote or self.app_config.default_right_remote
                             or (names[0] if names else "local"))

        self.left_panel: Optional[FileListView] = None
        self.right_panel: Optional[FileListView] = None
        self.active_panel: Optional[FileListView] = None
        self._busy = False
        self._transfer: Optional[Transfer] = None
        self._active_task: Optional[asyncio.Task] = None
        self._cancel_requested = False

    # -- layout -------------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="panels"):
            self.left_panel = FileListView(self.rclone, self.left_remote, self.start_path(self.left_remote),
                                           self.app_config.show_hidden, id="left-panel")
            self.right_panel = FileListView(self.rclone, self.right_remote, self.start_path(self.right_remote),
                                            self.app_config.show_hidden, id="right-panel")
            yield self.left_panel
            yield self.right_panel
        yield Footer()

    def start_path(self, remote: str) -> str:
        if remote == "local":
            return self.app_config.local_default_path or os.path.expanduser("~")
        return ""

    def on_mount(self) -> None:
        self.title = self.app_config.app_title
        cfg = self.app_config
        bindings = [
            (cfg.key_quit, "quit", cfg.label_quit, True),
            (cfg.key_switch_panel, "switch_panel", cfg.label_switch, False),
            (cfg.key_rename, "rename", "Rename", True),
            (cfg.key_show_dir_size, "show_dir_size", "Size", True),
            (cfg.key_copy, "copy", cfg.label_copy, True),
            (cfg.key_move, "move", cfg.label_move, True),
            (cfg.key_make_directory, "make_directory", "MkDir", True),
            (cfg.key_delete, "delete", cfg.label_delete, True),
            (cfg.key_select_remote, "select_remote", cfg.label_remotes, True),
            (cfg.key_quick_search, "quick_search", "Search", True),
            (cfg.key_swap_panels, "swap_panels", "Swap", False),
            (cfg.key_refresh_panel, "refresh_panel", "Refresh", False),
            (cfg.key_parent_directory, "parent_directory", "Up", False),
            (cfg.key_select_all, "select_all", "Select all", False),
            (cfg.key_invert_selection, "invert_selection", "Invert", False),
            (cfg.key_toggle_hidden, "toggle_hidden", "Hidden", False),
        ]
        for keys, action, label, show in bindings:
            if keys:
                self.bind(keys, action, description=label, show=show)
        self.active_panel = self.left_panel
        if self.left_panel:
            self.left_panel.focus()

    # -- helpers ------------------------------------------------------------
    @property
    def other_panel(self) -> Optional[FileListView]:
        return self.right_panel if self.active_panel is self.left_panel else self.left_panel

    def check_action(self, action: str, parameters: tuple) -> Optional[bool]:
        # Panel shortcuts must not fire underneath an open dialog.
        if action in PANEL_ACTIONS and len(self.screen_stack) > 1:
            return False
        return True

    def _start(self) -> bool:
        if self._busy:
            self.notify("Another operation is still running.", severity="warning")
            return False
        return True

    # -- simple actions -----------------------------------------------------
    def action_switch_panel(self) -> None:
        target = self.other_panel
        if target:
            target.focus()

    def action_swap_panels(self) -> None:
        left, right = self.left_panel, self.right_panel
        if not left or not right:
            return
        (left.remote, left.path), (right.remote, right.path) = (right.remote, right.path), (left.remote, left.path)
        for panel in (left, right):
            panel.selected.clear()
            panel.loaded = False
            panel.load()
        self.action_switch_panel()

    def action_parent_directory(self) -> None:
        if self.active_panel:
            self.active_panel.go_parent()

    def action_select_all(self) -> None:
        if self.active_panel:
            self.active_panel.select_all()

    def action_invert_selection(self) -> None:
        if self.active_panel:
            self.active_panel.invert_selection()

    def action_toggle_hidden(self) -> None:
        for panel in (self.left_panel, self.right_panel):
            if panel:
                panel.toggle_hidden()
        shown = self.active_panel.show_hidden if self.active_panel else True
        self.notify("Hidden files shown" if shown else "Hidden files hidden", timeout=2)

    def action_refresh_panel(self) -> None:
        if self.active_panel:
            self.active_panel.load(keep_state=True)

    async def action_select_remote(self) -> None:
        panel = self.active_panel
        if not panel:
            return
        self.remotes = await self.rclone.listremotes_async() or self.remotes
        self.rclone.local_configured = any(name == "local" for name, _ in self.remotes)
        choices = [("local", "local filesystem")] + [(n, t) for n, t in self.remotes if n != "local"]

        def chosen(remote: Optional[str]) -> None:
            if remote:
                panel.set_remote(remote, self.start_path(remote))

        self.push_screen(RemoteSelectionScreen(choices, panel.remote), chosen)

    def action_quick_search(self) -> None:
        panel = self.active_panel
        if not panel:
            return
        original = panel.cursor_row

        def done(keep: Optional[bool]) -> None:
            if not keep:
                panel.move_cursor(row=original)

        self.push_screen(QuickSearchModal(panel.jump_to), done)

    async def action_quit(self) -> None:
        if not self._busy:
            self.exit()
            return

        async def answer(yes: Optional[bool]) -> None:
            if yes:
                self._request_cancel()
                if self._transfer:
                    proc = self._transfer.process
                    if proc is not None and proc.returncode is None:
                        try:
                            await asyncio.wait_for(proc.wait(), timeout=3.5)
                        except asyncio.TimeoutError:
                            pass
                if self._active_task and not self._active_task.done():
                    try:
                        await asyncio.wait_for(asyncio.shield(self._active_task), timeout=1.5)
                    except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                        pass
                self.exit()

        self.push_screen(ConfirmModal("Quit", Text("An operation is still running. Cancel it and quit?"),
                                      "Quit", danger=True), answer)

    # -- directory size -----------------------------------------------------
    def action_show_dir_size(self) -> None:
        panel = self.active_panel
        entry = panel.current_entry if panel else None
        if not panel or entry is None:
            return
        if not entry.is_dir:
            self.notify(f"{entry.name}: {format_size(entry.size)}", timeout=3)
            return
        panel.show_dir_size(entry, "…")
        self.run_worker(self._dir_size(panel, entry), group="dirsize", exit_on_error=False)

    async def _dir_size(self, panel: FileListView, entry: FileEntry) -> None:
        orig_remote, orig_path = panel.remote, panel.path
        try:
            count, total = await self.rclone.size(orig_remote, join_path(orig_path, entry.name))
        except RcloneError as err:
            if panel.remote == orig_remote and panel.path == orig_path:
                panel.show_dir_size(entry, "?")
            self.notify(str(err), title=f"Size of {entry.name}", severity="error")
            return
        if panel.remote == orig_remote and panel.path == orig_path:
            panel.show_dir_size(entry, format_size(total))
        self.notify(f"{plural(count, 'file')}, {format_size(total)}", title=f"{entry.name}/", timeout=5)

    # -- make directory / rename ---------------------------------------------
    def action_make_directory(self) -> None:
        panel = self.active_panel
        if not panel:
            return
        orig_remote, orig_path = panel.remote, panel.path

        async def create(name: Optional[str]) -> None:
            if not name:
                return
            clean = name.strip("/")
            if not clean:
                self.notify("Invalid directory name.", severity="warning")
                return
            try:
                await self.rclone.mkdir(orig_remote, join_path(orig_path, clean))
            except RcloneError as err:
                self.notify(str(err), title=f"Cannot create {clean}", severity="error")
                return
            if panel.remote == orig_remote and panel.path == orig_path:
                panel.load(focus=clean.split("/")[0], keep_state=True)

        self.push_screen(InputModal("Create directory", placeholder="Directory name"), create)

    def action_rename(self) -> None:
        panel = self.active_panel
        entry = panel.current_entry if panel else None
        if not panel or entry is None:
            return
        orig_remote, orig_path = panel.remote, panel.path

        async def rename(new_name: Optional[str]) -> None:
            if not new_name or new_name == entry.name:
                return
            if new_name in (".", ".."):
                self.notify("Invalid name.", severity="warning")
                return
            if "/" in new_name:
                self.notify("Use F6 to move to another directory.", severity="warning")
                return
            if any(e.name == new_name for e in panel.all_entries):
                self.notify(f"{new_name} already exists.", severity="error")
                return
            try:
                await self.rclone.moveto(orig_remote, join_path(orig_path, entry.name),
                                         join_path(orig_path, new_name))
            except RcloneError as err:
                self.notify(str(err), title=f"Cannot rename {entry.name}", severity="error")
                return
            if panel.remote == orig_remote and panel.path == orig_path:
                panel.selected.discard(entry.name)
                panel.load(focus=new_name, keep_state=True)

        self.push_screen(InputModal(f"Rename {entry.name}", value=entry.name), rename)

    # -- delete ---------------------------------------------------------------
    def action_delete(self) -> None:
        panel = self.active_panel
        if not panel or not self._start():
            return
        entries = panel.get_selected_entries()
        if not entries:
            return

        def go() -> None:
            self._busy = True
            self.run_worker(self._delete(panel, entries), group="operation", exit_on_error=False)

        if not self.app_config.confirm_delete:
            go()
            return
        body = Text.assemble(("Delete ", ""), (describe_items(entries), "bold"), (" from ", ""),
                             (panel.location(), "bold"), ("?\n", ""))
        body.append_text(self._name_preview(entries))
        if any(e.is_dir for e in entries):
            body.append("\nDirectories are deleted with everything inside them.", style="red")
        self.push_screen(ConfirmModal("Delete", body, "Delete", danger=True),
                         lambda ok: go() if ok else None)

    async def _delete(self, panel: FileListView, entries: List[FileEntry]) -> None:
        self._cancel_requested = False
        remote, path = panel.remote, panel.path
        modal = ProgressModal("Deleting", self._request_cancel)
        await self.push_screen(modal)
        done = 0
        error = ""
        try:
            for entry in entries:
                if self._cancel_requested:
                    break
                modal.set_step(f"{entry.name}{'/' if entry.is_dir else ''}")
                modal.set_overall(done * 100 / len(entries), f"{done} / {len(entries)} deleted")
                self._active_task = asyncio.create_task(
                    self.rclone.delete(remote, join_path(path, entry.name), entry.is_dir)
                )
                try:
                    await self._active_task
                except asyncio.CancelledError:
                    if self._cancel_requested:
                        break
                    raise
                except RcloneError as err:
                    error = f"{entry.name}: {err}"
                    break
                finally:
                    self._active_task = None
                done += 1
        finally:
            self._active_task = None
            self._busy = False
            modal.dismiss()
        panel.load(keep_state=True)
        if error:
            self.notify(error, title="Delete failed", severity="error")
        elif self._cancel_requested:
            self.notify(f"Delete cancelled after {done} of {len(entries)}", severity="warning")
        else:
            self.notify(f"Deleted {describe_items(entries)}", timeout=3)

    # -- copy / move ----------------------------------------------------------
    def action_copy(self) -> None:
        self._prepare_transfer("copy")

    def action_move(self) -> None:
        self._prepare_transfer("move")

    def _name_preview(self, entries: List[FileEntry], limit: int = 5) -> Text:
        text = Text()
        for entry in entries[:limit]:
            text.append(f"  {entry.name}{'/' if entry.is_dir else ''}\n", style="dim")
        if len(entries) > limit:
            text.append(f"  …and {len(entries) - limit} more\n", style="dim")
        return text

    def _prepare_transfer(self, op: str) -> None:
        src, dst = self.active_panel, self.other_panel
        if not src or not dst or not self._start():
            return
        entries = src.get_selected_entries()
        if not entries:
            return
        if src.remote == dst.remote:
            src_norm = src.path.rstrip("/")
            dst_norm = dst.path.rstrip("/")
            if src_norm == dst_norm:
                self.notify("Source and destination are the same directory.", severity="warning")
                return
            for entry in entries:
                if entry.is_dir:
                    dir_norm = join_path(src.path, entry.name).rstrip("/")
                    if dst_norm == dir_norm or dst_norm.startswith(dir_norm + "/"):
                        self.notify(f"Cannot {op} {entry.name}/ into itself.", severity="warning")
                        return

        verb = "Copy" if op == "copy" else "Move"
        confirm = self.app_config.confirm_copy if op == "copy" else self.app_config.confirm_move
        conflicts = sorted({e.name for e in entries} & {e.name for e in dst.all_entries})

        def go() -> None:
            self._busy = True
            self.run_worker(self._transfer_entries(op, src, dst, entries), group="operation", exit_on_error=False)

        if not confirm and not (conflicts and self.app_config.confirm_overwrite):
            go()
            return

        size = sum(e.size for e in entries if not e.is_dir)
        body = Text.assemble((f"{verb} ", ""), (describe_items(entries), "bold"))
        if size:
            body.append(f" ({format_size(size)})")
        body.append("\n  from ")
        body.append(src.location(), style="bold")
        body.append("\n    to ")
        body.append(dst.location(), style="bold")
        body.append("\n\n")
        body.append_text(self._name_preview(entries))
        if conflicts and self.app_config.confirm_overwrite:
            body.append(f"\n{plural(len(conflicts), 'item')} already exist at the destination "
                        f"and will be overwritten/merged: ", style="yellow")
            body.append(", ".join(conflicts[:5]) + (" …" if len(conflicts) > 5 else ""), style="yellow bold")
        self.push_screen(ConfirmModal(verb, body, verb), lambda ok: go() if ok else None)

    def _request_cancel(self) -> None:
        self._cancel_requested = True
        if self._active_task and not self._active_task.done():
            self._active_task.cancel()
        if self._transfer:
            self._transfer.cancel()

    async def _transfer_entries(self, op: str, src: FileListView, dst: FileListView,
                                entries: List[FileEntry]) -> None:
        """Run copy/move: all plain files in one rclone call, then one call per directory."""
        self._cancel_requested = False
        verb, past = ("Copying", "Copied") if op == "copy" else ("Moving", "Moved")
        src_remote, src_path, dst_remote, dst_path = src.remote, src.path, dst.remote, dst.path

        files = [e for e in entries if not e.is_dir]
        dirs = [e for e in entries if e.is_dir]

        modal = ProgressModal(f"{verb} → {dst.location()}", self._request_cancel)
        await self.push_screen(modal)
        started = time.monotonic()
        total_bytes = 0
        total_files = 0
        total_errors = 0
        failure = ""
        cancelled_step: Optional[Tuple[str, Optional[FileEntry]]] = None
        cancelled_during_sizing = False
        steps: List[Tuple[str, Transfer, Optional[FileEntry], int, int]] = []
        try:
            dir_sizes: Dict[str, Tuple[int, int]] = {}
            if dirs:
                modal.set_overall(0, "Scanning…")
                for idx, d in enumerate(dirs, 1):
                    if self._cancel_requested:
                        cancelled_during_sizing = True
                        break
                    size_label = (f"Calculating size ({idx}/{len(dirs)}): {d.name}/"
                                  if len(dirs) > 1 else f"Calculating size: {d.name}/")
                    modal.set_step(size_label)
                    self._active_task = asyncio.create_task(
                        self.rclone.size(src_remote, join_path(src_path, d.name))
                    )
                    try:
                        dir_sizes[d.name] = await self._active_task
                    except asyncio.CancelledError:
                        if self._cancel_requested:
                            cancelled_during_sizing = True
                            break
                        raise
                    except RcloneError:
                        dir_sizes[d.name] = (0, 0)
                    finally:
                        self._active_task = None

            if not cancelled_during_sizing:
                started = time.monotonic()
                if files:
                    label = files[0].name if len(files) == 1 else plural(len(files), "file")
                    files_bytes = sum(max(0, f.size) for f in files)
                    steps.append((label, self.rclone.transfer(
                        op, self.rclone.spec(src_remote, src_path), self.rclone.spec(dst_remote, dst_path),
                        files=[f.name for f in files], stats_interval=self.app_config.progress_stats_interval),
                        None, len(files), files_bytes))
                for d in dirs:
                    extra = ["--create-empty-src-dirs"]
                    if op == "move":
                        extra.append("--delete-empty-src-dirs")
                    d_files, d_bytes = dir_sizes.get(d.name, (0, 0))
                    steps.append((d.name + "/", self.rclone.transfer(
                        op, self.rclone.spec(src_remote, join_path(src_path, d.name)),
                        self.rclone.spec(dst_remote, join_path(dst_path, d.name)),
                        stats_interval=self.app_config.progress_stats_interval, extra_args=extra),
                        d, d_files, d_bytes))

                for index, (label, transfer, dir_entry, step_files, step_bytes) in enumerate(steps, 1):
                    if self._cancel_requested:
                        break
                    rem_files = sum(s[3] for s in steps[index:])
                    rem_bytes = sum(s[4] for s in steps[index:])
                    expected_total_bytes = total_bytes + step_bytes + rem_bytes
                    initial_pct = (min(100, int(total_bytes * 100 / expected_total_bytes))
                                   if expected_total_bytes > 0 else 0)
                    initial_stats = (f"{format_size(total_bytes)} / {format_size(expected_total_bytes)} · Starting…"
                                     if expected_total_bytes > 0 else "Starting…")

                    prefix = f"Step {index} of {len(steps)}: " if len(steps) > 1 else ""
                    modal.set_step(f"{prefix}{label}")
                    modal.set_overall(initial_pct, initial_stats)
                    modal.clear_files()

                    base_bytes = total_bytes
                    base_files = total_files
                    base_errors = total_errors

                    def on_step_progress(
                        data: progress_parser.ProgressData,
                        cb: int = base_bytes,
                        cf: int = base_files,
                        ce: int = base_errors,
                        sb: int = step_bytes,
                        sf: int = step_files,
                        rb: int = rem_bytes,
                        rf: int = rem_files,
                    ) -> None:
                        modal.update_transfer(progress_parser.aggregate_progress(
                            data,
                            completed_bytes=cb,
                            completed_files=cf,
                            completed_errors=ce,
                            step_known_bytes=sb,
                            step_known_files=sf,
                            remaining_bytes=rb,
                            remaining_files=rf,
                        ))

                    self._transfer = transfer
                    result = await transfer.run(on_step_progress)
                    self._transfer = None
                    if result.stats:
                        total_bytes += result.stats.bytes
                        total_files += result.stats.transfers
                        total_errors += result.stats.errors
                    if result.cancelled or self._cancel_requested:
                        cancelled_step = (label, dir_entry)
                        break
                    if not result.ok:
                        failure = f"{label}: {result.error}"
                        break
                    if dir_entry is not None:
                        if not result.stats or result.stats.transfers == 0:
                            try:
                                await self.rclone.mkdir(dst_remote, join_path(dst_path, dir_entry.name))
                            except RcloneError as err:
                                failure = f"{label}: {err}"
                                break
                        if op == "move":
                            await self.rclone.rmdir_quiet(src_remote, join_path(src_path, dir_entry.name))
        finally:
            for _, transfer, _, _, _ in steps:
                transfer.cleanup()
            self._active_task = None
            self._transfer = None
            self._busy = False
            modal.dismiss()

        elapsed = time.monotonic() - started
        dst.load(keep_state=True)
        if op == "move":
            src.load(keep_state=True)

        if cancelled_during_sizing:
            self.notify(f"{verb} cancelled", severity="warning")
        elif cancelled_step is not None:
            self.notify(f"{verb} cancelled", severity="warning")
            await self._offer_partial_cleanup(dst_remote, dst_path, files, cancelled_step[1])
        elif self._cancel_requested:
            self.notify(f"{verb} cancelled", severity="warning")
        elif failure:
            self.notify(failure, title=f"{verb} failed", severity="error", timeout=10)
        else:
            if op == "copy":
                src.clear_selection()
            summary = f"{past} {describe_items(entries)}"
            if total_bytes:
                speed = total_bytes / elapsed if elapsed > 0 else 0
                summary += f" · {format_size(total_bytes)} in {progress_parser.format_duration(elapsed)}"
                if speed:
                    summary += f" ({format_speed(speed)})"
            self.notify(summary, timeout=5)

    async def _offer_partial_cleanup(self, remote: str, path: str, files: List[FileEntry],
                                     dir_entry: Optional[FileEntry]) -> None:
        """After a cancel, offer to delete rclone's leftover ``*.partial`` files."""
        if dir_entry is not None:
            partials = await self.rclone.find_partials(remote, join_path(path, dir_entry.name), recursive=True)
        else:
            found = await self.rclone.find_partials(remote, path, recursive=False)
            names = {f.name for f in files}
            partials = [p for p in found if any(p.rsplit("/", 1)[-1].startswith(n + ".") for n in names)]
        if not partials:
            return

        async def cleanup(ok: Optional[bool]) -> None:
            if not ok:
                return
            self._busy = True
            failed = 0
            try:
                for item in partials:
                    try:
                        await self.rclone.delete(remote, item, is_dir=False)
                    except RcloneError:
                        failed += 1
            finally:
                self._busy = False
            self.notify(f"Removed {len(partials) - failed} partial file(s)"
                        + (f", {failed} failed" if failed else ""), timeout=4)
            for panel in (self.left_panel, self.right_panel):
                if panel and panel.remote == remote:
                    panel.load(keep_state=True)

        body = Text(f"The cancelled transfer left {plural(len(partials), 'partial file')}. Delete them?\n\n")
        body.append_text(Text("\n".join("  " + p.rsplit("/", 1)[-1] for p in partials[:5]), style="dim"))
        self.push_screen(ConfirmModal("Clean up", body, "Delete"), cleanup)


def main(argv: Optional[List[str]] = None) -> None:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(prog="rclone-commander", description="A dual-pane TUI file manager for rclone.")
    parser.add_argument("left", nargs="?", help="remote for the left panel (default: from config, else local)")
    parser.add_argument("right", nargs="?", help="remote for the right panel")
    parser.add_argument("--debug", action="store_true", help=f"write a debug log to {os.path.join('~/.cache', 'rclone-commander', 'debug.log')}")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)

    app_config = config.load_app_config()
    log_path = setup_debug_logging(app_config.debug or args.debug)

    rclone_path = config.get_rclone_path()
    if not Rclone(rclone_path).is_available():
        sys.stderr.write(
            f"rclone-commander: cannot find the rclone executable '{rclone_path}'.\n"
            "Install rclone (https://rclone.org/install/) or point RCLONE_PATH at it, e.g.\n"
            "  export RCLONE_PATH=/usr/local/bin/rclone\n")
        sys.exit(1)

    RcloneCommander(args.left, args.right, app_config).run()
    if log_path:
        print(f"Debug log: {log_path}")


if __name__ == "__main__":
    main()
