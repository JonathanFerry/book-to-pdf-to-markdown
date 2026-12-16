# Sourced by bin/bookcap and contrib/bin/bookcap-contrib. pick_python ROOT sets PY to a Python 3.12+ that can
# import bookcap, trying in order: $BOOKCAP_PYTHON, the repository's .venv, the active virtualenv, python3.
# The repository is put on PYTHONPATH for every choice, so the launcher works from any directory and
# `pip install -r requirements.txt` (what scripts/setup.sh does) is enough: bookcap needn't be pip-installed.
_bookcap_can_import() {
    PYTHONPATH="$1${PYTHONPATH:+:$PYTHONPATH}" "$2" -c \
        'import sys; sys.exit(1) if sys.version_info < (3, 12) else None; import bookcap.cli' >/dev/null 2>&1
}

pick_python() {
    local root=$1 c
    if [ -n "${BOOKCAP_PYTHON:-}" ]; then
        if ! _bookcap_can_import "$root" "$BOOKCAP_PYTHON"; then
            echo "bookcap: BOOKCAP_PYTHON=$BOOKCAP_PYTHON is not a Python 3.12+ that can import bookcap and its dependencies." >&2
            return 1
        fi
        PY=$BOOKCAP_PYTHON
        export PYTHONPATH="$root${PYTHONPATH:+:$PYTHONPATH}"
        return 0
    fi
    for c in "$root/.venv/bin/python" ${VIRTUAL_ENV:+"$VIRTUAL_ENV/bin/python"} python3; do
        if command -v "$c" >/dev/null 2>&1 && _bookcap_can_import "$root" "$c"; then
            PY=$c
            export PYTHONPATH="$root${PYTHONPATH:+:$PYTHONPATH}"
            return 0
        fi
    done
    {
        echo "bookcap: no Python 3.12+ that can import bookcap and its dependencies."
        if [ -x "$root/.venv/bin/python" ]; then
            echo "Tried: $root/.venv (cannot import bookcap: run scripts/setup.sh again)${VIRTUAL_ENV:+, $VIRTUAL_ENV/bin/python}, python3 on PATH."
        else
            echo "Tried: \$BOOKCAP_PYTHON (unset), $root/.venv (missing)${VIRTUAL_ENV:+, $VIRTUAL_ENV/bin/python}, python3 on PATH."
        fi
        echo "Set it up once with:  python3.12 -m venv \"$root/.venv\" && \"$root/.venv/bin/pip\" install -r \"$root/requirements.txt\""
        echo "or point BOOKCAP_PYTHON at an interpreter where bookcap's dependencies are installed."
    } >&2
    return 1
}
