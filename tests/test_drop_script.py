"""test_drop.sh with a stand-in compiler and app bundle: its folders only. Swift and the app do not run."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

from timeouts import scaled

ROOT = Path(__file__).resolve().parents[1]
# The stand-in binary records its two arguments and the patient folders that it was given.
COMPILER = '''#!/bin/bash
while [[ "$1" != -o ]]; do shift; done
printf '#!/bin/bash\\nprintf "%%s\\\\n" "$1" "$2" "$(ls "$1")" > "$SEEN"\\nexit "${FAIL:-0}"\\n' > "$2"
chmod +x "$2"
'''


@unittest.skipUnless(sys.platform == 'darwin', 'the script uses ditto and PlistBuddy')
class DropScriptTests(unittest.TestCase):
    def test_each_run_has_its_own_folder_and_removes_only_that(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('DICOM_TEST_TMPDIR')) as temporary:
            project = Path(temporary).resolve() / 'project with space'
            contents = project / 'build/DICOM Anonymizer 2.1.app/Contents'
            (contents / 'Resources').mkdir(parents=True)
            (contents / 'Info.plist').write_text('<plist version="1.0"><dict><key>CFBundleIdentifier</key><string>a</string></dict></plist>')
            (project / 'examples').mkdir()
            shutil.copy(ROOT / 'test_drop.sh', project)
            shutil.copy(ROOT / 'examples/generate_batch.py', project / 'examples')
            (project / 'toolchain.sh').write_text('SWIFT_COMPILER="$PROJECT_DIR/swiftc"\nSWIFT_FLAGS=(-O)\n')
            (project / 'swiftc').write_text(COMPILER)
            (project / 'python3').write_text(f'#!/bin/bash\nexec {shlex.quote(sys.executable)} -B "$@"\n')
            for name in ('swiftc', 'python3'):
                (project / name).chmod(0o755)
            # What the README example leaves behind.
            earlier = project / '.synthetic/input/kept.txt'
            earlier.parent.mkdir(parents=True)
            earlier.write_text('kept')
            seen = project / 'seen.txt'
            folders = []
            for status in (0, 0, 1):
                environment = dict(os.environ, PATH=f'{project}{os.pathsep}{os.environ["PATH"]}', SEEN=str(seen), FAIL=str(status))
                result = subprocess.run(['bash', str(project / 'test_drop.sh')], env=environment,
                                        capture_output=True, text=True, timeout=scaled(60))
                self.assertEqual(result.returncode, status, result.stderr)
                source, output, *patients = seen.read_text().splitlines()
                self.assertEqual(patients, ['00001', '00002'])
                folder = Path(source).parent
                self.assertEqual((folder.parent, Path(source).name, Path(output)),
                                 (project / '.synthetic', 'input', folder / 'output'))
                folders.append(folder)
                self.assertEqual(sorted(p.name for p in (project / '.synthetic').iterdir()), ['input'])
            self.assertEqual(len(set(folders)), 3)
            self.assertEqual(earlier.read_text(), 'kept')


if __name__ == '__main__':
    unittest.main()
