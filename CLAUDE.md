# rclone-commander TUI

A dual-pane TUI file manager for rclone.

**Version:** 0.2.0
**License:** GPLv3
**Copyright:** (C) 2025 Miklos Mukka Szel <contact@miklos-szel.com>

## Requirements and features

- Support reading from rclone.conf (option to choose default remote)
- **Local filesystem access via rclone**: a `[local]` remote in rclone.conf is optional; without one, plain local paths are passed to rclone (`Rclone.spec()`)
- Copy, move, delete, make directory, rename with function key commands (F5/F6/F7/F8/F2)
- Directory navigation with arrows and Enter key
- Configurable rclone location
- For testing: `export RCLONE_CONFIG=/home/test/rclone.conf`
- Color support in terminal
- Multi-file select with Space or Insert for batch operations
- Mouse support for navigation
- Progress bars for file operations

## Navigation Features

- **Up/Down arrows**: Move cursor one item at a time
- **Left/Right arrows**: Fast scroll (1/2 screen at a time)
- **Enter key**: Navigate into directories, or go to parent with ".."
  - When exiting a directory, cursor automatically positions on that directory
- **Mouse clicks**: Click on any row to navigate (same as Enter)
- **Space/Insert**: Toggle selection with inverted colors, auto-advance cursor
- **Backspace**: Parent directory
- **/**: Type-ahead search (cursor follows while typing; Enter keeps, Esc restores)
- **Tab**: Switch between left and right panels
- **".." entry**: Always shown at top when not at root directory (for local: when not at "/")
- **Multi-select**: Select multiple files before Copy/Move/Delete operations
- **Root navigation**: Local filesystem can navigate from root "/" to browse entire system

## Selection Visual Indicator

Selected files and directories are shown with **inverted colors**:
- **Selected directories**: Black text on blue background
- **Selected files**: Black text on white background
- No marker characters that could cut off filenames
- Full filename always visible
- **Selections automatically cleared after successful copy/move operations**

## File Size Display

- **Right-aligned column**: 15-character fixed width
- **Left-aligned content**: File sizes displayed left-aligned within the column
- **Always visible**: Positioned consistently at the right edge of each pane
- **Format**: Human-readable sizes (B, KB, MB, GB, TB, PB)

## Key Bindings

### Function Keys (Primary)
- **F2**: Rename (rclone moveto)
- **F3**: Directory size (shown in the size column)
- **F5**: Copy selected files to opposite panel (with progress bar)
- **F6**: Move selected files to opposite panel (with progress bar)
- **F7**: Make new directory (cursor positions on created directory)
- **F8**: Delete selected files (with progress bar)
- **F10**: Select remote (change current panel's remote)

### Navigation Keys
- **Up/Down**: Move cursor one item
- **Left/Right**: Fast scroll (1/2 screen at a time)
- **Enter**: Open directory or navigate to parent (..)
- **Tab**: Switch between left/right panels
- **Space/Insert**: Toggle file selection
- **Ctrl+A**: Select all; **\***: Invert selection; **.**: Toggle hidden files
- **Q**: Quit application (asks first while an operation runs)

### Panel Operations
- **Ctrl+U**: Swap panels (exchange left and right panel contents)
- **Ctrl+R**: Refresh panel

## File Operations

### Parallel Transfer Support
- All selected files go to one rclone run (`--files-from-raw`), so `--transfers` applies across a selection; each selected directory is one extra run
- Progress comes from `--use-json-log --stats` JSON on rclone's stderr (`progress_parser.parse_log_line`)
- Cancel sends SIGINT (rclone removes partials itself), SIGKILL after 3 s; leftover `*.partial` files are offered for deletion
- All rclone calls are async (`asyncio.create_subprocess_exec`) and run in Textual workers; the UI never blocks


## Configuration

### App Configuration File
**Bundled Location:** `src/rclone_commander/config/rclone-commander.ini` (ships with package)
**User Override:** `~/.config/rclone-commander/rclone-commander.ini` (highest priority)

**Config layering:** built-in defaults (`config.DEFAULTS`) → package ini → user ini. The user file only needs the keys it changes.
Logs and temp files: `~/.cache/rclone-commander/` (debug log via `--debug`, `debug = true` or `RCLONE_DEBUG=1`).

## Development

- `make dev` then `make test` (pytest; `tests/test_app.py` drives the TUI with Textual's pilot against real rclone in temp dirs)
- Entry point: `rclone-commander [left_remote] [right_remote] [--debug] [--version]`


## Features Implemented


✅ Dual-pane file browser with rclone integration
✅ Local and remote filesystem support (unified through rclone)
✅ Directory navigation with cursor memory
✅ Multi-file selection with visual feedback (inverted colors)
✅ Copy/Move/Delete with real-time progress tracking
✅ **Parallel file transfers** (up to 6 files simultaneously)
✅ **Global and per-file progress** display (bytes, speed, ETA)
✅ Make directory with auto-cursor positioning
✅ Remote switching (F10)
✅ Panel swapping (Ctrl+U)
✅ Focus tracking with visual indicators
✅ Mouse support for navigation
✅ Fast scrolling (left/right arrows = 1/2 screen)
✅ Debug logging with full command visibility
✅ Configuration file support (INI format)
✅ **Partial file cleanup** after cancelled operations
✅ **File sizes displayed** in 15-char right column, left-aligned
✅ Automatic panel refresh after operations
✅ Footer with key binding hints
✅ **Selections cleared after successful copy/move**
✅ **Full filesystem browsing from root** (/) for local remote
✅ **Configurable local starting path** (home, root, or custom)
✅ **Config bundled with package** (no manual setup needed)
✅ **User config override** via ~/.config/rclone-commander/
✅ **GPLv3 licensed** with proper headers in all source files
✅ **Build automation** with Makefile and venv support

## Recent Changes (v0.2.0)

### Version 0.2.0
- Async rclone I/O, batched parallel transfers, JSON progress parsing (no log-file tailing, no pipe deadlock)
- Fixes: Rich markup in file names, selection rows at `/`, silent errors, one-keystroke search, Ctrl+I/Tab clash (now F3), empty dir trees after cross-remote moves, config layering, files written to CWD
- New: rename, Backspace, select all/invert, hidden toggle, panel footers, richer confirmations, transfer summaries, CLI remotes
- Python 3.9+, Textual 1.0+

### Version 0.1.3
- Version bump to 0.1.3

### Version 0.1.2
- Add Makefile for build automation with venv support
- Enhance .gitignore with comprehensive build artifact coverage
- All build commands use isolated virtual environment

### Version 0.1.1
- Restructure config to be bundled with package
- Config search priority: user config → package config → legacy
- Change license from MIT to GPLv3
- Add GPLv3 headers to all source files
- Add configurable `local_default_path` option
- Clear selections after successful copy/move operations
- Improve file size column (15-char width, left-aligned)
- Enable full filesystem browsing from root (/) for local remote
- Proper root directory handling (hide ".." at "/")
- Update all offset calculations for root navigation
- Config ships with pip install (no manual setup needed)
