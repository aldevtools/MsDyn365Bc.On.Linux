#!/usr/bin/env bash
# memory-evidence.sh — Print what shows whether the BC container ran out of
# memory. The reusable workflows call it in their "BC logs (on failure)" step.
#
# Why (issue #274): a BC 29.0 leg lost its NST during a long publish. The
# container log said "NST exited (rc=137)", which is SIGKILL, and nothing
# said who sent it. The compose file sets no memory limit on the bc
# container, so a kill for memory comes from the host's OOM killer. These
# three sources tell it apart from other kills:
#   - the container cgroup's memory.events: oom_kill counts the processes of
#     the container any OOM killer killed (cgroup v2);
#   - the kernel log: the OOM killer names the process it killed;
#   - free -m: how much memory the runner has left after the fact.
# Docker's own OOMKilled flag is printed too, but it only covers the main
# process of the container, and the NST is a child of entrypoint.sh.
#
# Usage: scripts/memory-evidence.sh  (from the bc-linux checkout, so compose
# finds the project; COMPOSE_PROJECT_NAME is respected)
# Always exits 0: it runs on a path that is already failing.

set -uo pipefail
cd "$(dirname "$0")/.." || exit 0

echo "=== Memory evidence (issue #274) ==="
cid=$(docker compose ps -a -q bc 2>/dev/null | head -1)
if [ -n "$cid" ]; then
    echo "--- docker inspect: OOMKilled / ExitCode of the bc container"
    docker inspect -f 'OOMKilled={{.State.OOMKilled}} ExitCode={{.State.ExitCode}} Status={{.State.Status}}' "$cid" 2>&1 || true
    echo "--- memory.events of the bc container's cgroup"
    docker exec "$cid" cat /sys/fs/cgroup/memory.events 2>/dev/null \
        || echo "(not readable: container stopped, or cgroup v1)"
else
    echo "(no bc container found)"
fi

echo "--- NST exits in the container log"
docker compose logs --no-color bc 2>/dev/null | grep -E "NST exited \(rc=|Killed" | tail -5 || true

echo "--- free -m on the runner"
free -m 2>&1 || true

echo "--- kernel log: OOM killer"
{ sudo -n dmesg 2>/dev/null || dmesg 2>/dev/null; } \
    | grep -i -E "out of memory|killed process|oom-kill" | tail -20 \
    || echo "(no OOM killer entries, or the kernel log is not readable)"
exit 0
