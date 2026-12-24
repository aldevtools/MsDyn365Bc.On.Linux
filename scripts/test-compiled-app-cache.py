#!/usr/bin/env python3
"""Unit tests for compiled-app-cache.py: what changes the key, and what must never be stored. No compiler needed."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, 'compiled-app-cache.py')
WORKFLOW = os.path.join(HERE, '..', '.github', 'workflows', 'bc-test-from-source.yml')


class Run:
    """One workflow run over the same cache folder: state.json is gone, the .app entries stay."""

    def __init__(self, root, env=None, script=SCRIPT):
        self.root, self.env, self.script = root, dict(os.environ, **(env or {})), script
        self.env['PATH'] = os.path.join(root, 'bin') + os.pathsep + self.env['PATH']
        if os.path.exists(self.p('cache/state.json')):
            os.remove(self.p('cache/state.json'))
        for f in os.listdir(self.p('build')):
            os.remove(self.p('build/' + f))

    def p(self, rel):
        return os.path.join(self.root, rel)

    def call(self, *args):
        r = subprocess.run([sys.executable, self.script, *args], cwd=self.root, env=self.env, capture_output=True, text=True)
        if r.returncode:
            raise AssertionError(r.stderr)
        return r.stdout.strip()

    def compile(self, name, flags=('/define:A',), extra=()):
        """The answer of get; a miss is "compiled" and stored, as the workflow does."""
        out = 'build/%s.app' % name
        answer = self.call('get', '--cache', 'cache', '--app-dir', 'project/' + name, '--dir-name', name, '--symbols', 'symbols',
                           '--tool-dir', 'tool', '--out', out, *extra, '--', 'AL', 'compile', *flags)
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


def package(path, app_id, *deps, application=None):
    """A symbol package as the compiler reads it: a zip with NavxManifest.xml."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    attr = ' Application="%s"' % application if application else ''
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr(zipfile.ZipInfo('NavxManifest.xml'), '<Package><App Id="%s" Name="%s" Publisher="P" Version="1.0.0.0"%s/><Dependencies>%s'
                   '</Dependencies></Package>' % (app_id, app_id, attr, ''.join('<Dependency Id="%s"/>' % d for d in deps)))


APPLICATION = 'c1335042-3002-4257-bf8a-75c898ccb1b8'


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
        self.w('bin/AL', '#!/bin/sh\nexec alc "$@"\n')
        os.chmod(os.path.join(self.root, 'bin/AL'), 0o755)
        self.package('symbols/System.app', 'system')
        os.makedirs(os.path.join(self.root, 'build'))
        self.assertEqual(Run(self.root).all(), ['miss'] * 4)

    def w(self, rel, text):
        write(os.path.join(self.root, rel), text)

    def package(self, rel, app_id, *deps, **kw):
        package(os.path.join(self.root, rel), app_id, *deps, **kw)

    def change_base(self):
        self.w('project/base/src/a.al', 'codeunit 1 base { var x: Integer; }')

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
        self.package('symbols/System.app', 'system', 'of-a-new-build')
        self.package('symbols/Build.app', 'of-a-new-build')
        self.assertEqual(Run(self.root).all(), ['miss'] * 4)
        os.remove(os.path.join(self.root, 'symbols/Build.app'))
        self.package('symbols/System.app', 'system')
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
        self.package('project/other/.alpackages/ThirdParty.app', 'third')
        self.assertEqual(Run(self.root).compile('other'), 'miss')

    def test_the_text_of_the_al_wrapper_counts(self):
        self.w('bin/AL', '#!/bin/sh\nexec alc /nowarn:AL0001 "$@"\n')
        self.assertEqual(Run(self.root).all(), ['miss'] * 4)

    def test_a_package_a_script_wrote_into_build_counts(self):
        def compile_with(content):
            run = Run(self.root)
            # pre_compile_script writes it; the compile loop copies build/*.app into .alpackages.
            for folder in ('build', 'project/other/.alpackages'):
                self.package(folder + '/ThirdParty.app', 'third', content)
            return run.compile('other')

        self.assertEqual(compile_with('old'), 'miss')
        self.assertEqual(compile_with('old'), 'hit')
        self.assertEqual(compile_with('new'), 'miss')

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

    # A dependency reached through a staged package

    def reaches_base_through(self, *app_deps, **more):
        self.w('project/other/app.json', manifest('other', *app_deps, **more))
        self.assertEqual(Run(self.root).all()[3], 'miss')
        self.assertEqual(Run(self.root).all()[3], 'hit')
        self.change_base()
        self.assertEqual(Run(self.root).all()[3], 'miss')

    def test_through_a_staged_package(self):
        self.package('symbols/Lib.app', 'id-lib', 'id-base')
        self.reaches_base_through('lib')

    def test_through_the_application_property(self):
        self.package('symbols/Application.app', APPLICATION, 'id-base')
        self.reaches_base_through(application='28.0.0.0')

    def test_through_a_package_with_an_application_property(self):
        self.package('symbols/Application.app', APPLICATION, 'id-base')
        self.package('symbols/Lib.app', 'id-lib', application='28.0.0.0')
        self.reaches_base_through('lib')

    def test_an_unreadable_package_makes_every_earlier_app_count(self):
        self.w('symbols/Broken.app', 'not a package')
        self.reaches_base_through()

    def test_a_dependency_nothing_knows_makes_every_earlier_app_count(self):
        self.reaches_base_through('nowhere')

    def test_python_3_10(self):
        self.w('site/sitecustomize.py', "import hashlib\nif hasattr(hashlib, 'file_digest'):\n    del hashlib.file_digest\n")
        self.assertEqual(Run(self.root, {'PYTHONPATH': os.path.join(self.root, 'site')}).all(), ['hit'] * 4)

    def test_a_truncated_entry_is_a_miss_and_is_replaced(self):
        cache = os.path.join(self.root, 'cache')
        for f in os.listdir(cache):
            if f.endswith('.app'):
                open(os.path.join(cache, f), 'w').close()
        self.assertEqual(Run(self.root).all(), ['miss'] * 4)
        self.assertEqual(Run(self.root).all(), ['hit'] * 4)

    def test_a_path_out_of_the_app_dir_in_al_source_is_never_stored(self):
        for literal in ("RDLCLayout = '../shared/x.rdlc';", "Scripts = 'a.js', 'src\\..\\..\\b.js';",
                        "WordLayout = 'C:\\layouts\\x.docx';", "StyleSheets = '/opt/x.css';"):
            self.w('project/other/src/a.al', 'report 1 other { %s }' % literal)
            self.assertEqual(Run(self.root).compile('other'), 'skip', literal)

    def test_dots_that_are_no_path_are_stored(self):
        self.w('project/other/app.json', manifest('other', description='Read more...', brief='Wait.../see'))
        self.w('project/other/src/a.al', "codeunit 1 other { // 1..5, Loading.../ \n Url := '../x'; Join(Base, 'a/../b'); }")
        self.assertEqual(Run(self.root).compile('other'), 'miss')

    def test_a_missing_or_empty_folder_is_never_stored(self):
        self.assertEqual(Run(self.root).compile('other', flags=('/assemblyprobingpaths:nowhere',)), 'skip')
        shutil.rmtree(os.path.join(self.root, 'tool'))
        self.assertEqual(Run(self.root).compile('other'), 'skip')
        self.w('tool/alc.dll', 'compiler')
        os.remove(os.path.join(self.root, 'symbols/System.app'))
        self.assertEqual(Run(self.root).compile('other'), 'skip')

    def test_a_package_behind_a_linked_folder_of_alpackages_counts(self):
        self.package('elsewhere/ThirdParty.app', 'third')
        os.makedirs(os.path.join(self.root, 'project/other/.alpackages'))
        os.symlink(os.path.join(self.root, 'elsewhere'), os.path.join(self.root, 'project/other/.alpackages/linked'))
        self.assertEqual(Run(self.root).compile('other'), 'miss')

    def test_a_package_in_a_subfolder_of_alpackages_counts(self):
        self.package('project/other/.alpackages/sub/ThirdParty.app', 'third')
        self.assertEqual(Run(self.root).compile('other'), 'miss')

    def test_a_changed_script_changes_every_key(self):
        for name in ('compiled-app-cache.py', '_bcapp.py'):
            shutil.copy(os.path.join(HERE, name), os.path.join(self.root, name))
        with open(os.path.join(self.root, 'compiled-app-cache.py'), 'a') as f:
            f.write('\n# changed\n')
        self.assertEqual(Run(self.root, script='compiled-app-cache.py').compile('other'), 'miss')

    def test_the_cache_name_differs_by_kind_of_job_and_bc_version(self):
        def names(version='28.1', **env):
            return dict(line.split('=', 1) for line in Run(self.root, env).call('names', '--bc-version', version).split('\n'))
        a, b = names(APP_DIRS='x'), names(APP_DIRS='y')
        self.assertNotEqual(a['prefix'], b['prefix'])
        self.assertEqual(a['any'], b['any'])
        self.assertEqual(a, names(APP_DIRS='x'))
        self.assertNotEqual(a['any'], names('27.5', APP_DIRS='x')['any'])
        for d in (a, b):
            self.assertTrue(d['prefix'].startswith(d['any']))

    def test_a_cache_of_another_kind_of_job_is_saved_under_its_own_name(self):
        run = Run(self.root)
        run.all()
        self.assertEqual(run.call('save-key', '--cache', 'cache', '--prefix', 'p-mine-', '--matched', 'p-mine-1-1-abc'), '')
        run = Run(self.root)
        run.all()
        self.assertRegex(run.call('save-key', '--cache', 'cache', '--prefix', 'p-mine-', '--matched', 'p-other-1-1-abc'),
                         '^[0-9a-f]{32}$')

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


def workflow():
    with open(WORKFLOW, encoding='utf-8') as f:
        return f.read()


def step(name):
    found = re.search(r'^      - name: %s\n.*?(?=^      (- name:|#)|\Z)' % re.escape(name), workflow(), re.M | re.S)
    assert found, 'no step %s' % name
    return found.group(0)


class Workflow(unittest.TestCase):
    """The shell of the compile step, run as it stands in the workflow, with a stand-in compiler."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = t.name
        for d in ('a', 'b'):
            write(self.p('project/%s/app.json' % d), manifest(d))
        write(self.p('tool/alc.dll'), 'compiler')
        package(self.p('symbols/System.app'), 'system')
        write(self.p('bin/AL'), '#!/bin/sh\nfor a; do case "$a" in /out:*) echo compiled > "${a#/out:}";; esac; done\n')
        os.chmod(self.p('bin/AL'), 0o755)
        os.makedirs(self.p('bc-linux/scripts'))
        for name in ('compiled-app-cache.py', '_bcapp.py'):
            shutil.copy(os.path.join(HERE, name), self.p('bc-linux/scripts/' + name))

    def p(self, rel):
        return os.path.join(self.root, rel)

    def compile_step(self):
        functions = ''.join(textwrap.dedent(m.group(0)) for m in
                            re.finditer(r'^ {10}(disable_app_cache|compile_dir|report_compiled_apps)\(\) \{\n.*?^ {10}\}\n', workflow(), re.M | re.S))
        shell = ('set -eo pipefail\napp_artifact_name() { echo "$1"; }\nALL_APP_DIRS=(a b)\nPP_FLAG=()\n' + functions +
                 'compile_dir a\ncompile_dir b\nreport_compiled_apps\necho "cache=$COMPILED_APP_CACHE"\n')
        shutil.rmtree(self.p('build'), ignore_errors=True)
        env = dict(os.environ, PATH=self.p('bin') + os.pathsep + os.environ['PATH'], COMPILED_APP_CACHE='save',
                   AL_TOOL_DIR=self.p('tool'), GITHUB_ENV=self.p('github_env'), EXTRA_SYMBOLS_ARTIFACT_NAME='')
        r = subprocess.run(['bash', '-c', shell], cwd=self.root, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.exists(self.p('build/b.app')))
        return r.stdout

    def assert_off(self, out):
        self.assertIn('::warning::', out)
        self.assertIn('cache=\n', out)
        with open(self.p('github_env')) as f:
            self.assertIn('COMPILED_APP_CACHE_OFF=true', f.read())

    def test_reuse(self):
        self.assertIn('>>> Compiling', self.compile_step())
        os.remove(self.p('compiled-app-cache/state.json'))
        for d in ('a', 'b'):  # a fresh checkout
            shutil.rmtree(self.p('project/%s/.alpackages' % d))
        out = self.compile_step()
        self.assertEqual(out.count('>>> Reusing'), 2)
        self.assertNotIn('::warning::', out)

    def test_a_crash_of_the_script_turns_the_cache_off(self):
        os.symlink('/nowhere', self.p('tool/dangling'))
        out = self.compile_step()
        self.assert_off(out)
        self.assertEqual(out.count('::warning::'), 1)

    def test_a_missing_script_turns_the_cache_off(self):
        os.remove(self.p('bc-linux/scripts/compiled-app-cache.py'))
        self.assert_off(self.compile_step())

    def test_a_failing_put_turns_the_cache_off(self):
        write(self.p('bc-linux/scripts/compiled-app-cache.py'),
              'import sys\nif sys.argv[1] == "put":\n    sys.exit("disk full")\nprint("miss")\n')
        self.assert_off(self.compile_step())

    def test_the_apps_of_an_earlier_job_are_reused_and_its_state_is_not(self):
        self.compile_step()
        write(self.p('compiled-app-cache/state.json'), '{"fixed": {"tool": "of another machine"}, "apps": [], "added": false}')
        write(self.p('compiled-app-cache/note.txt'), 'no entry')
        shutil.rmtree(self.p('project/a/.alpackages'))
        shutil.rmtree(self.p('project/b/.alpackages'))
        out = self.receive('success')
        self.assertIn('holds 2 apps', out)
        self.assertEqual([f for f in os.listdir(self.p('compiled-app-cache')) if not f.endswith('.app')], [])
        out = self.compile_step()
        self.assertEqual(out.count('>>> Reusing'), 2)
        self.assertIn('compiled apps: 2 reused, 0 compiled', out)

    def test_an_artifact_that_fits_no_app_is_a_warning(self):
        warning = '::warning::compiled apps: no app of artifact compiled-apps-base fits this job'
        with mock.patch.dict(os.environ, COMPILED_APPS_RECEIVED='compiled-apps-base'):
            self.assertIn(warning, self.compile_step())  # nothing in the folder fits: both compile
            os.remove(self.p('compiled-app-cache/state.json'))  # the next job
            shutil.rmtree(self.p('project/a/.alpackages'))  # a fresh checkout
            shutil.rmtree(self.p('project/b/.alpackages'))
            self.assertNotIn('::warning::', self.compile_step())  # everything reused
        self.assertIn('received=compiled-apps-base', self.receive('success'))
        self.assertIn('COMPILED_APPS_RECEIVED: ${{ steps.compiled-in.outputs.received }}\n',
                      step('Compile AL apps (no publish yet)'))

    def test_the_folder_to_upload_holds_only_the_apps_of_this_job(self):
        self.compile_step()
        os.remove(self.p('compiled-app-cache/state.json'))  # the next job
        mine = sorted(os.listdir(self.p('compiled-app-cache')))
        old = '%s-%s.app' % ('0' * 64, '1' * 64)
        write(self.p('compiled-app-cache/' + old), 'an earlier version of an app')
        shutil.rmtree(self.p('project/a/.alpackages'))  # a fresh checkout
        shutil.rmtree(self.p('project/b/.alpackages'))
        self.compile_step()
        os.remove(self.p('compiled-app-cache/state.json'))
        self.assertEqual(sorted(os.listdir(self.p('compiled-app-cache'))), mine)

    def test_a_job_without_the_artifact_compiles(self):
        for outcome, before in (('failure', False), ('success', False), ('success', True)):
            shutil.rmtree(self.p('compiled-app-cache'), ignore_errors=True)
            if before:  # a download that left something else
                write(self.p('compiled-app-cache/state.json'), '{}')
            out = self.receive(outcome)
            self.assertIn('::warning::compiled apps: artifact compiled-apps-base', out)
            self.assertFalse(os.path.exists(self.p('compiled-app-cache')))
            self.assertNotIn('received=', out)
        out = self.compile_step()
        self.assertEqual(out.count('>>> Compiling'), 2)
        self.assertIn('compiled apps: 0 reused, 2 compiled (a, b)', out)

    def receive(self, outcome):
        run = textwrap.dedent(step('Check the compiled apps of the earlier job').split('run: |\n', 1)[1])
        write(self.p('github_output'), '')
        env = dict(os.environ, OUTCOME=outcome, ARTIFACT='compiled-apps-base', GITHUB_OUTPUT=self.p('github_output'))
        r = subprocess.run(['bash', '-ec', run], cwd=self.root, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(self.p('github_output')) as f:
            return r.stdout + f.read()

    def test_bc_starts_once_and_after_the_compile_when_asked(self):
        text = workflow()
        early, late = step('Start BC on Linux (background)'), step('Start BC on Linux (after the compile)')
        self.assertIn('if: ${{ !inputs.start_bc_after_compile }}\n', early)  # whatever an artifact holds
        self.assertIn('if: ${{ inputs.start_bc_after_compile }}\n', late)
        self.assertEqual(early.split('working-directory')[1], late.split('working-directory')[1])
        order = [text.index('- name: ' + n) for n in (
            'Check the compiled apps of the earlier job', 'Start BC on Linux (background)', 'Compile AL apps (no publish yet)',
            'Start BC on Linux (after the compile)', 'Wait for BC healthy')]
        self.assertEqual(order, sorted(order))

    def test_a_late_start_removes_the_previous_stack_where_bc_would_have_started(self):
        down = step("Remove the previous job's BC containers (late start)")
        self.assertIn('if: ${{ inputs.start_bc_after_compile }}\n', down)
        self.assertIn('docker compose down --remove-orphans 2>/dev/null || true\n', down)
        text = workflow()
        order = [text.index('- name: ' + n) for n in (
            'Reserve the BC container stack on this machine', "Remove the previous job's BC containers (late start)",
            'Compile AL apps (no publish yet)')]
        self.assertEqual(order, sorted(order))

    def test_no_log_is_shown_when_this_job_did_not_start_bc(self):
        logs = step('BC logs (on failure)')
        self.assertIn('BC_START: ${{ steps.bc-start.outcome }} ${{ steps.bc-start-late.outcome }}\n', logs)
        run = textwrap.dedent(logs.split('run: |\n', 1)[1])
        write(self.p('bin/docker'), '#!/bin/sh\necho "log of an older job"\n')
        os.chmod(self.p('bin/docker'), 0o755)
        env = dict(os.environ, PATH=self.p('bin') + os.pathsep + os.environ['PATH'], BC_START='skipped skipped')
        r = subprocess.run(['bash', '-ec', run], cwd=self.root, env=env, capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (0, 'BC was not started: the job failed before that, so there is no BC log.\n'), r.stderr)
        self.assertIn("steps.bc-start.outcome != 'skipped' || steps.bc-start-late.outcome != 'skipped'",
                      step('Startup hook patch report'))

    def test_scripts_older_than_the_workflow_fail_at_the_checkout(self):
        check = step('Check that bc_linux_ref has the scripts of this workflow')
        self.assertLess(workflow().index(check), workflow().index('- name: Pre-compile script'))
        run = re.search(r'run: \|\n(.*)', check, re.S).group(1)
        r = subprocess.run(['bash', '-ec', textwrap.dedent(run)], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn('::error::bc_linux_ref', r.stdout)

    def test_the_hand_over_steps_cannot_fail_the_run(self):
        for name in ('Download the compiled apps of an earlier job', 'Upload the compiled apps for later jobs'):
            self.assertIn('continue-on-error: true', step(name), name)
        upload = step('Upload the compiled apps for later jobs')
        self.assertIn("env.COMPILED_APP_CACHE_OFF != 'true'", upload)
        self.assertIn('path: compiled-app-cache/*.app\n', upload)  # never state.json: it describes one job
        for name in ('compiled_apps_artifact', 'upload_compiled_apps'):  # each input alone turns the keys on
            self.assertIn('inputs.' + name, re.search(r'COMPILED_APP_CACHE: .*', step('Compile AL apps (no publish yet)')).group(0))

    def test_an_unknown_input_value_fails(self):
        run = textwrap.dedent(step('Check the compiled app cache input').split('run: |\n', 1)[1])
        for value, code in (('', 0), ('save', 0), ('restore', 0), ('true', 1)):
            r = subprocess.run(['bash', '-ec', run], env=dict(os.environ, COMPILED_APP_CACHE=value), capture_output=True)
            self.assertEqual(r.returncode, code, value)

    def test_no_cache_step_can_fail_the_run_and_save_is_guarded(self):
        for name in ('Name the compiled app cache', 'Restore the compiled apps of earlier runs',
                     'Key of the compiled apps', 'Save the compiled apps'):
            self.assertIn('continue-on-error: true', step(name), name)
        for event in ('pull_request_target', 'workflow_run', 'issue_comment'):
            self.assertIn("github.event_name != '%s'" % event, step('Key of the compiled apps'))
        self.assertIn("env.COMPILED_APP_CACHE_OFF != 'true'", step('Key of the compiled apps'))


if __name__ == '__main__':
    unittest.main()
