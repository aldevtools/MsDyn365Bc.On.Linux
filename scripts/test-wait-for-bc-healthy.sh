#!/usr/bin/env bash
# Tests for scripts/wait-for-bc-healthy.sh with a fake `docker` on PATH.
# Run: bash scripts/test-wait-for-bc-healthy.sh
set -u
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

cat > "$tmp/log" <<'LOG'
bc-1  | 2027-01-01T20:00:00.000000000Z [entrypoint] [69s] Waiting for BC to start...
bc-1  | 2027-01-01T20:15:13.000000000Z LogRecord.Timestamp:               2027-01-01T20:15:13.1234567Z
bc-1  | 2027-01-01T20:15:13.000000000Z LogRecord.TraceId:                 864fd8a05e9f917e3eb0de8075ce6f7f
bc-1  | 2027-01-01T20:15:13.000000000Z LogRecord.FormattedMessage:        C# compilation of bucket 7
bc-1  | 2027-01-01T20:15:13.000000000Z LogRecord.Body:                    C# compilation of bucket 7
bc-1  | 2027-01-01T20:15:13.000000000Z     tag: 0000CR4
bc-1  | 2027-01-01T20:15:13.000000000Z telemetry.sdk.version: 1.16.0
bc-1  | 2027-01-01T20:15:13.000000000Z 
bc-1  | 2027-01-01T20:16:00.000000000Z Press Enter to stop the console server.
LOG

cat > "$tmp/docker" <<EOF
#!/usr/bin/env bash
case "\$*" in
    "compose ps -a -q bc") echo cid ;;
    *Health.Status*) echo "\$FAKE_HEALTH" ;;
    *State.Status*) echo running ;;
    "compose logs"*) cat "$tmp/log" ;;
esac
EOF
chmod +x "$tmp/docker"

fail=0
expect() {
    if grep -qF -- "$1" "$tmp/out"; then echo "ok   $2"; else echo "FAIL $2 (missing: $1)"; fail=1; fi
}

FAKE_HEALTH=unhealthy PATH="$tmp:$PATH" bash "$here/wait-for-bc-healthy.sh" 1 > "$tmp/out" 2>&1
rc=$?
[ "$rc" = 1 ] && echo "ok   unhealthy exits 1" || { echo "FAIL unhealthy exits $rc"; fail=1; }
expect "20:00:00 [entrypoint] [69s] Waiting for BC to start..." "entrypoint line with its time"
expect "20:15:13 C# compilation of bucket 7" "server record as one line with its time"
expect "20:16:00 Press Enter to stop the console server." "plain server line kept"
if grep -qE 'TraceId|telemetry|tag:' "$tmp/out"; then echo "FAIL record fields printed"; fail=1; else echo "ok   record fields dropped"; fi

FAKE_HEALTH=healthy PATH="$tmp:$PATH" bash "$here/wait-for-bc-healthy.sh" 1 > "$tmp/out" 2>&1 \
    && echo "ok   healthy exits 0" || { echo "FAIL healthy"; fail=1; }

exit $fail
