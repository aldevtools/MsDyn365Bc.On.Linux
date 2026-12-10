#!/usr/bin/env python3
"""Drive the real bc_publish_app (scripts/publish-app.sh) against a fake BC.

The fake answers the dev endpoint's publish and the automation API's
companies and extensions, so these cases run in seconds with no BC:

- a 422 that says BC already has the app counts as a success only if the
  automation API lists that version as installed. When a publish's upgrade
  fails, BC has already removed the installed version and leaves the new one
  published but not installed; the next publish of the same file gets
  "duplicate package ID", and must fail;
- if the API can't be reached, that 422 still succeeds, with a warning;
- BC_SCHEMA_UPDATE_MODE reaches the dev endpoint, and a wrong value is refused.

    python3 scripts/test-publish-app.py
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import tempfile
import threading
import unittest
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
APP_ID = "7c1e5a2b-90d4-4f3e-8b61-5a0c2d9e4f17"
COMPANY_ID = "11111111-2222-3333-4444-555555555555"
PACKAGE_ID = "00000fa8-8192-4e81-9677-777b55a748d7"

DUPLICATE = ("A duplicate package ID is detected. Cannot publish an extension with packageId: "
             f"'{PACKAGE_ID}', appId: '{APP_ID}', name: 'Probe', publisher: 'P' and version: '2.0.0.0'")
ALREADY = ("The extension could not be deployed because it is already deployed as a global "
           "application or a per tenant application.")
MISSING_DEP = "The extension could not be deployed because dependency 'Library' could not be found."


def extension(version: str, installed: bool) -> dict:
    major, minor, build, revision = (int(p) for p in version.split("."))
    return {"id": APP_ID, "packageId": PACKAGE_ID, "displayName": "Probe",
            "versionMajor": major, "versionMinor": minor, "versionBuild": build,
            "versionRevision": revision, "isInstalled": installed}


class FakeBC:
    """One server for the dev endpoint (/BC/dev) and the API (/BC/api)."""

    def __init__(self):
        self.publish = (200, "")
        self.extensions: list[dict] = []
        self.filter_status = 200
        self.requests: list[str] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status: int, body: str, content_type="application/json"):
                data = body.encode()
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                fake.requests.append("POST " + self.path)
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                if self.path.startswith("/BC/dev/apps"):
                    status, message = fake.publish
                    self.reply(status, json.dumps({"Message": message}) if message else "")
                else:
                    self.reply(404, "")

            def do_GET(self):
                fake.requests.append("GET " + self.path)
                url = urllib.parse.urlsplit(self.path)
                base = "/BC/api/microsoft/automation/v2.0"
                if url.path == f"{base}/companies":
                    self.reply(200, json.dumps({"value": [{"id": COMPANY_ID}]}))
                elif url.path == f"{base}/companies({COMPANY_ID})/extensions":
                    if "$filter" in urllib.parse.parse_qs(url.query) and fake.filter_status != 200:
                        self.reply(fake.filter_status, "")
                    else:
                        self.reply(200, json.dumps({"value": fake.extensions}))
                else:
                    self.reply(404, "")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def api_calls(self) -> list[str]:
        return [r for r in self.requests if "/BC/api/" in r]

    def publish_urls(self) -> list[str]:
        return [r for r in self.requests if r.startswith("POST /BC/dev/apps")]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class PublishAppTests(unittest.TestCase):
    def setUp(self):
        self.bc = FakeBC()
        self.addCleanup(self.bc.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = os.path.join(self.tmp.name, "Probe_2.0.0.0.app")
        with zipfile.ZipFile(self.app, "w") as z:
            z.writestr("NavxManifest.xml",
                       f'<Package><App Id="{APP_ID}" Name="Probe" Publisher="P" Version="2.0.0.0" /></Package>')

    def publish(self, **env: str) -> subprocess.CompletedProcess:
        environment = {k: v for k, v in os.environ.items()
                       if k not in ("BC_API_URL", "BC_API_PORT", "BC_SCHEMA_UPDATE_MODE")}
        environment["BC_API_PORT"] = str(self.bc.port)
        environment.update(env)
        return subprocess.run(
            ["bash", "-c", '. "$1/publish-app.sh" && bc_publish_app "$2" "$3" "user:pass"', "_",
             SCRIPTS, self.app, f"http://127.0.0.1:{self.bc.port}/BC/dev"],
            capture_output=True, text=True, env=environment, timeout=60)

    def test_a_fresh_publish_succeeds_with_forcesync_by_default(self):
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.bc.publish_urls(), ["POST /BC/dev/apps?SchemaUpdateMode=forcesync"])
        self.assertEqual(self.bc.api_calls(), [])

    def test_the_schema_update_mode_reaches_the_dev_endpoint(self):
        result = self.publish(BC_SCHEMA_UPDATE_MODE="synchronize")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.bc.publish_urls(), ["POST /BC/dev/apps?SchemaUpdateMode=synchronize"])

    def test_an_unknown_schema_update_mode_is_refused_before_publishing(self):
        result = self.publish(BC_SCHEMA_UPDATE_MODE="sync")
        self.assertEqual(result.returncode, 1)
        self.assertIn("BC_SCHEMA_UPDATE_MODE", result.stderr)
        self.assertEqual(self.bc.requests, [])

    def test_republishing_an_installed_app_succeeds(self):
        self.bc.publish = (422, DUPLICATE)
        self.bc.extensions = [extension("2.0.0.0", installed=True)]
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("WARNING", result.stderr)

    def test_republishing_an_app_left_published_but_not_installed_fails(self):
        # What BC leaves behind after the upgrade from 1.0.0.0 failed.
        self.bc.publish = (422, DUPLICATE)
        self.bc.extensions = [extension("2.0.0.0", installed=False)]
        result = self.publish()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("published but not installed, and no version of it is installed", result.stdout)
        self.assertIn(f"companies({COMPANY_ID})/extensions({PACKAGE_ID})/Microsoft.NAV.unpublish",
                      result.stdout)

    def test_already_deployed_fails_when_another_version_is_installed(self):
        self.bc.publish = (422, ALREADY)
        self.bc.extensions = [extension("1.0.0.0", installed=True), extension("2.0.0.0", installed=False)]
        result = self.publish()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("BC runs Probe 1.0.0.0 instead", result.stdout)

    def test_the_check_reads_every_extension_when_bc_refuses_the_filter(self):
        self.bc.publish = (422, DUPLICATE)
        self.bc.filter_status = 400
        self.bc.extensions = [extension("2.0.0.0", installed=True)]
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len([r for r in self.bc.api_calls() if "/extensions" in r]), 2)

    def test_bc_api_url_overrides_the_derived_address(self):
        self.bc.publish = (422, DUPLICATE)
        self.bc.extensions = [extension("2.0.0.0", installed=False)]
        result = self.publish(BC_API_PORT=str(free_port()), BC_API_URL=f"http://127.0.0.1:{self.bc.port}/BC/api")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_an_unreachable_api_keeps_the_old_answer_with_a_warning(self):
        self.bc.publish = (422, DUPLICATE)
        result = self.publish(BC_API_PORT=str(free_port()))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("WARNING: couldn't check", result.stderr)

    def test_an_app_the_api_does_not_list_keeps_the_old_answer_with_a_warning(self):
        self.bc.publish = (422, DUPLICATE)
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("does not list Probe 2.0.0.0", result.stderr)

    def test_a_real_422_fails_without_asking_the_api(self):
        self.bc.publish = (422, MISSING_DEP)
        result = self.publish()
        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR: dev endpoint returned HTTP 422", result.stdout)
        self.assertEqual(self.bc.api_calls(), [])


if __name__ == "__main__":
    unittest.main()
