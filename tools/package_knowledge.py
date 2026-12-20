"""Validate and package a JSON reference release."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
from knowledge import checked


def release_package(path,kind):
    pack=checked(path.read_bytes(),kind)
    if pack.get('license')!='AGPL-3.0-only' or not pack.get('notice'):
        raise ValueError('Missing project license or attribution. Review the rights to this material before packaging.')
    if kind=='xid':
        for language in ('cn','en'):
            catalog=pack['content'][language]
            if not catalog['file'].startswith('XidLens ') or any(
                    item['sheet'] or item['row'] is not None for item in catalog['codes'].values()):
                raise ValueError('External workbooks are for local use and cannot be packaged as the project index.')
    return pack


def main():
    from privacy_guard import Guard
    parser=argparse.ArgumentParser()
    parser.add_argument('kind',choices=('xid','manual'))
    parser.add_argument('--input',type=Path)
    parser.add_argument('--output',type=Path,default=ROOT/'dist/knowledge')
    args=parser.parse_args()
    pack=release_package(args.input or ROOT/'app/knowledge'/(args.kind+'.json'),args.kind)
    args.output.mkdir(parents=True,exist_ok=True)
    name='XidLens-'+args.kind+'.json';raw=(json.dumps(pack,ensure_ascii=False,indent=2)+'\n').encode('utf-8')
    privacy=Guard(ROOT)
    privacy.text(raw,name)
    if privacy.errors:
        raise SystemExit('\n'.join(sorted(privacy.errors)))
    (args.output/name).write_bytes(raw)
    (args.output/(args.kind+'-SHA256SUMS.txt')).write_text(hashlib.sha256(raw).hexdigest()+'  '+name+'\n',encoding='ascii')
    print('Validated reference package:',name)
    print('Release tag: knowledge-'+args.kind+'-v'+pack['version'])


if __name__=='__main__':main()
