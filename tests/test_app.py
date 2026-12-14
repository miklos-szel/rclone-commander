"""End-to-end tests: drive the TUI with Textual's pilot against real rclone on temp dirs."""
import dataclasses

import pytest

from rclone_commander import config
from rclone_commander.main import ConfirmModal, InputModal, RcloneCommander

from conftest import requires_rclone

pytestmark = [requires_rclone, pytest.mark.asyncio]


@pytest.fixture
def tree(tmp_path):
    left = tmp_path / "L"
    right = tmp_path / "R"
    (left / "dir1" / "sub").mkdir(parents=True)
    right.mkdir()
    (left / "dir1" / "sub" / "c.txt").write_text("c")
    (left / "[weird] name.txt").write_text("weird")
    (left / "b.txt").write_text("bb")
    (left / ".hidden").write_text("h")
    return left, right


def make_app(left_dir, right_remote="local", **overrides) -> RcloneCommander:
    cfg = dataclasses.replace(config.load_app_config(paths=[]), local_default_path=str(left_dir), **overrides)
    return RcloneCommander("local", right_remote, cfg)


async def settle(pilot, app, seconds=0.2):
    """Wait for listings / operations to finish."""
    for _ in range(100):
        await pilot.pause(0.05)
        if not app._busy and not any(w.is_running for w in app.workers):
            break
    await pilot.pause(seconds)


async def open_right(pilot, app, path):
    app.right_panel.load(str(path))
    await settle(pilot, app)


def names(panel):
    return [e.name for e in panel.entries]


async def select(pilot, panel, *wanted):
    for name in wanted:
        panel.move_cursor(row=panel.row_of(name))
        panel.toggle_at_cursor()
    await pilot.pause()


async def test_listing_order_and_markup_safe_names(tree):
    left, _ = tree
    app = make_app(left)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        assert names(app.left_panel) == ["dir1", ".hidden", "[weird] name.txt", "b.txt"]
        assert app.left_panel.has_parent
        assert "1 dir, 3 files" in str(app.left_panel.border_subtitle)


async def test_navigation_and_parent_focus(tree):
    left, _ = tree
    app = make_app(left)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        panel = app.left_panel
        panel.move_cursor(row=panel.row_of("dir1"))
        await pilot.press("enter")
        await settle(pilot, app)
        assert panel.path.endswith("/dir1")
        assert names(panel) == ["sub"]
        await pilot.press("backspace")
        await settle(pilot, app)
        assert panel.path == str(left)
        assert panel.current_entry.name == "dir1"


async def test_copy_batch_clears_selection(tree):
    left, right = tree
    app = make_app(left, confirm_copy=False)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        await open_right(pilot, app, right)
        await select(pilot, app.left_panel, "dir1", "[weird] name.txt", "b.txt")
        assert "3 selected" in str(app.left_panel.border_subtitle)
        await pilot.press("f5")
        await settle(pilot, app)
        assert (right / "b.txt").read_text() == "bb"
        assert (right / "[weird] name.txt").exists()
        assert (right / "dir1" / "sub" / "c.txt").exists()
        assert app.left_panel.selected == set()
        assert set(names(app.right_panel)) == {"dir1", "[weird] name.txt", "b.txt"}


async def test_move_with_confirmation(tree):
    left, right = tree
    app = make_app(left)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        await open_right(pilot, app, right)
        await select(pilot, app.left_panel, "dir1", "b.txt")
        await pilot.press("f6")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmModal)
        await pilot.press("y")
        await settle(pilot, app)
        assert not (left / "dir1").exists()      # no empty skeleton left behind
        assert not (left / "b.txt").exists()
        assert (right / "dir1" / "sub" / "c.txt").exists()
        assert (right / "b.txt").exists()


async def test_delete_defaults_to_cancel(tree):
    left, _ = tree
    app = make_app(left)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        panel = app.left_panel
        panel.move_cursor(row=panel.row_of("b.txt"))
        await pilot.press("f8")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmModal)
        await pilot.press("enter")  # focused button is Cancel
        await settle(pilot, app)
        assert (left / "b.txt").exists()

        await pilot.press("f8")
        await pilot.pause()
        await pilot.press("y")
        await settle(pilot, app)
        assert not (left / "b.txt").exists()
        assert "b.txt" not in names(panel)


async def test_mkdir_and_rename(tree):
    left, _ = tree
    app = make_app(left)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        panel = app.left_panel
        await pilot.press("f7")
        await pilot.pause()
        assert isinstance(app.screen, InputModal)
        await pilot.press(*"newdir", "enter")
        await settle(pilot, app)
        assert (left / "newdir").is_dir()
        assert panel.current_entry.name == "newdir"

        panel.move_cursor(row=panel.row_of("b.txt"))
        await pilot.press("f2")
        await pilot.pause()
        await pilot.press(*"renamed.txt", "enter")  # prefilled name is selected, typing replaces it
        await settle(pilot, app)
        assert (left / "renamed.txt").read_text() == "bb"
        assert panel.current_entry.name == "renamed.txt"


async def test_quick_search_live_and_escape(tree):
    left, _ = tree
    app = make_app(left)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        panel = app.left_panel
        await pilot.press("slash", "b")
        await pilot.pause()
        assert panel.current_entry.name == "b.txt"      # moves while typing
        await pilot.press("escape")
        await pilot.pause()
        assert panel.cursor_row == 0                     # Esc restores
        await pilot.press("slash", *"weird", "enter")
        await pilot.pause()
        assert panel.current_entry.name == "[weird] name.txt"  # substring fallback


async def test_select_all_invert_hidden(tree):
    left, _ = tree
    app = make_app(left)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        panel = app.left_panel
        await pilot.press("ctrl+a")
        assert len(panel.selected) == 4
        await pilot.press("asterisk")
        assert panel.selected == set()
        await pilot.press("full_stop")
        await pilot.pause()
        assert ".hidden" not in names(panel)
        assert "1 hidden" in str(panel.border_subtitle)


async def test_selection_at_filesystem_root(tree):
    left, _ = tree
    app = make_app(left)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        panel = app.left_panel
        panel.load("/")
        await settle(pilot, app)
        assert not panel.has_parent
        panel.move_cursor(row=0)
        await pilot.press("space")
        first = panel.entries[0].name
        assert panel.selected == {first}
        assert panel.get_row_at(0)[0].plain.rstrip("/") == first


async def test_missing_directory_shows_error(tree):
    left, _ = tree
    app = make_app(left)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        panel = app.left_panel
        panel.load(str(left / "does-not-exist"))
        await settle(pilot, app)
        assert panel.path == str(left)          # navigation failed: stay where we were
        assert "b.txt" in names(panel)


async def test_same_directory_copy_is_refused(tree):
    left, _ = tree
    app = make_app(left, confirm_copy=False)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        await open_right(pilot, app, left)
        await pilot.press("f5")
        await settle(pilot, app)
        assert not app._busy
        assert sorted(p.name for p in left.iterdir()) == [".hidden", "[weird] name.txt", "b.txt", "dir1"]


async def test_remote_picker(tree, isolated_env):
    left, right = tree
    (right / "on-remote.txt").write_text("x")
    (isolated_env / "rclone.conf").write_text(f"[myalias]\ntype = alias\nremote = {right}\n")
    app = make_app(left, right_remote=None)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        assert app.right_panel.remote == "myalias"  # first configured remote by default
        assert names(app.right_panel) == ["on-remote.txt"]
        assert not app.rclone.local_configured      # no [local]: plain paths are used
        await pilot.press("f10")
        await pilot.pause()
        await pilot.press("down", "enter")           # local -> myalias
        await settle(pilot, app)
        assert app.left_panel.remote == "myalias"
        assert app.left_panel.border_title == "myalias:/"
        assert not app.left_panel.has_parent


async def test_mkdir_strips_leading_slash(tree):
    left, _ = tree
    app = make_app(left)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        await pilot.press("f7")
        await pilot.pause()
        await pilot.press("/", "enter")
        await settle(pilot, app)

        await pilot.press("f7")
        await pilot.pause()
        await pilot.press(*"/nested", "enter")
        await settle(pilot, app)
        assert (left / "nested").is_dir()
        assert app.left_panel.current_entry.name == "nested"


async def test_same_directory_copy_with_trailing_slash_is_refused(tree):
    left, _ = tree
    app = make_app(left, confirm_copy=False)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        await open_right(pilot, app, str(left) + "/")
        await pilot.press("f5")
        await settle(pilot, app)
        assert not app._busy
        assert sorted(p.name for p in left.iterdir()) == [".hidden", "[weird] name.txt", "b.txt", "dir1"]


async def test_swap_panels_and_dir_size(tree):
    left, right = tree
    app = make_app(left)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        await open_right(pilot, app, right)
        panel = app.left_panel
        panel.move_cursor(row=panel.row_of("dir1"))
        await pilot.press("f3")
        await settle(pilot, app)
        assert panel.get_row_at(panel.row_of("dir1"))[1].plain == "1 B"

        await pilot.press("ctrl+u")
        await settle(pilot, app)
        assert app.left_panel.path == str(right)
        assert app.right_panel.path == str(left)
        assert app.active_panel is app.right_panel


async def test_copy_dirs_measures_actual_size_for_progress(tree, monkeypatch):
    left, right = tree
    (left / "dir2").mkdir()
    (left / "dir2" / "d.bin").write_bytes(b"z" * 2048)

    app = make_app(left, confirm_copy=False)
    size_calls = []
    orig_size = app.rclone.size

    async def tracked_size(remote, path):
        res = await orig_size(remote, path)
        size_calls.append((path, res))
        return res

    monkeypatch.setattr(app.rclone, "size", tracked_size)

    overall_updates = []
    from rclone_commander.main import ProgressModal
    orig_set_overall = ProgressModal.set_overall

    def tracked_set_overall(self, percentage, stats):
        overall_updates.append((percentage, stats))
        return orig_set_overall(self, percentage, stats)

    monkeypatch.setattr(ProgressModal, "set_overall", tracked_set_overall)

    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        await open_right(pilot, app, right)
        await select(pilot, app.left_panel, "dir1", "dir2", "b.txt")
        await pilot.press("f5")
        await settle(pilot, app)

        assert (right / "dir1" / "sub" / "c.txt").read_text() == "c"
        assert (right / "dir2" / "d.bin").read_bytes() == b"z" * 2048
        assert (right / "b.txt").read_text() == "bb"
        # Both directories were measured via rclone.size before/for progress
        assert len(size_calls) == 2
        measured_bytes = {res[1] for _, res in size_calls}
        assert measured_bytes == {1, 2048}
        # Total size across b.txt (2 B) + dir1 (1 B) + dir2 (2048 B) = 2051 B -> 2.0 KB
        assert any("2.0 KB" in stats for _, stats in overall_updates)


async def test_move_and_copy_empty_directory_preserves_it(tree):
    left, right = tree
    (left / "empty_copy").mkdir()
    (left / "empty_move").mkdir()
    app = make_app(left, confirm_copy=False, confirm_move=False)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        await open_right(pilot, app, right)

        await select(pilot, app.left_panel, "empty_copy")
        await pilot.press("f5")
        await settle(pilot, app)
        assert (left / "empty_copy").is_dir()
        assert (right / "empty_copy").is_dir()

        await select(pilot, app.left_panel, "empty_move")
        await pilot.press("f6")
        await settle(pilot, app)
        assert not (left / "empty_move").exists()
        assert (right / "empty_move").is_dir()


async def test_copy_directory_into_itself_is_refused(tree):
    left, _ = tree
    app = make_app(left, confirm_copy=False)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        await open_right(pilot, app, left / "dir1" / "sub")
        await select(pilot, app.left_panel, "dir1")
        await pilot.press("f5")
        await settle(pilot, app)
        assert not app._busy
        assert not (left / "dir1" / "sub" / "dir1").exists()


async def test_rename_rejects_dot_and_dotdot(tree):
    left, _ = tree
    app = make_app(left)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        panel = app.left_panel
        panel.move_cursor(row=panel.row_of("b.txt"))
        await pilot.press("f2")
        await pilot.pause()
        await pilot.press(".", ".", "enter")
        await settle(pilot, app)
        assert (left / "b.txt").exists()


async def test_q_in_confirm_modal_cancels_without_quitting(tree):
    left, _ = tree
    app = make_app(left)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        panel = app.left_panel
        panel.move_cursor(row=panel.row_of("b.txt"))
        await pilot.press("f8")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmModal)
        await pilot.press("q")
        await pilot.pause()
        assert app.is_running
        assert not isinstance(app.screen, ConfirmModal)
        assert (left / "b.txt").exists()


async def test_duplicate_filenames_do_not_crash_listing(tree, monkeypatch):
    left, _ = tree
    from rclone_commander.rclone_wrapper import FileEntry
    app = make_app(left)

    async def dup_list(remote, path):
        return [FileEntry("dup.txt", 10, False), FileEntry("dup.txt", 20, False)]

    monkeypatch.setattr(app.rclone, "list_directory", dup_list)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        assert len(app.left_panel.entries) == 2
        app.left_panel.move_cursor(row=app.left_panel.offset)
        await pilot.press("space")
        assert app.left_panel.selected == {"dup.txt"}


async def test_cancel_delete_cancels_active_delete_task(tree, monkeypatch):
    import asyncio
    left, _ = tree
    app = make_app(left, confirm_delete=False)
    started = asyncio.Event()
    was_cancelled = False

    async def slow_delete(remote, path, is_dir):
        nonlocal was_cancelled
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            was_cancelled = True
            raise

    monkeypatch.setattr(app.rclone, "delete", slow_delete)
    async with app.run_test(size=(120, 30)) as pilot:
        await settle(pilot, app)
        panel = app.left_panel
        panel.move_cursor(row=panel.row_of("b.txt"))
        await pilot.press("f8")
        await asyncio.wait_for(started.wait(), timeout=2.0)
        await pilot.press("escape")
        await settle(pilot, app)
        assert was_cancelled
        assert not app._busy
