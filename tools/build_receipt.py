"""Bind a release executable to application sources, assets and TLS policy."""
import hashlib
import json
from pathlib import Path


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sources(root):
    paths = [p for p in (root / 'app').rglob('*') if p.is_file()
             and p.relative_to(root / 'app').parts[0] != 'runtime'
             and '__pycache__' not in p.relative_to(root / 'app').parts
             and p.suffix not in {'.pyc', '.pyo'}]
    paths.extend((root / 'licenses').glob('*.txt'))
    paths += [root / name for name in ('requirements-desktop.txt', 'requirements-build.txt',
              'tools/build_windows.py', 'tools/package_knowledge.py', 'tools/build_receipt.py', 'tools/privacy_guard.py',
              'tools/create_icon.py', 'tools/license_bundle.py', 'NOTICE.md', 'LICENSE', '.privacy-policy.json', 'packaging/windows-version.txt')]
    return {p.relative_to(root).as_posix(): sha(p) for p in sorted(paths)}


def write(root, dist=None):
    dist = dist or root / 'dist'
    import certifi
    value = {'exe_sha256': sha(dist / 'XidLens.exe'), 'sources': sources(root),
             'certifi_version': certifi.__version__, 'ca_sha256': sha(certifi.where())}
    (dist / 'build-receipt.json').write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')


def verify(root, dist=None):
    dist = dist or root / 'dist'
    import certifi
    from PyInstaller.archive.readers import CArchiveReader
    value = json.loads((dist / 'build-receipt.json').read_text(encoding='utf-8'))
    if value['sources'] != sources(root) or value['exe_sha256'] != sha(dist / 'XidLens.exe'):
        raise ValueError('Executable or source changed; rebuild before packaging')
    if tuple(map(int, value['certifi_version'].split('.'))) < (2026, 10, 19):
        raise ValueError('Build uses an outdated CA dependency')
    archive = CArchiveReader(str(dist / 'XidLens.exe'))
    entries = [name for name in archive.toc if name.replace('\\', '/') == 'certifi/cacert.pem']
    if len(entries) != 1:
        raise ValueError('Packaged CA set is missing or ambiguous')
    digest = hashlib.sha256(archive.extract(entries[0])).hexdigest()
    if digest != value['ca_sha256'] or digest != sha(certifi.where()):
        raise ValueError('Packaged CA set does not match the checked build')
