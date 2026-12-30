#!/bin/sh
# Set up a local Python environment (.venv), install requirements, and open setup_wizard.py.
DIR=$(cd "$(dirname "$0")" && pwd -P) || exit 1
cd "$DIR" || exit 1

fail() { echo "$1" >&2; exit 1; }

python_ok() {
    command -v python3 >/dev/null 2>&1 &&
        python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'
}

# Ask first, then install Python and venv support with the distro's manager
install_python() {
    printf 'Install Python with your package manager (uses sudo)? [y/N] '
    read -r answer
    case $answer in [Yy]*) ;; *) return 1 ;; esac
    if command -v apt-get >/dev/null 2>&1; then
        sudo apt-get update; sudo apt-get install -y python3 python3-venv python3-pip
    elif command -v dnf >/dev/null 2>&1; then
        sudo dnf install -y python3 python3-pip
    elif command -v pacman >/dev/null 2>&1; then
        sudo pacman -S --needed python python-pip
    elif command -v zypper >/dev/null 2>&1; then
        sudo zypper install -y python3 python3-pip
    else
        echo "Unknown package manager." >&2
        return 1
    fi
}

[ -f requirements.txt ] || fail "requirements.txt not found in $DIR"

if ! python_ok; then
    echo "Python 3.10 or newer was not found."
    install_python && python_ok || fail "Please install Python 3.10 or newer, then run setup.sh again."
fi

PY="$DIR/.venv/bin/python"
if ! "$PY" -m pip --version >/dev/null 2>&1; then
    # Debian/Ubuntu ship venv support as a separate package
    if ! python3 -m venv .venv; then
        install_python && python3 -m venv .venv || fail "Could not create .venv."
    fi
fi

"$PY" -m pip install -r requirements.txt || fail "Installing the requirements failed. See the error above."

command -v playerctl >/dev/null 2>&1 ||
    echo "Tip: install playerctl so the overlay can tell when music is paused."

if [ -f "$DIR/setup_wizard.py" ] && { [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; }; then
    echo "Opening Setup Wizard..."
    exec "$PY" "$DIR/setup_wizard.py"
else
    echo "Done. Start with ./start.sh (or open the wizard with .venv/bin/python setup_wizard.py)"
fi
