"""Package only the EXE, instructions, and licenses; never runtime data."""
import hashlib
from pathlib import Path
import re
from runpy import run_path
import zipfile
from build_receipt import verify as verify_receipt
from privacy_guard import Guard
from license_bundle import notices, bundled_text

def main():
    root = Path(__file__).resolve().parent.parent
    exe = root/'dist/XidLens.exe'
    if not exe.is_file():
        raise SystemExit('Build dist/XidLens.exe first.')
    verify_receipt(root)
    version = run_path(str(root/'app/version.py'))['VERSION']
    resources = (root/'packaging/windows-version.txt').read_text(encoding='utf-8')
    if re.findall(r"StringStruct\('(?:FileVersion|ProductVersion)', '([^']+)'\)", resources) != [version, version]:
        raise SystemExit('The Windows executable resource version does not match the app version.')
    privacy = Guard(root)
    privacy.asset(exe.read_bytes(), exe.name)
    if privacy.errors:
        raise SystemExit('\n'.join(sorted(privacy.errors)))
    if not (root/'packaging/使用说明.txt').read_text(encoding='utf-8').splitlines()[0].endswith(f' v{version}'):
        raise SystemExit('The bundled instructions version does not match the package version.')
    out = root/'dist/release'
    out.mkdir(parents=True, exist_ok=True)
    import shutil
    files = {'XidLens.exe': exe,
             '使用说明.txt': root/'packaging/使用说明.txt',
             'LICENSE': root/'LICENSE', 'NOTICE.md': root/'NOTICE.md'}
    texts = notices(root)
    from PyInstaller.archive.readers import CArchiveReader
    bundle = CArchiveReader(str(exe))
    if (bundle.extract('LICENSE') != files['LICENSE'].read_bytes() or
            bundle.extract('THIRD-PARTY-LICENSES.txt') != bundled_text(root, texts)):
        raise ValueError('Packaged notices have changed. Rebuild before packaging.')
    shutil.copy2(exe, out/'XidLens.exe')
    archive = out/f'XidLens_v{version}_Windows_x64.zip'
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        for name, source in files.items():
            z.write(source, 'XidLens/'+name)
        for name, data in texts.items():
            z.writestr('XidLens/licenses/'+name, data)
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        assert z.read('XidLens/XidLens.exe') == exe.read_bytes()
        assert len(z.namelist()) == len(files) + len(texts)
    privacy.asset(archive.read_bytes(), archive.name)
    if privacy.errors:
        raise SystemExit('\n'.join(sorted(privacy.errors)))
    hashes = []
    for file in (out/'XidLens.exe', archive):
        with file.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        hashes.append(f'{digest}  {file.name}')
    (out/'SHA256SUMS.txt').write_text('\n'.join(hashes)+'\n', encoding='ascii')
    print(f'Release package verified: {archive.name}; {len(files) + len(texts)} files; no local runtime included')

if __name__ == '__main__':
    main()
