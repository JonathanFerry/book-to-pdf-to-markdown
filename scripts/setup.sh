#!/bin/bash
# book-to-pdf-to-markdown setup: virtualenv, Python packages, native helper, git hooks, workspace.
# --dev also installs the test and lint tools (requirements-dev.txt: ruff, mypy, coverage).
set -euo pipefail
DEV=0
[[ "${1:-}" == "--dev" ]] && DEV=1
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
[[ "$(uname)" == "Darwin" ]] || { echo "macOS is required"; exit 1; }
for t in swiftc pdftotext pdftoppm pdfinfo pdffonts qpdf; do
  command -v "$t" >/dev/null || { echo "missing $t  (xcode-select --install; brew install poppler qpdf)"; exit 1; }
done
PY="${PYTHON:-python3}"
# Python 3.12+ (the pinned NumPy needs it; CI runs 3.12 on Linux and 3.13 on macOS).
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' \
  || { echo "Python 3.12+ required; $PY is $("$PY" -V 2>&1). Set PYTHON=/path/to/python3.12 (or newer) and run again."; exit 1; }
if [[ -d .venv ]]; then
  .venv/bin/python -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null \
    || { echo "the existing .venv is not Python 3.12+ ($(.venv/bin/python -V 2>&1 || echo unusable)). It was left as it is:"
         echo "move it aside yourself (mv .venv .venv.old) and run this script again."; exit 1; }
else
  "$PY" -m venv .venv
fi
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
if [[ "$DEV" == 1 ]]; then .venv/bin/pip install -q -r requirements-dev.txt; fi
.venv/bin/python -c "from bookcap import native; print('native helper:', native.ensure_built())"
# Leak-guard hooks. A hooks path you set yourself is kept: say so and stop rather than replace it.
HOOKS="$(git config --get core.hooksPath || true)"
if [[ -n "$HOOKS" && "$HOOKS" != ".githooks" && "$HOOKS" != "$ROOT/.githooks" ]]; then
  echo "core.hooksPath is already set to '$HOOKS'. The leak guard's hooks are in .githooks/."
  echo "Call them from your hooks (pre-commit, commit-msg, pre-push), or run: git config core.hooksPath .githooks"
  exit 1
fi
git config core.hooksPath .githooks
# The workspace holds book data: it must be outside this repository (bookcap.config.workspace_root).
WS="$(.venv/bin/python -c 'from bookcap.config import workspace_root; print(workspace_root())')" || exit 1
mkdir -p "$WS/leakguard"
echo "setup complete. Next: bin/bookcap doctor"
echo "Optional: python3 -I tools/check_no_content.py --build-fingerprints   (book-text leak detection)"
