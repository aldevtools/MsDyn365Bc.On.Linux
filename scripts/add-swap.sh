#!/usr/bin/env bash
# Add swap on a GitHub-hosted runner until the machine has SIZE_GB in total.
# Usage: add-swap.sh SIZE_GB (0 = add nothing). Never fails the job.
#
# A standard runner has 16 GB of memory. A large app compile next to the starting
# BC and SQL Server containers can use all of it, and the job then dies with
# "The hosted runner lost communication with the server".

RESERVE_MB=10240   # disk space left free for the rest of the job

want_gb="${1:-0}"
if ! [[ "$want_gb" =~ ^[0-9]+$ ]]; then
  echo "::warning::swap_size_gb '$want_gb' is not a whole number; no swap added"
  exit 0
fi
[ "$want_gb" -eq 0 ] && exit 0

have_mb=$(awk '/^SwapTotal:/ { print int($2 / 1024) }' /proc/meminfo)
need_mb=$(( want_gb * 1024 - have_mb ))
# Within 1 GiB of the wanted size counts as enough.
if [ "$need_mb" -le 1024 ]; then
  echo "Swap: ${have_mb} MiB present, nothing added"
  exit 0
fi

if ! sudo -n true 2>/dev/null; then
  echo "Swap: no passwordless sudo, nothing added (${have_mb} MiB present)"
  exit 0
fi

# Some runner images have a second, emptier disk at /mnt.
dir="" free_mb=0
for candidate in /mnt /; do
  [ -d "$candidate" ] || continue
  mb=$(df -Pm "$candidate" | awk 'NR == 2 { print $4 }')
  if [ "${mb:-0}" -gt "$free_mb" ]; then
    dir="$candidate" free_mb="$mb"
  fi
done

[ "$need_mb" -gt $(( free_mb - RESERVE_MB )) ] && need_mb=$(( free_mb - RESERVE_MB ))
if [ "$need_mb" -lt 1024 ]; then
  echo "::warning::Swap: only ${free_mb} MiB disk free, nothing added"
  exit 0
fi

file="${dir%/}/bc-linux.swap"
if [ -e "$file" ]; then
  echo "Swap: $file exists already, nothing added"
  exit 0
fi

if sudo fallocate -l "${need_mb}M" "$file" &&
   sudo chmod 600 "$file" &&
   sudo mkswap "$file" >/dev/null &&
   sudo swapon "$file"; then
  echo "Swap: added ${need_mb} MiB in $file (${have_mb} MiB were present)"
else
  sudo rm -f "$file"
  echo "::warning::Swap: could not add $file"
fi
free -m
exit 0
