#!/usr/bin/env bash
# Periodic backups of the BC database, so a SQL abort costs minutes of work
# instead of all of it.
#
#   scripts/arm64-backup.sh [--interval 900] [--keep 6] [--once]
#
# Context: SQL Server under emulation aborts every few hours (measured MTBF ~5h
# on this host). Its data dir is a tmpfs, so a SQL that comes back after a crash
# comes back empty — that is the price of never having to run crash recovery
# under emulation (docker-compose.arm64-disk.yml). Fine for a demo, NOT fine for
# development, hence this.
#
# Backups go to a separate volume (/backups, docker-compose.arm64-disk.yml) that
# recovery never touches. scripts/arm64-recover.sh and arm64-windows-up.sh restore
# the newest one; if none exists BC restores the pristine artifact .bak.
#
# --once takes one backup and exits, non-zero if it failed.
set -uo pipefail
# Disable history expansion: the default SA password ends in `!` and an interactive
# or sourced shell expands `!}` as a history event ("bash: !}: event not found"),
# which aborts the assignment and leaves every sqlcmd in here silently
# unauthenticated -- observed as a bogus "no backup found".
set +H
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
INTERVAL=900; KEEP=6; ONCE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --interval) INTERVAL="$2"; shift 2 ;;
    --keep) KEEP="$2"; shift 2 ;;
    --once) ONCE=1; shift ;;
    -h|--help) sed -n '2,17p' "$0" | sed 's/^# \?//'; exit 0 ;;
    *) echo "unknown arg: $1" >&2; exit 2 ;;
  esac
done
. "$(dirname "${BASH_SOURCE[0]}")/_arm64-compose.sh"
C=$(arm64_compose_files)

[ "$ONCE" = 1 ] || echo "[backup] $ARM64_DB every ${INTERVAL}s, keeping ${KEEP}"
while true; do
  TS=$(date +%Y%m%d-%H%M%S)
  F="/backups/${ARM64_DB}-$TS.bak"
  # Written as .tmp and renamed only after BACKUP succeeded. SQL can die in the
  # middle of a backup, and a torn file named .bak would be the NEWEST one, i.e.
  # the first thing a restore picks. Leftover .tmp files from such a death are
  # removed here.
  # COPY_ONLY so these never disturb a real backup chain; CHECKSUM so a backup
  # taken from an emulated instance is at least self-verifying.
  #
  # The chown runs as root. The volume is mounted at /backups, which does not
  # exist in the mssql image, so Docker creates it root-owned 755; SQL runs as
  # uid 10001 and cannot write there until this has run. It is repeated every
  # round, not once, because the volume outlives the sql container and a new
  # volume (after `down -v`) starts root-owned again.
  docker compose $C exec -T -u 0 sql sh -c "chown 10001:10001 /backups && rm -f /backups/*.tmp" >/dev/null 2>&1
  if ERR=$(arm64_sql -Q "BACKUP DATABASE [$ARM64_DB] TO DISK='$F.tmp' WITH COPY_ONLY, INIT, CHECKSUM, COMPRESSION" 2>&1) \
     && ERR=$(docker compose $C exec -T sql mv "$F.tmp" "$F" 2>&1); then
    echo "[backup] $(date -Is) ok -> $F"
    # Prune with the shell inside the sql container. (xp_cmdshell does not exist
    # on SQL Server on Linux.)
    docker compose $C exec -T sql sh -c "ls -1t /backups/${ARM64_DB}-*.bak 2>/dev/null | tail -n +$((KEEP+1)) | xargs -r rm -f" \
      || echo "[backup] $(date -Is) WARN: pruning old backups failed"
  else
    echo "[backup] $(date -Is) FAILED: $(printf '%s' "$ERR" | tr '\n' ' ' | cut -c1-300)"
    [ "$ONCE" = 1 ] && exit 1
  fi
  [ "$ONCE" = 1 ] && exit 0
  sleep "$INTERVAL"
done
