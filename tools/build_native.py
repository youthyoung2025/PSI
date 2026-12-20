"""Build the PSI Go core for Linux x86-64 or Windows x64, including SQLite and XLSX."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'native' / 'go'
DEST = ROOT / 'jxc_new' / 'native'
MANIFEST = DEST / 'manifest.json'


def build(target):
    windows = target == 'windows'
    if not windows and (sys.platform != 'linux' or platform.machine().lower() not in ('amd64', 'x86_64')):
        raise RuntimeError('Linux builds require an x86-64 Linux host')
    gcc = 'x86_64-w64-mingw32-gcc' if windows and sys.platform != 'win32' else 'gcc'
    env = dict(os.environ, CGO_ENABLED='1', GOOS=target, GOARCH='amd64', GOAMD64='v1',
               CC=os.getenv('PSI_CC_' + target.upper(), gcc), CGO_CFLAGS='-O3',
               GOWORK='off', GOPROXY='off', GOTOOLCHAIN='local')
    flags = '-s -w -extldflags=-Wl,--no-insert-timestamp' if windows else '-s -w'
    name = 'psi_core_' + target + '_x86_64' + ('.dll' if windows else '.so')
    DEST.mkdir(parents=True, exist_ok=True)
    records = json.loads(MANIFEST.read_bytes()) if MANIFEST.is_file() else {}
    with tempfile.TemporaryDirectory(dir=DEST) as tmp:
        binary = Path(tmp) / name
        subprocess.run(['go', 'build', '-trimpath', '-buildvcs=false', '-buildmode=c-shared',
                        '-ldflags', flags, '-o', str(binary), '.'], env=env, cwd=SRC, check=True)
        records[name] = hashlib.sha256(binary.read_bytes()).hexdigest()
        binary.replace(DEST / name)
        output = Path(tmp) / 'manifest.json'
        output.write_bytes((json.dumps(records, sort_keys=True, indent=2) + '\n').encode())
        output.replace(MANIFEST)
    print(name, records[name])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', choices=('windows', 'linux', 'both'),
                        default='windows' if sys.platform == 'win32' else 'linux')
    target = parser.parse_args().target
    for host in (('linux', 'windows') if target == 'both' else (target,)):
        build(host)
