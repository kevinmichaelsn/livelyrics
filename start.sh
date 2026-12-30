#!/bin/sh
# Start server.py and overlay.py together in the background, without output.
DIR=$(cd "$(dirname "$0")" && pwd -P) || exit 1
cd "$DIR" || exit 1

fail() {
    echo "$1" >&2
    command -v notify-send >/dev/null 2>&1 && notify-send "Lyrics Overlay" "$1"
    exit 1
}

# A local .venv wins over the system Python
PY="$DIR/.venv/bin/python"
[ -x "$PY" ] || PY=$(command -v python3) || fail "python3 was not found."

[ -f requirements.txt ] || fail "requirements.txt not found in $DIR"
# --dry-run --no-index only checks. The variable stops distros that lock the
# system Python (PEP 668) from refusing even that.
if ! out=$(PIP_BREAK_SYSTEM_PACKAGES=1 "$PY" -m pip install --dry-run --no-index -r requirements.txt 2>&1); then
    echo "$out" >&2
    fail "Some requirements could not be verified. Run start.sh in a terminal to see why."
fi

for f in server.py overlay.py; do
    [ -f "$f" ] || fail "$f not found in $DIR"
done
nohup "$PY" "$DIR/server.py" >/dev/null 2>&1 &
nohup "$PY" "$DIR/overlay.py" "$@" >/dev/null 2>&1 &
