#!/usr/bin/env python3
"""Tests which copy of a duplicated app the artifact index picks.

Run: python3 scripts/test-bcapp-country-copy.py
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _bcapp  # noqa: E402

spec = importlib.util.spec_from_file_location("keep", os.path.join(HERE, "resolve-keep-app-ids.py"))
keep = importlib.util.module_from_spec(spec)
spec.loader.exec_module(keep)

PLATFORM = "platform/Applications/BaseApp/Source/Base Application.app"
COUNTRY = "app/Applications.US/Base Application.app"


def manifest(version: str) -> str:
    return f'<Package><App Id="base" Name="Base Application" Publisher="P" Version="{version}" /></Package>'


def write_app(root: str, relative: str, version: str, symbols: bool = False) -> str:
    path = os.path.join(root, relative)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("NavxManifest.xml", manifest(version))
        if symbols:
            z.writestr("SymbolReference.json", "{}")
    return path


def write_r2r_app(root: str, relative: str, version: str, symbols: bool) -> str:
    """A ReadyToRun package: the AL package sits inside the outer zip."""
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as z:
        z.writestr("NavxManifest.xml", manifest(version))
        if symbols:
            z.writestr("SymbolReference.json", "{}")
    path = os.path.join(root, relative)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("readytorunappmanifest.json", json.dumps({"EmbeddedAppFileName": "inner.app"}))
        z.writestr("inner.app", inner.getvalue())
    return path


class CountryCopyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def picked(self, loader, platform_first: bool) -> str:
        """Path the loader picks, with the walk order forced (it is filesystem dependent)."""
        found = sorted(os.walk(self.dir), key=lambda w: (os.sep + "platform" in w[0]) != platform_first)
        with mock.patch("os.walk", return_value=found):
            return os.path.relpath(loader(self.dir)["base"]["path"], self.dir)

    def assert_picks(self, expected: str):
        for loader in (_bcapp.load_artifact_apps, keep.load_artifact_apps):
            for platform_first in (True, False):
                with self.subTest(loader=loader.__module__, platform_first=platform_first):
                    self.assertEqual(self.picked(loader, platform_first), expected)

    def test_country_copy_wins_a_version_tie(self):
        write_app(self.dir, PLATFORM, "28.5.1.1")
        write_app(self.dir, COUNTRY, "28.5.1.1")
        self.assert_picks(COUNTRY)

    def test_country_copy_wins_over_a_newer_platform_copy(self):
        write_app(self.dir, PLATFORM, "28.5.1.2")
        write_app(self.dir, COUNTRY, "28.5.1.1")
        self.assert_picks(COUNTRY)

    def test_platform_copy_is_used_when_it_is_the_only_one(self):
        write_app(self.dir, PLATFORM, "28.5.1.1")
        self.assert_picks(PLATFORM)

    def test_highest_version_wins_between_country_copies(self):
        write_app(self.dir, COUNTRY, "28.5.1.1")
        newer = "app/Extensions/Base Application.app"
        write_app(self.dir, newer, "28.5.1.2")
        self.assertEqual(self.picked(_bcapp.load_artifact_apps, True), newer)



class SymbolPackageTests(unittest.TestCase):
    """Issue #271: a package without SymbolReference.json is useless to the compiler."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def picked(self) -> str:
        return os.path.relpath(_bcapp.load_artifact_apps(self.dir)["base"]["path"], self.dir)

    def test_symbol_package_wins_a_version_tie(self):
        write_app(self.dir, "platform/a/Base Application.app", "29.1.1.1")
        symbols = write_app(self.dir, "platform/b/Base Application.app", "29.1.1.1", symbols=True)
        self.assertEqual(self.picked(), os.path.relpath(symbols, self.dir))

    def test_symbol_package_wins_over_a_country_copy_without_symbols(self):
        write_app(self.dir, COUNTRY, "29.1.1.1")
        write_app(self.dir, PLATFORM, "29.1.1.1", symbols=True)
        self.assertEqual(self.picked(), PLATFORM)

    def test_country_copy_still_wins_when_both_have_symbols(self):
        write_app(self.dir, COUNTRY, "29.1.1.1", symbols=True)
        write_app(self.dir, PLATFORM, "29.1.1.1", symbols=True)
        self.assertEqual(self.picked(), COUNTRY)

    def test_r2r_package_symbols_are_read_from_the_inner_app(self):
        for symbols in (True, False):
            with self.subTest(symbols=symbols):
                path = write_r2r_app(self.dir, f"r2r-{symbols}.app", "29.1.1.1", symbols)
                self.assertIs(_bcapp.read_app_info(path)["has_symbols"], symbols)

    def test_package_without_symbols_is_still_indexed_when_it_is_the_only_one(self):
        write_app(self.dir, PLATFORM, "29.1.1.1")
        self.assertEqual(self.picked(), PLATFORM)


if __name__ == "__main__":
    unittest.main()
