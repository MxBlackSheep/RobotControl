"""Verify a source stage against the file hashes recorded from the pinned archive."""
import hashlib
import json
from pathlib import Path

PIN = Path(__file__).resolve().parents[2] / 'shoulab_rc_packages.tag'


def verify_stage(stage, expected=None):
    try:
        if expected is None:
            expected = json.loads(stage.with_suffix('.sha256.json').read_bytes())
        if not isinstance(expected, dict) or expected.get(PIN.name) != hashlib.sha256(PIN.read_bytes()).hexdigest():
            raise ValueError(f'Missing or outdated file hashes for {PIN.read_text().strip()}')
        folders = {p.split('/')[0] for p in expected if p.count('/') == 1 and p.endswith('/manifest.json')}
        if len(folders) != 5:
            raise ValueError('Expected five manifests from ShouLab-RC-Packages in the file hashes')
        actual_folders = {p.name for p in stage.iterdir() if p.is_dir()}
        files = {p.relative_to(stage).as_posix(): p for p in stage.rglob('*') if p.is_file()}
        for kind, names in [('Missing folders', folders - actual_folders),
                            ('Unexpected folders', actual_folders - folders),
                            ('Missing files', expected.keys() - files.keys()),
                            ('Unexpected files', files.keys() - expected.keys())]:
            if names:
                raise ValueError(f'{kind}: {", ".join(sorted(names))}')
        for name, path in files.items():
            if hashlib.sha256(path.read_bytes()).hexdigest() != expected[name]:
                raise ValueError(f'Changed file: {name}')
    except (OSError, ValueError) as error:
        raise ValueError(f'{stage}: {error}. Run build_scripts/shoulab_rc_packages.py with a clean stage.') from error
