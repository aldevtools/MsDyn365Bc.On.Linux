#!/usr/bin/env bash
# Regression guard: app-installed-in-db.sh must not read the stdin of its caller.
#
# bc-test-from-source.yml calls it inside `while read ... done <<< "$APP_DIRS"`. `docker compose exec -T` forwards
# stdin to the container, so the script ate the rest of the app list: only the first app of the loop was handled and
# every later app was neither skipped nor published.
#
# Needs no docker daemon: a fake `docker` reads all of its stdin, like the real one.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
cat > "$TMP/docker" <<'FAKE'
#!/usr/bin/env bash
cat > /dev/null
echo 1
FAKE
chmod +x "$TMP/docker"

seen=0
while IFS= read -r line; do
    [ -z "$line" ] && continue
    PATH="$TMP:$PATH" bash scripts/app-installed-in-db.sh f1e2d3c4-b5a6-7890-fedc-ba9876543210 1.0.0.0
    seen=$((seen + 1))
done <<< $'one\ntwo\nthree'

if [ "$seen" != 3 ]; then
    echo "FAIL: the loop saw $seen of 3 lines; app-installed-in-db.sh read the caller's stdin" >&2
    exit 1
fi
echo "ok"
