"""Build a portable Windows GUI executable without machine-specific paths."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import importlib.metadata
from create_icon import create_icon
from build_receipt import write as write_receipt
from privacy_guard import Guard
from package_knowledge import release_package
from license_bundle import bundled_text, notices

def main():
    if sys.platform != 'win32':
        raise SystemExit('Build this executable on Windows.')
    root = Path(__file__).resolve().parent.parent
    privacy = Guard(root)
    privacy.tracked()
    privacy.bundle_inputs()
    if privacy.errors:
        raise SystemExit('\n'.join(sorted(privacy.errors)))
    if tuple(map(int, importlib.metadata.version('certifi').split('.'))) < (2026, 10, 19):
        raise SystemExit('certifi 2026.10.19 or newer is required; reinstall requirements-build.txt.')
    ap = argparse.ArgumentParser()
    ap.add_argument('--catalog', type=Path, default=root/'app/xid_catalog.json')
    ap.add_argument('--preview', action='store_true',
                    help='Build in dist/preview, leaving the release executable and receipt intact.')
    ap.add_argument('--local-bilingual', action='store_true',
                    help='Build the pinned historical bilingual edition for local use only.')
    args = ap.parse_args()
    if args.local_bilingual and args.preview:
        ap.error('Choose one build target.')
    dist = root / ('dist/preview' if args.preview else 'dist')
    if args.local_bilingual:
        dist = root/'dist/bilingual'
    if not args.catalog.is_file():
        ap.error('Catalog file not found')
    if not args.preview and args.catalog.resolve() != (root/'app/xid_catalog.json').resolve():
        ap.error('Use --preview for local rule files. Release builds use the bundled catalog.')
    if args.local_bilingual:
        from knowledge import checked
        for kind, digest in (
            ('xid', 'f0dc8007f40a047c8c43dd0d4013f7651b6934b219f080921d635885e72fed57'),
            ('manual', 'd011b5c478304def0d569bb8ffddb0fcc80fdb8b90040399304e669f43907de8'),
        ):
            raw = (root/'app/knowledge'/(kind+'.json')).read_bytes()
            if hashlib.sha256(raw).hexdigest() != digest:
                ap.error(f'Unexpected historical {kind} reference')
            checked(raw, kind)
            if kind == 'xid':
                bundled = json.loads(raw)
    else:
        bundled = release_package(root/'app/knowledge/xid.json', 'xid')
        release_package(root/'app/knowledge/manual.json', 'manual')
    if not args.preview and json.loads(args.catalog.read_bytes()) != bundled['content']['cn']:
        ap.error('The release parser catalog must match the bundled XidLens index.')
    env = os.environ.copy()
    env['PYINSTALLER_CONFIG_DIR'] = str(root/'build/pyinstaller-cache')
    icon = root/'build/XidLens.ico'
    create_icon(icon)
    command = [sys.executable, '-m', 'PyInstaller', '--onefile', '--windowed', '--noupx',
               '--clean', '--noconfirm', '--name', 'XidLens', '--icon', str(icon),
               '--version-file', str(root/'packaging/windows-version.txt'), '--distpath', str(dist),
               '--workpath', str(root/'build/pyinstaller'), '--specpath', str(root/'build'),
               '--paths', str(root/'app'),
               '--hidden-import', 'webview.platforms.edgechromium',
               '--exclude-module', 'webview.platforms.qt',
               '--exclude-module', 'webview.platforms.cef',
               '--exclude-module', 'numpy', '--exclude-module', 'lxml',
               '--exclude-module', 'cryptography', '--exclude-module', 'bcrypt',
               '--exclude-module', 'markupsafe', '--exclude-module', 'jinja2',
               '--exclude-module', 'PyQt5', '--exclude-module', 'PySide6']
    command += ['--add-data', f'{root/"app/logo.png"}:.']
    command += ['--add-data', f'{root/"app/web"}:web', '--add-data', f'{root/"app/knowledge/xid.json"}:knowledge',
                '--add-data', f'{root/"app/knowledge/manual.json"}:knowledge']
    # A stage preserves the expected filename for optional local catalogs.
    import shutil
    stage = root/'build/catalog'
    stage.mkdir(parents=True, exist_ok=True)
    shutil.copy2(args.catalog, stage/'xid_catalog.json')
    legal = stage/'THIRD-PARTY-LICENSES.txt'
    legal.write_bytes(bundled_text(root, notices(root)))
    command += ['--add-data', f'{legal}:.', '--add-data', f'{stage/"xid_catalog.json"}:.',
                '--add-data', f'{root/"LICENSE"}:.', str(root/'app/main.py')]
    subprocess.run(command, cwd=root, env=env, check=True)
    privacy.asset((dist/'XidLens.exe').read_bytes(), 'XidLens.exe')
    if privacy.errors:
        raise SystemExit('\n'.join(sorted(privacy.errors)))
    write_receipt(root, dist)

if __name__ == '__main__':
    main()
