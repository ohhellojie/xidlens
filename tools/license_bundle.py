"""Collect redistributable notices for the standalone EXE and the portable ZIP."""
from importlib import metadata
from pathlib import Path
import json
import sys

# Explicit inputs only. Do not ship arbitrary files from a local licenses directory.
STATIC = (
    'XidLens-MIT-LICENSE.txt', 'PHOSPHOR-LICENSE.txt', 'LUCIDE-LICENSE.txt',
    'PCRE2-LICENSE.txt', 'WEBVIEW2-LICENSE.txt', 'WEBVIEW2-NOTICE.txt',
    'PROXY-TOOLS-LICENSE.txt', 'WERKZEUG-LICENSE.txt', 'DOMJSON-LICENSE.txt',
    'TCL-LICENSE.txt', 'NVIDIA-DRIVER-LICENSE.txt',
)
PYTHON_PACKAGES = (
    'pyinstaller', 'pywebview', 'pythonnet', 'clr_loader', 'cffi', 'pycparser',
    'typing_extensions', 'bottle', 'openpyxl', 'et_xmlfile', 'Pillow', 'certifi',
    'setuptools', 'packaging',
)
# The runtime imports selected vendored modules through setuptools.
VENDORED = ('backports.tarfile', 'importlib_metadata', 'jaraco.context',
            'jaraco.functools', 'jaraco.text', 'more_itertools', 'packaging',
            'tomli', 'wheel', 'zipp')


def distribution_notices(project):
    dist = metadata.distribution(project)
    found = False
    for item in dist.files or ():
        if not item.name.lower().startswith(('license', 'licence', 'copying', 'authors')):
            continue
        if '.dist-info' not in item.parts[0]:
            if project != 'setuptools' or item.parts[:2] != ('setuptools', '_vendor'):
                continue
            vendor = item.parts[2]
            if not vendor.endswith('.dist-info') or vendor.split('-')[0] not in VENDORED:
                continue
            folder = 'setuptools/vendor/' + vendor.removesuffix('.dist-info')
        else:
            folder = project
            if not item.name.lower().startswith('authors'):
                found = True
        yield folder + '/' + item.name, Path(dist.locate_file(item)).read_bytes()
    if not found:
        raise ValueError(f'No license text found for {project} {dist.version}')


def notices(root):
    files = {name: (root / 'licenses' / name).read_bytes() for name in STATIC}
    home = Path(sys.base_prefix)
    python_license = next((home / n for n in ('LICENSE.txt', 'LICENSE') if (home / n).is_file()), None)
    if not python_license:
        raise ValueError('Missing Python license')
    files['PYTHON-LICENSE.txt'] = python_license.read_bytes()
    files['TK-LICENSE.txt'] = (home / 'tcl/tk8.6/license.terms').read_bytes()
    for project in PYTHON_PACKAGES:
        for name, data in distribution_notices(project):
            if name in files:
                raise ValueError(f'Duplicate license path: {name}')
            files[name] = data
    modules = root / 'frontend/node_modules'
    for project in ('react', 'react-dom', 'scheduler'):
        files[project + '/LICENSE'] = (modules / project / 'LICENSE').read_bytes()
    vite = (modules / 'vite/LICENSE.md').read_text('utf-8').split('# Licenses of bundled dependencies')[0]
    files['vite/LICENSE.md'] = vite.encode('utf-8')
    return files


def bundled_text(root, files):
    sections = [(root / 'NOTICE.md').read_text('utf-8')]
    for project in (*PYTHON_PACKAGES, 'proxy_tools', 'pcre2'):
        version = metadata.version(project)
        sections.append(f'{project} {version}  https://pypi.org/project/{project}/{version}/#files')
    for project in ('react', 'react-dom', 'scheduler', 'vite'):
        package = root / 'frontend/node_modules' / project / 'package.json'
        version = json.loads(package.read_text('utf-8'))['version']
        sections.append(f'{project} {version}  https://www.npmjs.com/package/{project}/v/{version}')
    for name, data in sorted(files.items()):
        if not data.strip():
            raise ValueError(f'Empty license: {name}')
        sections.append(f'----- {name} -----\n\n' + data.decode('utf-8-sig'))
    return '\n\n'.join(sections).encode('utf-8')
