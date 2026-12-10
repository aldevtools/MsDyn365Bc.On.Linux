#!/usr/bin/env python3
"""
check-app-installed.py — is this .app's version installed in BC?

    BC_AUTH=user:password python3 scripts/check-app-installed.py <app> --api-url http://localhost:7052/BC/api

publish-app.sh runs it when the dev endpoint answers a publish with one of
the 422s it treats as harmless ("duplicate package ID", "already
published"...). Those answers mean BC has this version, not that it is
installed: when a publish's upgrade fails (an upgrade trigger raises an
error, or synchronize refuses a schema change), BC has already removed the
version that was installed and leaves the new one published but not
installed. Publishing the same file again then gets "duplicate package ID",
and without this check the caller would go on with no version of the app
installed. BC's automation API reports what is installed for the tenant.

Exit codes:
  0  this version is installed
  1  this version is published but not installed (the reason is printed)
  2  couldn't tell: the .app or the API couldn't be read (the reason is printed)
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _bcapp import read_app_info  # noqa: E402

INSTALLED, NOT_INSTALLED, UNKNOWN = 0, 1, 2


def get_json(url: str, auth: str) -> dict:
    req = urllib.request.Request(url, headers={
        "Authorization": "Basic " + base64.b64encode(auth.encode()).decode(),
        "Accept": "application/json",
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def version_of(ext: dict) -> str:
    return ".".join(str(ext.get(k, 0)) for k in
                    ("versionMajor", "versionMinor", "versionBuild", "versionRevision"))


def check(app: str, api_url: str, auth: str) -> tuple[int, str]:
    info = read_app_info(app)
    if not info or not info.get("id"):
        return UNKNOWN, f"could not read the app id and version from {app}"
    app_id, version, name = info["id"].lower(), info["version"], info.get("name") or info["id"]

    base = api_url.rstrip("/") + "/microsoft/automation/v2.0"
    try:
        companies = get_json(f"{base}/companies?$select=id", auth).get("value") or []
        if not companies:
            return UNKNOWN, f"{base}/companies lists no company"
        extensions_url = f"{base}/companies({companies[0]['id']})/extensions"
        try:
            query = urllib.parse.quote(f"id eq {app_id}")
            rows = get_json(f"{extensions_url}?$filter={query}", auth).get("value") or []
        except urllib.error.HTTPError as e:
            if e.code != 400:
                raise
            rows = get_json(extensions_url, auth).get("value") or []
    except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
        return UNKNOWN, f"could not ask BC's automation API at {base}: {e}"

    rows = [r for r in rows if str(r.get("id", "")).lower() == app_id]
    this = [r for r in rows if version_of(r) == version]
    if any(r.get("isInstalled") for r in this):
        return INSTALLED, f"{name} {version} is installed"
    if not this:
        return UNKNOWN, f"BC's automation API does not list {name} {version}"

    others = sorted(version_of(r) for r in rows if r.get("isInstalled"))
    runs = f"BC runs {name} {', '.join(others)} instead" if others else "no version of it is installed"
    unpublish = f"{extensions_url}({this[0].get('packageId')})/Microsoft.NAV.unpublish"
    return NOT_INSTALLED, "\n".join([
        f"BC has {name} {version} published but not installed, and {runs}.",
        "An earlier publish of this version failed: when an upgrade fails, BC has",
        "already removed the version that was installed. Unpublish this version,",
        "fix what made it fail, and publish again:",
        f"  curl -u <user>:<password> -X POST '{unpublish}'",
    ])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("app")
    parser.add_argument("--api-url", required=True, help="BC's API root, e.g. http://localhost:7052/BC/api")
    args = parser.parse_args()
    auth = os.environ.get("BC_AUTH", "")
    if not auth:
        print("BC_AUTH (user:password) is not set")
        return UNKNOWN
    rc, message = check(args.app, args.api_url, auth)
    print(message)
    return rc


if __name__ == "__main__":
    sys.exit(main())
