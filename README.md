# rclone-commander

<p align="center">
  <img src="docs/img/rclone_commander_1.png" alt="rclone-commander screenshot" />
</p>

A dual-pane TUI (Text User Interface) file manager for rclone.

## Features

- **Dual-pane interface** – browse two locations (local or any rclone remote) side by side
- **Parallel transfers** – all selected files go to rclone in one batch, so `--transfers N` really runs N at once
- **Live progress** – overall and per-file progress bars with size, speed and ETA; cancel any time with Esc
- **Multi-select** – Space/Insert, Shift+Up/Down, select all, invert selection
- **File operations** – copy (F5), move (F6), rename (F2), make directory (F7), delete (F8), directory size (F3)
- **Never blocks** – listings and operations run in the background; slow remotes show a spinner
- **Clear feedback** – errors from rclone are shown as notifications; panel footers show item counts and selection size
- **Type-ahead search** – `/` jumps to matching names as you type
- **Mouse support**, hidden-file toggle, panel swap, configurable keys

## Installation

Prerequisite: [rclone](https://rclone.org/install/) installed and configured (`rclone config`).

```bash
pipx install rclone-commander         # recommended
# or
pip install --user rclone-commander
```

From a source checkout:

```bash
make install      # creates ./venv and installs into it
make dev          # editable install + test tools
```

### Adding rclone-commander to your PATH

If your shell says `rclone-commander: command not found` after installing, the directory pip
put the script in isn't on your `PATH`. Add it to `~/.bash_profile` (bash; use `~/.zshrc` for
zsh) and open a new terminal or `source` the file:

| Installed with | Add this line to `~/.bash_profile` |
|---|---|
| `pipx install` | run `pipx ensurepath` once, or `export PATH="$HOME/.local/bin:$PATH"` |
| `pip install --user` (Linux) | `export PATH="$HOME/.local/bin:$PATH"` |
| `pip install --user` (macOS) | `export PATH="$(python3 -m site --user-base)/bin:$PATH"` |
| `make install` / venv | `export PATH="/path/to/rclone-commander/venv/bin:$PATH"` |

For example, for a `pip install --user` on macOS:

```bash
echo 'export PATH="$(python3 -m site --user-base)/bin:$PATH"' >> ~/.bash_profile
source ~/.bash_profile
```

`make path` prints the exact line for a source checkout. To find where pip put the script,
run `python3 -m pip show -f rclone-commander | grep bin/`.

## Usage

```bash
rclone-commander                 # left: local, right: first remote (or config defaults)
rclone-commander local gdrive    # choose the left and right remotes
rclone-commander --debug         # write ~/.cache/rclone-commander/debug.log
```

## Key bindings

| Key | Action |
|---|---|
| Up/Down | Move cursor |
| Left/Right | Scroll half a screen |
| Home/End, PgUp/PgDn | Jump |
| Enter / click | Open directory (or `..`) |
| Backspace | Parent directory (cursor lands on the directory you left) |
| Tab | Switch panel |
| Space / Insert | Toggle selection and move down |
| Shift+Up / Shift+Down | Toggle selection and move |
| Ctrl+A | Select all |
| `*` | Invert selection |
| `.` | Show/hide hidden files |
| `/` | Type-ahead search (Enter keeps, Esc returns) |
| F2 | Rename |
| F3 | Directory size (shown in the size column) |
| F5 | Copy to the other panel |
| F6 | Move to the other panel |
| F7 | Make directory |
| F8 / Delete | Delete (confirmation defaults to Cancel) |
| F10 | Choose remote for this panel |
| Ctrl+U | Swap panels |
| Ctrl+R | Refresh panel |
| Esc | Cancel a running operation |
| Q | Quit (asks first if an operation is running) |

With nothing selected, operations apply to the item under the cursor. Selections are cleared
after a successful copy or move. Selected directories are shown black on blue, selected files
black on white.

## Configuration

The bundled defaults live in the package (`rclone_commander/config/rclone-commander.ini`).
Put only the settings you want to change into
`~/.config/rclone-commander/rclone-commander.ini`; they are applied on top of the defaults.

```ini
[General]
default_left_remote =          # empty = local
default_right_remote =         # empty = first remote from rclone.conf
local_default_path =           # empty = home directory, / = filesystem root
extra_rclone_flags = --transfers 6 --checkers 6
debug = false

[Display]
show_hidden = true

[Behavior]
confirm_copy = true
confirm_move = true
confirm_delete = true
confirm_overwrite = true       # warn when names already exist at the destination
progress_stats_interval = 1s

[KeyBindings]                  # Textual key names, comma-separated alternatives
quit = q
switch_panel = tab
swap_panels = ctrl+u
rename = f2
show_dir_size = f3
copy = f5
move = f6
make_directory = f7
delete = f8,delete
select_remote = f10
refresh_panel = ctrl+r
quick_search = slash
parent_directory = backspace
select_all = ctrl+a
invert_selection = asterisk
toggle_hidden = full_stop
```

### rclone configuration

Remotes come from `rclone listremotes`, so rclone's own config lookup applies (including
encrypted configs and `RCLONE_CONFIG_*` environment remotes). A `[local]` remote is **optional**:
without one, local paths are passed to rclone directly. If you define one (e.g. with
`links = true`), it is used.

## Environment variables

- `RCLONE_CONFIG` – rclone configuration file
- `RCLONE_PATH` – rclone executable (default: `rclone` from `PATH`)
- `RCLONE_DEBUG=1` – enable the debug log

## Development

```bash
make dev
make test         # pytest; the UI tests drive the app against real rclone in temp dirs
```

## License

GNU General Public License v3.0 – see [LICENSE](LICENSE).

## Changelog

### Version 0.2.0
- Listings, deletes, mkdir, rename and size calculations run in the background; the UI never freezes on slow remotes
- Selected files are transferred in a single rclone run (`--files-from-raw`), so parallel transfers apply across a selection
- Progress comes from rclone's JSON stats on stderr instead of tailing log files; fixes a possible hang when rclone wrote a lot of output
- Errors are shown (previously all status messages were silently dropped; failed listings looked like empty directories)
- Fix crashes/garbled display for file names containing `[` (Rich markup)
- Fix selection highlighting at the local filesystem root `/`
- Fix quick search closing after the first character; it now follows as you type
- Fix moved directories leaving an empty directory tree behind on cross-remote moves
- `F3` for directory size (`Ctrl+I` is indistinguishable from Tab in terminals; old configs are migrated)
- New: rename (F2), Backspace for parent, select all / invert, hidden-file toggle, panel footers with counts and selection size, destination and overwrite warning in confirmations, transfer summary, partial-file cleanup with a single listing
- Quitting during an operation asks first and stops rclone
- User config is layered on top of the bundled defaults instead of replacing them; rclone.conf is no longer parsed or rewritten by the app
- Logs and temporary files go to `~/.cache/rclone-commander/`, not the current directory
- Command-line remotes (`rclone-commander left right`), `--debug`, `--version`
- Requires Python 3.9+

### Version 0.1.3 (2025-11-24)
- Rename app_config.ini to rclone-commander.ini
- Offer to add the [local] section to the rclone.conf upon the first run

### Version 0.1.2
- Add Makefile for build automation with venv support

### Version 0.1.1
- Config bundled with the package, GPLv3 license, `local_default_path`, root browsing

### Version 0.1.0
- Initial release

## Credits

Built with:
- [Textual](https://github.com/Textualize/textual) - Modern TUI framework
- [rclone](https://rclone.org/) - Cloud storage sync tool
