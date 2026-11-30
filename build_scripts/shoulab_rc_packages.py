"""Stage the ShouLab-RC-Packages sources from RobotControl's pinned Git tag."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.utils.data_paths import SHOULAB_RC_PACKAGES
from backend.utils.shoulab_rc_packages import PIN, verify_stage


def staged_packages():
    verify_stage(SHOULAB_RC_PACKAGES)
    return SHOULAB_RC_PACKAGES


def prepare(checkout):
    if checkout is None:
        common = subprocess.check_output(['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'],
                                         cwd=ROOT, text=True).strip()
        checkout = Path(common).parent.parent / 'ShouLab-RC-Packages'
    tag = PIN.read_text().strip()
    content = subprocess.check_output(['git', 'archive', '--format=zip', f'refs/tags/{tag}'], cwd=checkout)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        folders = {name.split('/')[0] for name in archive.namelist()
                   if name.count('/') == 1 and name.endswith('/manifest.json')}
        if len(folders) != 5:
            raise ValueError(f'Expected five packages from ShouLab-RC-Packages at {tag}, found {sorted(folders)}')
        files = {name: archive.read(name) for name in archive.namelist()
                 if name.partition('/')[0] in folders and not name.endswith('/')}
    files[PIN.name] = PIN.read_bytes()
    expected = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    SHOULAB_RC_PACKAGES.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=SHOULAB_RC_PACKAGES.parent) as temp:
        if SHOULAB_RC_PACKAGES.exists():
            verify_stage(SHOULAB_RC_PACKAGES, expected)
        else:
            staged = Path(temp) / 'packages'
            for name, data in files.items():
                path = staged / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            staged.rename(SHOULAB_RC_PACKAGES)
        record = Path(temp) / 'hashes.json'
        record.write_text(json.dumps(expected, sort_keys=True), encoding='utf-8')
        record.replace(SHOULAB_RC_PACKAGES.with_suffix('.sha256.json'))
    print(f'{tag}: {", ".join(sorted(folders))}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('checkout', type=Path, nargs='?')
    try:
        prepare(parser.parse_args().checkout)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'{error}\n')
