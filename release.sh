#!/usr/bin/env bash
# Build, verify, and publish rclone-commander to PyPI (or TestPyPI with --test).
# Usage:
#   ./release.sh [--test] [--skip-tests] [version]
#
# Examples:
#   ./release.sh              # Release the current version in pyproject.toml
#   ./release.sh 0.2.1        # Bump version to 0.2.1, test, build, upload, tag & push
#   ./release.sh --test       # Build and upload current version to TestPyPI

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

VENV_DIR="venv"
VENV_PYTHON="$VENV_DIR/bin/python3"
VENV_PIP="$VENV_DIR/bin/pip3"

TEST_PYPI=false
SKIP_TESTS=false
NEW_VERSION=""

usage() {
    sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
    exit "${1:-0}"
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --test)
            TEST_PYPI=true
            shift
            ;;
        --skip-tests)
            SKIP_TESTS=true
            shift
            ;;
        -h|--help)
            usage 0
            ;;
        -*)
            echo "Unknown option: $1" >&2
            usage 1
            ;;
        *)
            if [[ -n "$NEW_VERSION" ]]; then
                echo "Unexpected argument: $1" >&2
                usage 1
            fi
            NEW_VERSION="$1"
            shift
            ;;
    esac
done

# 1. Require a clean git working tree before starting
if [[ -n "$(git status --porcelain)" ]]; then
    echo "Error: working tree is not clean. Commit or stash changes first." >&2
    exit 1
fi

# 2. Ensure venv and release tools exist
if [[ ! -d "$VENV_DIR" ]]; then
    echo "Creating virtual environment..."
    python3 -m venv "$VENV_DIR"
fi

if ! "$VENV_PYTHON" -c "import build, twine" 2>/dev/null; then
    echo "Installing build and twine..."
    "$VENV_PIP" install -q --upgrade pip build twine
fi

# 3. Optionally bump version in pyproject.toml and __init__.py
if [[ -n "$NEW_VERSION" ]]; then
    if [[ ! "$NEW_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+([a-zA-Z0-9.-]*)?$ ]]; then
        echo "Error: '$NEW_VERSION' does not look like a valid version (e.g. 0.2.1)." >&2
        exit 1
    fi
    "$VENV_PYTHON" - "$NEW_VERSION" <<'PY'
import pathlib, re, sys

ver = sys.argv[1]

pyproject = pathlib.Path("pyproject.toml")
text = pyproject.read_text(encoding="utf-8")
updated, n = re.subn(r'(?m)^version\s*=\s*"[^"]+"', f'version = "{ver}"', text, count=1)
assert n == 1, "Could not update version in pyproject.toml"
pyproject.write_text(updated, encoding="utf-8")

init_py = pathlib.Path("src/rclone_commander/__init__.py")
text = init_py.read_text(encoding="utf-8")
updated, n = re.subn(r'(?m)^__version__\s*=\s*"[^"]+"', f'__version__ = "{ver}"', text, count=1)
assert n == 1, "Could not update __version__ in __init__.py"
init_py.write_text(updated, encoding="utf-8")
PY
    echo "Updated version to $NEW_VERSION"
fi

# 4. Verify pyproject.toml and __init__.py versions match
PYPROJECT_VERSION=$("$VENV_PYTHON" -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')
INIT_VERSION=$("$VENV_PYTHON" -c 'import re; print(re.search(r"__version__\s*=\s*\"([^\"]+)\"", open("src/rclone_commander/__init__.py").read()).group(1))')

if [[ "$PYPROJECT_VERSION" != "$INIT_VERSION" ]]; then
    echo "Error: version mismatch: pyproject.toml=$PYPROJECT_VERSION vs __init__.py=$INIT_VERSION" >&2
    exit 1
fi
VERSION="$PYPROJECT_VERSION"
echo "Preparing release for rclone-commander $VERSION"

# 5. Run test suite
if [[ "$SKIP_TESTS" == false ]]; then
    echo "Running tests..."
    "$VENV_PYTHON" -m pytest tests/ -v
fi

# 6. Clean and build distributions
echo "Cleaning old build artifacts..."
rm -rf build/ dist/ src/*.egg-info

echo "Building sdist and wheel..."
"$VENV_PYTHON" -m build

echo "Checking distributions with twine..."
"$VENV_PYTHON" -m twine check dist/*

# 7. Upload to PyPI / TestPyPI
REPO_LABEL="PyPI"
TWINE_ARGS=()
if [[ "$TEST_PYPI" == true ]]; then
    REPO_LABEL="TestPyPI"
    TWINE_ARGS+=(--repository testpypi)
fi

read -r -p "Upload rclone-commander $VERSION to $REPO_LABEL? [y/N] " REPLY
if [[ ! "$REPLY" =~ ^[Yy]$ ]]; then
    echo "Upload aborted."
    exit 0
fi

"$VENV_PYTHON" -m twine upload "${TWINE_ARGS[@]}" dist/*

# 8. Commit version bump (if any), tag, and push for real PyPI releases
if [[ "$TEST_PYPI" == false ]]; then
    if [[ -n "$(git status --porcelain)" ]]; then
        git add pyproject.toml src/rclone_commander/__init__.py
        git commit -m "Release v$VERSION"
    fi
    if ! git rev-parse "v$VERSION" >/dev/null 2>&1; then
        git tag -a "v$VERSION" -m "Release v$VERSION"
    fi
    BRANCH="$(git rev-parse --abbrev-ref HEAD)"
    git push origin "$BRANCH"
    git push origin "v$VERSION"
    echo "Released v$VERSION to PyPI and pushed tag to origin!"
else
    echo "Uploaded $VERSION to TestPyPI."
fi
