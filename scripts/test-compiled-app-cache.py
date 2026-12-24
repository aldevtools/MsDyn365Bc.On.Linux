#!/usr/bin/env python3
"""Unit tests for compiled-app-cache.py: what changes the key, and what must never be stored. No compiler needed."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'compiled-app-cache.py')


class Run:
    """One workflow run over the same cache folder: state.json is gone, the .app entries stay."""

    def __init__(self, root, env=None):
        self.root, self.env = root, dict(os.environ, **(env or {}))
        if os.path.exists(self.p('cache/state.json')):
            os.remove(self.p('cache/state.json'))
        for f in os.listdir(self.p('build')):
            os.remove(self.p('build/' + f))

    def p(self, rel):
        return os.path.join(self.root, rel)

    def call(self, *args):
        r = subprocess.run([sys.executable, SCRIPT, *args], cwd=self.root, env=self.env, capture_output=True, text=True)
        if r.returncode:
            raise AssertionError(r.stderr)
        return r.stdout.strip()

    def compile(self, name, flags=('/define:A',), extra=()):
        """The answer of get; a miss is "compiled" and stored, as the workflow does."""
        out = 'build/%s.app' % name
        answer = self.call('get', '--cache', 'cache', '--app-dir', 'project/' + name, '--dir-name', name, '--symbols', 'symbols',
                           '--build', 'build', '--tool-dir', 'tool', '--out', out, *extra, '--', *flags)
        if answer != 'hit':
            write(self.p(out), 'compiled %s' % name)
        if answer == 'miss':
            self.call('put', '--cache', 'cache', '--dir-name', name, '--out', out)
        return answer

    def all(self, **kw):
        return [self.compile(n, **kw) for n in ('base', 'mid', 'top', 'other')]


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def manifest(name, *deps, **more):
    return json.dumps(dict({'id': 'ID-' + name, 'name': name, 'dependencies': [{'id': 'id-' + d} for d in deps]}, **more))


class Keys(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = t.name
        for n, deps in (('base', ()), ('mid', ('base',)), ('top', ('mid',)), ('other', ())):
            self.w('project/%s/app.json' % n, manifest(n, *deps))
            self.w('project/%s/src/a.al' % n, 'codeunit 1 %s { }' % n)
        self.w('tool/alc.dll', 'compiler')
        self.w('symbols/System.app', 'symbols')
        os.makedirs(os.path.join(self.root, 'build'))
        self.assertEqual(Run(self.root).all(), ['miss'] * 4)

    def w(self, rel, text):
        write(os.path.join(self.root, rel), text)

    def test_nothing_changed(self):
        run = Run(self.root)
        self.assertEqual(run.all(), ['hit'] * 4)
        with open(run.p('build/top.app')) as f:
            self.assertEqual(f.read(), 'compiled top')

    def test_a_changed_source_changes_the_app_and_its_dependents_only(self):
        self.w('project/base/src/a.al', 'codeunit 1 base { var x: Integer; }')
        self.assertEqual(Run(self.root).all(), ['miss', 'miss', 'miss', 'hit'])

    def test_a_changed_dependency_in_the_middle(self):
        self.w('project/mid/src/a.al', 'codeunit 2 mid { }')
        self.assertEqual(Run(self.root).all(), ['hit', 'miss', 'miss', 'hit'])

    def test_a_new_a_removed_and_a_renamed_file(self):
        self.w('project/other/src/b.al', '')
        self.assertEqual(Run(self.root).compile('other'), 'miss')
        os.remove(os.path.join(self.root, 'project/other/src/b.al'))
        self.assertEqual(Run(self.root).compile('other'), 'hit')
        os.rename(os.path.join(self.root, 'project/other/src/a.al'), os.path.join(self.root, 'project/other/src/c.al'))
        self.assertEqual(Run(self.root).compile('other'), 'miss')

    def test_app_json(self):
        self.w('project/other/app.json', manifest('other', runtime='16.1'))
        self.assertEqual(Run(self.root).compile('other'), 'miss')

    def test_compiler_symbols_and_flags(self):
        self.assertEqual(Run(self.root).all(flags=('/define:A,B',)), ['miss'] * 4)
        self.w('symbols/System.app', 'symbols of a new build')
        self.assertEqual(Run(self.root).all(), ['miss'] * 4)
        self.w('symbols/System.app', 'symbols')
        self.assertEqual(Run(self.root).all(), ['hit'] * 4)
        self.w('tool/alc.dll', 'another compiler')
        self.assertEqual(Run(self.root).all(), ['miss'] * 4)

    def test_content_of_a_probing_folder(self):
        flags = ('/assemblyprobingpaths:probe',)
        self.w('probe/a.dll', '1')
        self.assertEqual(Run(self.root).compile('other', flags=flags), 'miss')
        self.assertEqual(Run(self.root).compile('other', flags=flags), 'hit')
        self.w('probe/a.dll', '2')
        self.assertEqual(Run(self.root).compile('other', flags=flags), 'miss')

    def test_a_committed_package_counts_and_a_copied_build_app_does_not(self):
        run = Run(self.root)
        self.assertEqual(run.compile('base'), 'hit')
        self.w('project/other/.alpackages/base.app', 'compiled base')
        self.assertEqual(run.compile('other'), 'hit')
        self.w('project/other/.alpackages/ThirdParty.app', 'x')
        self.assertEqual(Run(self.root).compile('other'), 'miss')

    def test_extra_symbols_make_every_earlier_app_count(self):
        env = {'EXTRA_SYMBOLS_ARTIFACT_NAME': 'third-party'}
        self.assertEqual(Run(self.root, env).all()[3], 'miss')
        self.assertEqual(Run(self.root, env).all()[3], 'hit')
        self.w('project/base/src/a.al', 'changed')
        self.assertEqual(Run(self.root, env).all()[3], 'miss')

    def test_an_app_with_analyzers_is_compiled_and_its_dependents_still_hit(self):
        run = Run(self.root)
        self.assertEqual(run.compile('base', extra=('--no-reuse',)), 'skip')
        self.assertEqual(run.compile('mid'), 'hit')

    def test_an_input_outside_the_app_dir_is_never_stored(self):
        self.w('project/base/app.json', manifest('base', logo='../logo.png'))
        for _ in range(2):
            self.assertEqual(Run(self.root).all(), ['skip', 'skip', 'skip', 'hit'])
        os.symlink('/etc/hostname', os.path.join(self.root, 'project/other/src/link.al'))
        self.assertEqual(Run(self.root).compile('other'), 'skip')

    def test_save_key_keeps_only_what_the_run_used(self):
        run = Run(self.root)
        run.all()
        self.assertEqual(run.call('save-key', '--cache', 'cache'), '')  # nothing new: nothing to save
        self.w('project/other/src/a.al', 'changed')
        run = Run(self.root)
        run.all()
        key = run.call('save-key', '--cache', 'cache')
        self.assertRegex(key, '^[0-9a-f]{32}$')
        self.assertEqual(len(os.listdir(run.p('cache'))), 4)
        self.assertNotIn('state.json', os.listdir(run.p('cache')))
        self.assertEqual(Run(self.root).all(), ['hit'] * 4)


if __name__ == '__main__':
    unittest.main()
