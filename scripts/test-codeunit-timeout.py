#!/usr/bin/env python3
"""Self-test for the per-codeunit time limit: the reusable workflow's
`codeunit_timeout_minutes` input reaches every test runner, and the error of a
codeunit that hit the limit names it.

Run: python3 scripts/test-codeunit-timeout.py
"""

import importlib.util
import os
import re
import subprocess
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


altool = load('altool', 'run-tests-altool.py')
hybrid = load('hybrid', 'run-tests-hybrid.py')


def read(*parts):
    with open(os.path.join(HERE, *parts), encoding='utf-8') as f:
        return f.read()


class SilentHub:
    """A hub that accepts RunTests and then never answers."""

    def invoke(self, target, args):
        pass

    def next_frame(self, timeout=None):
        clock[0] += timeout
        raise TimeoutError('timed out waiting for WebSocket message')


clock = [0.0]


class Workflow(unittest.TestCase):
    def test_the_input_defaults_to_ten_minutes(self):
        text = read('..', '.github', 'workflows', 'bc-test-from-source.yml')
        block = re.search(r'^      codeunit_timeout_minutes:\n((?:        .*\n)+)', text, re.M)
        self.assertIsNotNone(block)
        self.assertIn('type: number\n', block.group(1))
        self.assertIn('default: 10\n', block.group(1))

    def test_every_runner_call_of_the_workflow_gets_the_input(self):
        text = read('..', '.github', 'workflows', 'bc-test-from-source.yml')
        calls = re.findall(r'^ +(?:python3 -u scripts/run-tests-(?:hybrid|altool)\.py|\./scripts/run-tests\.sh) \\\n'
                           r'(.*?)2>&1 \| tee', text, re.M | re.S)
        self.assertEqual(len(calls), 3)
        for call in calls:
            self.assertIn('--codeunit-timeout ${{ inputs.codeunit_timeout_minutes }} ', call)


class Scripts(unittest.TestCase):
    def test_hybrid_hands_the_limit_to_both_runners(self):
        args = mock.Mock(codeunit_timeout=20, company='', skip_publish=False)
        for leg in (hybrid._run_altool, hybrid._run_websocket):
            with mock.patch.object(hybrid.subprocess, 'run') as run:
                run.return_value = subprocess.CompletedProcess([], 0, '')
                leg(args, [1], 'junit.xml')
            cmd = run.call_args.args[0]
            self.assertEqual(cmd[cmd.index('--codeunit-timeout') + 1], '20', leg.__name__)

    def test_run_tests_sh_gives_the_limit_to_the_test_runner(self):
        text = read('run-tests.sh')
        self.assertIn('--codeunit-timeout) CODEUNIT_TIMEOUT_MIN="$2"; shift 2;;', text)
        self.assertIn('CODEUNIT_TIMEOUT_MIN=10\n', text)
        self.assertEqual(re.findall(r'^ +--codeunit-timeout (\S+) \\$', text, re.M),
                         ['"$CODEUNIT_TIMEOUT_MIN"'] * 3)


class ErrorText(unittest.TestCase):
    def hub_error(self, limit_seconds, overall_seconds):
        clock[0] = 0.0
        with mock.patch.object(altool.time, 'monotonic', lambda: clock[0]), \
                mock.patch.object(altool, '_hub_connect', return_value=(mock.Mock(), SilentHub())):
            runs = altool.run_codeunits_via_hub(
                [75664], 'http://localhost', 'BC', 7049, None, 'u', 'p', overall_seconds, limit_seconds)
        return runs[0].error

    def test_hub_names_the_codeunit_limit(self):
        self.assertEqual(self.hub_error(600, 1800),
                         'codeunit 75664: no answer within 10 minutes (codeunit timeout)')

    def test_hub_names_the_overall_limit_when_it_ends_first(self):
        self.assertEqual(self.hub_error(600, 300), 'codeunit 75664: no answer before the overall timeout')

    def cli_error(self, timeout_seconds, limit_seconds):
        with mock.patch.object(altool.subprocess, 'run',
                               side_effect=subprocess.TimeoutExpired('al', timeout_seconds)):
            return altool.run_codeunit('al', 75664, 'http://localhost', 'BC', 7049, None, {},
                                       timeout_seconds, limit_seconds).error

    def test_cli_names_the_limit_that_ended_the_wait(self):
        self.assertEqual(self.cli_error(1200, 1200),
                         'codeunit 75664: no answer within 20 minutes (codeunit timeout)')
        self.assertEqual(self.cli_error(30, 1200), 'codeunit 75664: no answer before the overall timeout')


if __name__ == '__main__':
    unittest.main()
