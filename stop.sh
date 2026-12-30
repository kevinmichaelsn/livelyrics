#!/bin/sh
# Stop the server and overlay started from this folder.
DIR=$(cd "$(dirname "$0")" && pwd -P) || exit 1
msg="Nothing to stop."
for f in server.py overlay.py; do
    # pkill takes a regex, so escape the folder path
    pattern=$(printf '%s' "$DIR/$f" | sed 's/[][\.*^$+?(){}|]/\\&/g')
    pkill -f -- "$pattern" && msg="Stopped."
done
echo "$msg"
