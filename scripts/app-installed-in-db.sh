#!/usr/bin/env bash
# app-installed-in-db.sh <app-id> <version>
#
# Exit 0 when the running BC database has this app installed in exactly this
# version, 1 when it does not. Used by bc-test-from-source.yml for every app
# listed in skip_publish_app_ids: a prebuilt database that has an older version
# of such an app would otherwise run the tests against the old code, because the
# publish of the new build is skipped.
#
# It checks the id and the version, not the bytes. A fresh build of the same
# source is a new package (the compiler writes a new package id into every
# .app), so the bytes always differ. That the source is the same stays the
# caller's promise.
#
# Run it from anywhere; it talks to the compose project of this repository.
set -euo pipefail

if [ $# -ne 2 ]; then
    echo "usage: app-installed-in-db.sh <app-id> <version>" >&2
    exit 2
fi
app_id=${1,,}
version=$2
# The values go into a SQL text below, so they must be exactly an id and a version.
[[ "$app_id" =~ ^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$ ]] || { echo "not an app id: $1" >&2; exit 2; }
[[ "$version" =~ ^[0-9]+(\.[0-9]+){3}$ ]] || { echo "not a four-part version: $2" >&2; exit 2; }

cd "$(dirname "${BASH_SOURCE[0]}")/.."

query="SET NOCOUNT ON; SELECT COUNT(*) FROM [Published Application] pa JOIN [NAV App Installed App] i ON i.[Package ID] = pa.[Package ID] WHERE LOWER(CONVERT(VARCHAR(36), pa.[ID])) = '$app_id' AND CONCAT(pa.[Version Major], '.', pa.[Version Minor], '.', pa.[Version Build], '.', pa.[Version Revision]) = '$version';"
# </dev/null: `exec -T` still forwards stdin, and the caller runs this inside `while read` over the app list.
count=$(docker compose exec -T -e DB="${BC_DATABASE:-CRONUS}" -e Q="$query" sql bash -c '/opt/mssql-tools18/bin/sqlcmd -S localhost -U sa -P "$SA_PASSWORD" -C -No -b -d "$DB" -h -1 -W -Q "$Q"' </dev/null | head -1 | tr -d '[:space:]')
[ "${count:-0}" != "0" ]
