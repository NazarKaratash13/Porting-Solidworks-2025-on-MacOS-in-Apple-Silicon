"""tools/reverse/rea.sh on stub tools: no network, REA or Ghidra needed."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import re
import stat
import subprocess
import tarfile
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
        self.tools = self.state / 'tools'

    def stub(self, path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('#!/bin/sh\n' + body + '\n')
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def install(self):
        entry = self.state / 'node_modules/rea-agents/scripts/rea.mjs'
        entry.parent.mkdir(parents=True)
        entry.write_text('')
        (self.tools / 'ghidra/libexec/Ghidra').mkdir(parents=True)
        (self.tools / 'jdk/Contents/Home').mkdir(parents=True)
        # Prints what REA would receive.
        self.stub(self.tools / 'node/bin/node', 'printf "arg=%s\\n" "$@"\nenv')

    def downloads(self):
        """A copy of the launcher that pins small archives, served by a stub curl."""
        copy = self.root / 'reverse'
        copy.mkdir()
        for name in ('package.json', 'package-lock.json'):
            (copy / name).write_bytes((HERE / name).read_bytes())
        node = '#!/bin/sh\necho "ok   stub-doctor"\n'
        npm = ('#!/bin/sh\necho "$@" >> "$HOME/npm.log"\ncommand -v node >> "$HOME/npm.log"\n'
               'mkdir -p node_modules/rea-agents/scripts\n: > node_modules/rea-agents/scripts/rea.mjs\n')
        content = {
            'node': {'node-v24/bin/node': node, 'node-v24/bin/npm': npm},
            'jdk': {'jdk-25/Contents/Home/release': ''},
            'ghidra': {'ghidra/12.2/libexec/Ghidra/application.properties': ''},
        }
        text = SCRIPT.read_text()
        for name, files in content.items():
            archive = self.root / f'{name}.tar.gz'
            with tarfile.open(archive, 'w:gz') as tar:
                for path, body in files.items():
                    info = tarfile.TarInfo(path)
                    info.size, info.mode = len(body), 0o755
                    tar.addfile(info, io.BytesIO(body.encode()))
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            text, count = re.subn(rf'(?m)^{name}_sha=.*$', f'{name}_sha={digest}', text)
            self.assertEqual(count, 1)
        self.script = copy / 'rea.sh'
        self.script.write_text(text)
        self.stub(self.bin / 'uname', '[ "$1" = -s ] && echo Darwin || echo arm64')
        self.stub(self.bin / 'curl', '''for url; do :; done
echo "$url" >> "$HOME/curl.log"
while [ "$#" -gt 1 ]; do [ "$1" = -o ] && out=$2; shift; done
case $url in
  *ghcr.io/token*) echo '{"token":"anonymous"}' ;;
  *nodejs.org*) cp "$HOME/node.tar.gz" "$out" ;;
  *adoptium*) cp "$HOME/jdk.tar.gz" "$out" ;;
  *) cp "$HOME/ghidra.tar.gz" "$out" ;;
esac''')

    script = SCRIPT

    def run_script(self, *args, **extra):
        env = {'PATH': f'{self.bin}:/usr/bin:/bin', 'HOME': str(self.root),
               'SWRE_HOME': str(self.state), **extra}
        return subprocess.run(['bash', str(self.script), *args], env=env, text=True,
                              capture_output=True, check=False, timeout=30)

    def test_not_installed_names_the_setup_command(self):
        result = self.run_script('mcp')
        self.assertEqual(result.returncode, 1)
        self.assertIn('rea.sh setup', result.stderr)
        self.assertEqual(result.stdout, '')  # stdout belongs to the MCP protocol

    def test_setup_installs_private_tools_once(self):
        self.downloads()
        result = self.run_script('setup')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('ok   stub-doctor', result.stdout)
        self.assertTrue((self.tools / 'jdk/Contents/Home/release').is_file())
        self.assertTrue((self.tools / 'ghidra/libexec/Ghidra').is_dir())
        npm = (self.root / 'npm.log').read_text()
        self.assertIn('--ignore-scripts', npm)
        self.assertIn(str(self.tools / 'node/bin/node'), npm)
        self.assertEqual(list(self.state.glob('.setup.*')), [])
        logs = [(self.root / name).read_text() for name in ('curl.log', 'npm.log')]
        self.assertEqual(self.run_script('setup').returncode, 0)
        self.assertEqual([(self.root / name).read_text() for name in ('curl.log', 'npm.log')], logs)

    def test_setup_stops_on_a_wrong_hash_and_keeps_the_installed_tools(self):
        self.downloads()
        self.install()
        before = sorted(self.state.rglob('*'))
        (self.root / 'ghidra.tar.gz').write_bytes(b'changed')  # the last of the three
        result = self.run_script('setup')
        self.assertEqual(result.returncode, 1)
        self.assertIn('SHA-256', result.stderr)
        self.assertEqual(sorted(self.state.rglob('*')), before)
        self.assertFalse((self.root / 'npm.log').exists())

    def test_mcp_gets_private_tools_and_private_checkpoints(self):
        self.install()
        result = self.run_script('mcp')
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertIn('arg=mcp', lines)
        self.assertIn(f'GHIDRA_INSTALL_DIR={self.tools}/ghidra/libexec', lines)
        self.assertIn(f'JAVA_HOME={self.tools}/jdk/Contents/Home', lines)
        self.assertIn('REA_ANALYSIS_PROVIDER=ghidra', lines)
        checkpoints = self.state / 'checkpoints'
        self.assertIn(f'REA_GHIDRA_CHECKPOINT_DIR={checkpoints}', lines)
        self.assertEqual(stat.S_IMODE(checkpoints.stat().st_mode), 0o700)
        families = next(x for x in lines if x.startswith('REA_MCP_TOOL_FAMILIES=')).split('=')[1]
        self.assertFalse({'frida', 'browser', 'adb'} & set(families.split(',')))

    def test_explicit_settings_win(self):
        self.install()
        other = self.root / 'other'
        (other / 'Ghidra').mkdir(parents=True)
        result = self.run_script('mcp', GHIDRA_INSTALL_DIR=str(other), JAVA_HOME=str(other),
                                 GHIDRA_HEADLESS_MAXMEM='12G')
        self.assertIn(f'GHIDRA_INSTALL_DIR={other}', result.stdout.splitlines())
        self.assertIn(f'JAVA_HOME={other}', result.stdout.splitlines())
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
