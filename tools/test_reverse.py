"""tools/reverse/rea.sh on stub node and Homebrew: no network, REA or Ghidra needed."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent / 'reverse'
SCRIPT = HERE / 'rea.sh'


class ReverseLauncherTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.state = self.root / 'private state'
        self.brew = self.root / 'brew'
        (self.brew / 'ghidra/libexec/Ghidra').mkdir(parents=True)
        (self.brew / 'openjdk@25/libexec/openjdk.jdk/Contents/Home').mkdir(parents=True)
        # "node -e" is the version check; any other call prints what REA would receive.
        self.stub('node', '[ "$1" = -e ] && exit "${NODE_CHECK:-0}"\nprintf "arg=%s\\n" "$@"\nenv')
        self.stub('brew', f'[ "$1" = --prefix ] && echo "{self.brew}/$2"')

    def stub(self, name, body):
        path = self.bin / name
        path.write_text('#!/bin/sh\n' + body + '\n')
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def install(self):
        entry = self.state / 'node_modules/rea-agents/scripts/rea.mjs'
        entry.parent.mkdir(parents=True)
        entry.write_text('')

    def run_script(self, *args, **extra):
        env = {'PATH': f'{self.bin}:/usr/bin:/bin', 'HOME': str(self.root),
               'SWRE_HOME': str(self.state), **extra}
        return subprocess.run(['bash', str(SCRIPT), *args], env=env, text=True,
                              capture_output=True, check=False, timeout=30)

    def test_not_installed_names_the_setup_command(self):
        result = self.run_script('mcp')
        self.assertEqual(result.returncode, 1)
        self.assertIn('rea.sh setup', result.stderr)
        self.assertEqual(result.stdout, '')  # stdout belongs to the MCP protocol

    def test_old_node_is_refused(self):
        self.install()
        result = self.run_script('mcp', NODE_CHECK='1')
        self.assertEqual(result.returncode, 1)
        self.assertIn('Node.js', result.stderr)

    def test_mcp_gets_homebrew_ghidra_and_private_checkpoints(self):
        self.install()
        result = self.run_script('mcp')
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertIn('arg=mcp', lines)
        self.assertIn(f'GHIDRA_INSTALL_DIR={self.brew}/ghidra/libexec', lines)
        self.assertIn(f'JAVA_HOME={self.brew}/openjdk@25/libexec/openjdk.jdk/Contents/Home', lines)
        self.assertIn('REA_ANALYSIS_PROVIDER=ghidra', lines)
        checkpoints = self.state / 'checkpoints'
        self.assertIn(f'REA_GHIDRA_CHECKPOINT_DIR={checkpoints}', lines)
        self.assertEqual(stat.S_IMODE(checkpoints.stat().st_mode), 0o700)
        families = next(x for x in lines if x.startswith('REA_MCP_TOOL_FAMILIES=')).split('=')[1]
        self.assertFalse({'frida', 'browser', 'adb'} & set(families.split(',')))

    def test_explicit_settings_win(self):
        self.install()
        result = self.run_script('mcp', GHIDRA_INSTALL_DIR='/opt/other', GHIDRA_HEADLESS_MAXMEM='12G')
        self.assertIn('GHIDRA_INSTALL_DIR=/opt/other', result.stdout.splitlines())
        self.assertIn('GHIDRA_HEADLESS_MAXMEM=12G', result.stdout.splitlines())

    def test_analyze_passes_an_absolute_path_and_rejects_a_missing_file(self):
        self.install()
        target = self.root / 'SLD Work' / 'panel.dll'
        target.parent.mkdir()
        target.write_bytes(b'MZ')
        result = self.run_script('analyze', str(target))
        self.assertIn(f'arg={target}', result.stdout.splitlines())
        self.assertEqual(self.run_script('analyze', str(target) + '.no').returncode, 1)

    def test_lock_pins_rea_from_the_npm_registry_with_hashes(self):
        wanted = json.loads((HERE / 'package.json').read_text())['dependencies']['rea-agents']
        packages = json.loads((HERE / 'package-lock.json').read_text())['packages']
        self.assertEqual(packages['node_modules/rea-agents']['version'], wanted)
        for name, entry in packages.items():
            if name:
                with self.subTest(name=name):
                    self.assertTrue(entry['resolved'].startswith('https://registry.npmjs.org/'))
                    self.assertTrue(entry['integrity'].startswith('sha512-'))


if __name__ == '__main__':
    unittest.main()
