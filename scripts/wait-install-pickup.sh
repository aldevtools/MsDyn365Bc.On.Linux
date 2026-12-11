#!/usr/bin/env bash
# wait-install-pickup.sh — Wait until the BC server has picked up the test
# app install, before the first test starts.
#
# Why (issue #266, corpus issue aldevtools/BusinessCentral.AL.Language.Tests#1615):
# the server finds new installs through a change poll that runs every 15 s.
# When the poll lands while the first test is building its first page, it
# raises the page metadata version. The page build then fails with
# NavPageMetadataExpired, and the server's own retry fails with "Server page
# is already open." The container log of a failing BC 29.0 run shows it:
#   17:02:10.03 Extension install request ending ... AppChangeSuccessful
#   17:02:24.54 Updated Metadata version number: 28 ... Reason: 'Extensions'
#   17:02:25.34 Page build error ... NavPageMetadataExpired. Retrying ...
#   17:02:25.36 NavNCLFormAlreadyOpenedException
# So we wait for an "Updated Metadata version number ... Reason: 'Extensions'"
# line that follows the last "Extension <operation> request ending" line in
# the container log. The operation is "install" for a new app and "upgrade"
# for a new version of an installed one (a reused container). Other reasons,
# such as 'UserPersonalization', do not count.
#
# If the log cannot be read, or has no install line, we wait one full poll
# cycle (16 s) instead. If the pickup line does not show up within 30 s, we
# continue and say so; that is already longer than one poll cycle.
#
# Usage: scripts/wait-install-pickup.sh
# The first caller sets BC_INSTALL_PICKUP_DONE=1, so the scripts that call
# each other (run-tests-hybrid.py -> run-tests.sh) wait only once.

set -uo pipefail
unset CDPATH

if [ "${BC_INSTALL_PICKUP_DONE:-}" = "1" ]; then
    exit 0
fi

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
POLL_CYCLE_S=16
MAX_WAIT_S=30

# Prints "ready" when a pickup line follows the last install line,
# "waiting" when it does not yet, "unknown" when the log cannot tell.
pickup_state() {
    # A log that cannot be read is empty here, which awk reports as "unknown".
    (cd "$REPO_DIR" && docker compose logs --no-color --no-log-prefix bc 2>/dev/null) | awk '
        /Extension [a-z]+ request ending/ { seen = 1; picked = 0 }
        seen && /Updated Metadata version number: .*Reason: .Extensions./ { picked = 1 }
        END { print (!seen ? "unknown" : (picked ? "ready" : "waiting")) }'
}

state=$(command -v docker >/dev/null 2>&1 && pickup_state || echo unknown)
if [ "$state" = "unknown" ]; then
    echo "[wait-install-pickup] container log not readable; waiting one poll cycle (${POLL_CYCLE_S}s)"
    sleep "$POLL_CYCLE_S"
else
    # Reading a long container log takes a second or two, so count wall time.
    SECONDS=0
    while [ "$state" = "waiting" ] && [ "$SECONDS" -lt "$MAX_WAIT_S" ]; do
        sleep 1
        state=$(pickup_state)
    done
    waited=$SECONDS
    if [ "$state" = "ready" ]; then
        echo "[wait-install-pickup] server picked up the install (waited ${waited}s)"
    else
        echo "[wait-install-pickup] no pickup line after ${MAX_WAIT_S}s; continuing" >&2
    fi
fi
