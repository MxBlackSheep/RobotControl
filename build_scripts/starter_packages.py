"""Stage the starter package sources from RobotControl's pinned Git tag."""
import argparse
import io
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.utils.data_paths import STARTER_PACKAGES

PIN = ROOT / 'starter_packages.tag'


def staged_packages():
    marker = STARTER_PACKAGES / PIN.name
    if not marker.is_file() or marker.read_bytes() != PIN.read_bytes():
        raise ValueError(f'Prepare {PIN.read_text().strip()} with build_scripts/starter_packages.py '
                         f'in a clean {STARTER_PACKAGES} folder.')
    return STARTER_PACKAGES


def prepare(checkout):
    tag = PIN.read_text().strip()
    content = subprocess.check_output(['git', 'archive', '--format=zip', f'refs/tags/{tag}'], cwd=checkout)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        folders = {name.split('/')[0] for name in archive.namelist()
                   if name.count('/') == 1 and name.endswith('/manifest.json')}
        if len(folders) != 5:
            raise ValueError(f'Expected five starter packages at {tag}, found {sorted(folders)}')
        files = {name: archive.read(name) for name in archive.namelist()
                 if name.partition('/')[0] in folders and not name.endswith('/')}
    files[PIN.name] = PIN.read_bytes()
    if STARTER_PACKAGES.exists():
        staged_packages()
        existing = {p.relative_to(STARTER_PACKAGES).as_posix(): p.read_bytes()
                    for p in STARTER_PACKAGES.rglob('*') if p.is_file()}
        if existing != files:
            raise ValueError(f'{STARTER_PACKAGES} differs from {tag}. Prepare a clean folder.')
    else:
        STARTER_PACKAGES.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=STARTER_PACKAGES.parent) as temp:
            staged = Path(temp) / 'packages'
            for name, data in files.items():
                path = staged / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            staged.rename(STARTER_PACKAGES)
    print(f'{tag}: {", ".join(sorted(folders))}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('checkout', type=Path, nargs='?', default=ROOT.parent / 'ShouLab-RC-Packages')
    try:
        prepare(parser.parse_args().checkout)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'{error}\n')
