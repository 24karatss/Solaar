#!/usr/bin/env bash
# Run this Solaar fork from source, next to the installed Solaar.
# Only one Solaar should talk to the devices at a time, so this quits the installed one first
# and starts it again (hidden, as at login) when the fork exits.

set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# The installed Solaar's process is named exactly "solaar"; the fork runs as python3, and this
# script as bash, so the exact-name match never hits either of them. Scope to the current user.
installed_running() { pgrep -u "${USER:-$(id -un)}" -x solaar >/dev/null; }

was_running=false
if installed_running; then
    was_running=true
    pkill -u "${USER:-$(id -un)}" -x solaar
    for _ in $(seq 50); do
        installed_running || break
        sleep 0.1
    done
    if installed_running; then
        echo "The installed Solaar did not quit; not starting the fork." >&2
        exit 1
    fi
fi

restart_installed() {
    if $was_running && ! installed_running && command -v solaar >/dev/null; then
        setsid -f solaar --window=hide >/dev/null 2>&1
    fi
}
trap restart_installed EXIT

python3 "$HERE/bin/solaar" --window=show "$@"
