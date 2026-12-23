import asyncio
import time

from conftest import fake_rclone, settle, wait_until
from rclone_commander import config, main
from rclone_commander.progress_parser import FileProgress, ProgressData


def names(file_list):
    return [entry.name for entry in file_list.entries]


def cell(file_list, row):
    return file_list.get_cell_at((row, 0))


def messages(app):
    return [f"{n.title} {n.message}" for n in app._notifications]


def record_frames(app, value):
    """Record value() each time the app paints."""
    frames = []
    original = app._display

    def display(screen, renderable):
        if not app._batch_count:
            frames.append(value())
        return original(screen, renderable)

    app._display = display
    return frames


# --- Crashes

def test_copy_move_delete(env):
    env.files("a.txt", "b.txt", "c.txt", "folder/inner.txt")

    async def run():
        async with env.app(confirm_copy=False, confirm_move=False, confirm_delete=False) as (app, pilot, left, right):
            left.selected_items = {"a.txt", "folder"}
            await pilot.press("f5")
            await settle(app, pilot)
            assert names(right) == ["folder", "a.txt"]
            assert (env.dst / "folder" / "inner.txt").exists()
            assert left.selected_items == set()

            left.selected_items = {"b.txt"}
            await pilot.press("f6")
            await settle(app, pilot)
            assert "b.txt" in names(right) and "b.txt" not in names(left)

            left.selected_items = {"c.txt", "folder"}
            await pilot.press("f8")
            await settle(app, pilot)
            assert names(left) == ["a.txt"]
            assert len(app.screen_stack) == 1
    asyncio.run(run())


def test_select_at_root(env):
    async def run():
        async with env.app() as (app, pilot, left, right):
            left.load(path="/")
            await settle(app, pilot)
            await pilot.press("space")
            assert left.selected_items == {left.entries[0].name}
            assert left.row_count == len(left.entries)
    asyncio.run(run())


# --- Flicker

def test_refresh_keeps_position_and_never_jumps(env):
    env.files(*(f"f{i:03}" for i in range(300)))

    async def run():
        async with env.app() as (app, pilot, left, right):
            left.move_cursor(row=150)
            await settle(app, pilot)
            left.selected_items = {"f010", "f020"}
            left._sync_rows()
            scroll = left.scroll_y
            assert scroll > 0
            frames = record_frames(app, lambda: (left.scroll_y, left.row_count > 250))

            env.files("a-new")
            (env.src / "f020").unlink()
            (env.src / "f299").unlink()
            await pilot.press("ctrl+r")
            await settle(app, pilot)

            assert names(left)[0] == "a-new" and "f299" not in names(left)
            assert left.entries[left.cursor_row - 1].name == "f149"
            assert left.selected_items == {"f010"}
            assert left.scroll_y == scroll
            assert set(frames) <= {(scroll, True)}
            assert [cell(left, i).plain for i in range(1, left.row_count)] == names(left)
            assert [i for i in range(left.row_count) if "on white" in str(cell(left, i).style)] == [12]
    asyncio.run(run())


def test_unchanged_refresh_and_selection_touch_only_changed_rows(env, monkeypatch):
    env.files("a", "b", "c")

    async def run():
        async with env.app() as (app, pilot, left, right):
            touched = []
            original = main.FileListView.update_cell_at
            monkeypatch.setattr(main.FileListView, "update_cell_at",
                                lambda self, at, *a, **k: (touched.append(at[0]), original(self, at, *a, **k))[1])
            monkeypatch.setattr(main.FileListView, "clear", lambda self: touched.append("clear"))
            await pilot.press("ctrl+r")
            await settle(app, pilot)
            assert touched == []
            left.move_cursor(row=2)
            await pilot.press("space")
            assert set(touched) == {2}
    asyncio.run(run())


def test_going_up_does_not_flash_the_top_of_the_list(env):
    env.files(*(f"d{i:03}/x" for i in range(200)))

    async def run():
        async with env.app() as (app, pilot, left, right):
            left.load(path=str(env.src / "d150"))
            await settle(app, pilot)
            frames = record_frames(app, lambda: (left.row_count, left.scroll_y))
            left.move_cursor(row=0)
            await pilot.press("enter")
            await settle(app, pilot)
            assert left.current_path == str(env.src)
            assert left.entries[left.cursor_row - 1].name == "d150"
            painted = {scroll for rows, scroll in frames if rows == 201}
            assert len(painted) == 1 and painted.pop() > 0
    asyncio.run(run())


def test_progress_rows_are_reused(env):
    def progress(*files):
        return ProgressData(overall_percentage=5, transferring_files=tuple(
            FileProgress(name, percent, "1Mi", "1Mi/s", "1s") for name, percent in files))

    async def run():
        async with env.app() as (app, pilot, left, right):
            modal = main.ProgressModal("Copying Files", 2)
            await app.push_screen(modal)
            modal.update_from_progress_data(progress(("a", 1), ("[b]", 2)), 1)
            await pilot.pause()
            rows = list(modal.query(main.FileProgressRow))
            assert [row.filename for row in rows] == ["a", "[b]"]
            assert rows[1]._name_label.region.height == 1

            # "a" finishes and "c" takes over its row, while "[b]" stays where it was
            modal.update_from_progress_data(progress(("[b]", 50), ("c", 1)), 1)
            await pilot.pause()
            assert list(modal.query(main.FileProgressRow)) == rows
            assert [row.filename for row in rows] == ["c", "[b]"]
            assert rows[1]._progress_bar.progress == 50

            modal.update_from_progress_data(progress(("[b]", 60)), 1)
            await pilot.pause()
            assert [row.display for row in rows] == [False, True]
    asyncio.run(run())


# --- Freezes

def test_slow_listing_does_not_block_and_is_superseded(env, monkeypatch):
    env.files("slow/old", "fast/new")
    fake_rclone(env, monkeypatch, 'case "$*" in *lsjson*slow) sleep 3;; esac\nexec "$RCLONE" "$@"')

    async def run():
        async with env.app() as (app, pilot, left, right):
            start = time.monotonic()
            left.load(path=str(env.src / "slow"))
            await asyncio.sleep(0.4)
            assert "loading" in str(left.border_subtitle)
            assert left.current_path == str(env.src)
            await pilot.press("space")  # Still usable
            left.load(path=str(env.src / "fast"))
            await wait_until(lambda: names(left) == ["new"])
            await settle(app, pilot)
            assert time.monotonic() - start < 2.5
            assert left.current_path == str(env.src / "fast")
            assert not left.border_subtitle
    asyncio.run(run())


def test_delete_uses_the_directory_it_was_started_in(env, monkeypatch):
    env.files("same", "other/same")
    fake_rclone(env, monkeypatch, 'case "$*" in *lsjson*other) sleep 1;; esac\nexec "$RCLONE" "$@"')

    async def run():
        async with env.app(confirm_delete=True) as (app, pilot, left, right):
            left.move_cursor(row=2)
            left.load(path=str(env.src / "other"))  # Still loading when F8 is pressed
            await pilot.press("f8")
            await wait_until(lambda: left.current_path.endswith("other"))
            await pilot.press("y")
            await settle(app, pilot)
            assert not (env.src / "same").exists()
            assert (env.src / "other" / "same").exists()
    asyncio.run(run())


def test_ui_stays_responsive_during_copy(env):
    env.files("a", "b", "c")

    async def run():
        async with env.app(confirm_copy=False) as (app, pilot, left, right):
            left.selected_items = {"a", "b", "c"}
            gaps, done = [], False

            async def heartbeat():
                last = time.monotonic()
                while not done:
                    await asyncio.sleep(0.01)
                    now = time.monotonic()
                    gaps.append(now - last)
                    last = now
            beat = asyncio.create_task(heartbeat())
            await pilot.press("f5")
            await settle(app, pilot)
            done = True
            await beat
            assert names(right) == ["a", "b", "c"]
            assert max(gaps) < 0.35
    asyncio.run(run())


def test_cancel_copy_offers_to_delete_partials(env, monkeypatch):
    env.files("a", "b")
    fake_rclone(env, monkeypatch, f'''case "$*" in *" copy "*)
  echo half > "{env.dst}/a.1234.partial"; exec sleep 30;; esac
exec "$RCLONE" "$@"''')

    async def run():
        async with env.app(confirm_copy=False) as (app, pilot, left, right):
            left.selected_items = {"a", "b"}
            await pilot.press("f5")
            await wait_until(lambda: (env.dst / "a.1234.partial").exists())
            await pilot.press("escape")
            await wait_until(lambda: isinstance(app.screen, main.ConfirmationModal))
            await pilot.pause()
            await pilot.press("y")
            await settle(app, pilot)
            assert list(env.dst.iterdir()) == []
            assert names(right) == []
            assert left.selected_items == {"a", "b"}
    asyncio.run(run())


# --- Errors and other bugs

def test_errors_are_shown(env, monkeypatch):
    env.files("a")
    fake_rclone(env, monkeypatch, '''case "$*" in
  *" copy "*|*" delete "*|*" mkdir "*) echo "2026/01/01 00:00:00 ERROR : disk [red] on fire" >&2; exit 1;; esac
exec "$RCLONE" "$@"''')

    async def run():
        async with env.app(confirm_copy=False, confirm_delete=False) as (app, pilot, left, right):
            left.move_cursor(row=1)
            await pilot.press("f5")
            await settle(app, pilot)
            await pilot.press("f8")
            await settle(app, pilot)
            await app._make_directory(main.Location(left, "local", str(env.src)), "new")
            await pilot.pause()
            assert messages(app) == [
                "Failed to copy a disk [red] on fire",
                "Failed to delete a disk [red] on fire",
                "Failed to create directory new disk [red] on fire",
            ]

            # A directory that cannot be opened leaves the panel where it was
            left.load(path="/no/such/dir")
            await settle(app, pilot)
            assert "directory not found" in messages(app)[-1]
            assert left.current_path == str(env.src) and names(left) == ["a"]
    asyncio.run(run())


def test_missing_rclone_is_reported(env, monkeypatch):
    monkeypatch.setenv("RCLONE_PATH", "/no/such/rclone")

    async def run():
        async with env.app() as (app, pilot, left, right):
            assert any("Could not run /no/such/rclone" in m for m in messages(app))
    asyncio.run(run())


def test_brackets_in_names(env):
    env.files("a[red]b.txt", "[bold]dir/x")

    async def run():
        async with env.app() as (app, pilot, left, right):
            assert cell(left, 1).plain == "[bold]dir/"
            assert cell(left, 2).plain == "a[red]b.txt"
            left.load(path=str(env.src / "[bold]dir"))
            await settle(app, pilot)
            assert "[bold]dir" in left._border_title.plain
            await app.push_screen(main.DirectorySizeModal("x[/y]", 1, 1))
            await pilot.pause()
    asyncio.run(run())


def test_swap_panels(env):
    env.files("a")
    env.files("b", where=env.dst)

    async def run():
        async with env.app() as (app, pilot, left, right):
            await pilot.press("ctrl+u")
            await settle(app, pilot)
            assert (names(left), names(right)) == (["b"], ["a"])
            assert (left.current_path, right.current_path) == (str(env.dst), str(env.src))
    asyncio.run(run())


def test_make_directory_puts_cursor_on_it(env):
    env.files("a/x", "z/x")

    async def run():
        async with env.app() as (app, pilot, left, right):
            await pilot.press("f7", "m", "enter")
            await settle(app, pilot)
            assert names(left) == ["a", "m", "z"]
            assert left.cursor_row == 2
    asyncio.run(run())


def test_select_remote(env):
    async def run():
        async with env.app(local_default_path=str(env.src)) as (app, pilot, left, right):
            env.files("a")
            left.load(path=str(env.dst))
            await settle(app, pilot)
            await pilot.press("f10")
            await pilot.pause()
            assert app.screen.remotes == ["local"]
            await pilot.press("enter")
            await settle(app, pilot)
            assert left.current_path == str(env.src)
            assert names(left) == ["a"]
    asyncio.run(run())


def test_dir_size_key(env):
    env.files("folder/x")

    async def run():
        async with env.app() as (app, pilot, left, right):
            left.move_cursor(row=1)
            await pilot.press("f3")
            await wait_until(lambda: isinstance(app.screen, main.DirectorySizeModal))
            assert app.screen.file_count == 1
    asyncio.run(run())


def test_first_run_prompt_has_no_error_noise(env):
    (env.tmp / "rclone.conf").write_text("")

    async def run():
        app = main.RcloneCommander()
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(app, pilot)
            assert isinstance(app.screen, main.LocalRemoteMissingModal)
            assert messages(app) == []
            await pilot.press("y")
            await settle(app, pilot)
            assert config.has_local_remote(app.config_path)
            assert app.left_panel.file_list._shown_location[1] == str(env.tmp / "home")
            assert "error" not in app.left_panel.file_list._border_title.plain
    asyncio.run(run())
