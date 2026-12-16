# Sourced by bin/bookcap and contrib/bin/bookcap-contrib. pick_python ROOT sets PY to a Python 3.12+ that can
# import bookcap, trying in order: $BOOKCAP_PYTHON, the repository's .venv, the active virtualenv, python3.
# A fallback interpreter gets the repository on PYTHONPATH, so `pip install -r requirements.txt` is enough.
pick_python() {
    local root=$1 c
    if [ -n "${BOOKCAP_PYTHON:-}" ]; then
        PY=$BOOKCAP_PYTHON
        return 0
    fi
    if [ -x "$root/.venv/bin/python" ]; then
        PY="$root/.venv/bin/python"
        return 0
    fi
    for c in ${VIRTUAL_ENV:+"$VIRTUAL_ENV/bin/python"} python3; do
        if command -v "$c" >/dev/null 2>&1 &&
            PYTHONPATH="$root${PYTHONPATH:+:$PYTHONPATH}" "$c" -c \
                'import sys; sys.exit(1) if sys.version_info < (3, 12) else None; import bookcap.cli' >/dev/null 2>&1; then
            PY=$c
            export PYTHONPATH="$root${PYTHONPATH:+:$PYTHONPATH}"
            return 0
        fi
    done
    {
        echo "bookcap: no Python 3.12+ that can import bookcap and its dependencies."
        echo "Tried: \$BOOKCAP_PYTHON (unset), $root/.venv (missing)${VIRTUAL_ENV:+, $VIRTUAL_ENV/bin/python}, python3 on PATH."
        echo "Set it up once with:  python3.12 -m venv \"$root/.venv\" && \"$root/.venv/bin/pip\" install -e \"$root\""
        echo "or point BOOKCAP_PYTHON at an interpreter where bookcap is installed."
    } >&2
    return 1
}
