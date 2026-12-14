#!/bin/bash
# book-to-pdf-to-markdown setup: virtualenv, Python packages, native helper, git hooks, workspace.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
[[ "$(uname)" == "Darwin" ]] || { echo "macOS is required"; exit 1; }
for t in swiftc pdftotext pdftoppm pdfinfo pdffonts qpdf; do
  command -v "$t" >/dev/null || { echo "missing $t  (xcode-select --install; brew install poppler qpdf)"; exit 1; }
done
PY="${PYTHON:-python3}"
"$PY" -c 'import sys; assert sys.version_info >= (3, 11), "Python 3.11+ required"'
[[ -d .venv ]] || "$PY" -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
.venv/bin/python -c "from bookcap import native; print('native helper:', native.ensure_built())"
git config core.hooksPath .githooks
mkdir -p "${BOOKCAP_HOME:-$ROOT/../workspace}/leakguard"
echo "setup complete. Next: bin/bookcap doctor"
echo "Optional: python3 -I tools/check_no_content.py --build-fingerprints   (book-text leak detection)"
