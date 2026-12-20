"""Read and validate the Xid rules shipped with this version of XidLens."""
import hashlib
import json
import re
from pathlib import Path


def text(value,field,limit=50000):
    if not isinstance(value,str) or len(value)>limit:raise ValueError(f'{field}格式不正确')
    return value


def basename(value):return value.replace('\\','/').rsplit('/',1)[-1]


def validate(data):
    if not isinstance(data,dict) or not isinstance(data.get('codes'),dict):raise ValueError('JSON 缺少 codes 规则表')
    if not 1<=len(data['codes'])<=4096:raise ValueError('规则数量须为 1–4096 条')
    file=basename(text(data.get('file',''),'来源名称',512))
    digest=text(data.get('sha256',''),'SHA-256',64)
    if digest and not re.fullmatch('[a-fA-F0-9]{64}',digest):raise ValueError('SHA-256 格式不正确')
    codes={}
    for key,item in data['codes'].items():
        if not isinstance(key,str) or not re.fullmatch(r'0|[1-9][0-9]{0,4}',key) or not isinstance(item,dict):raise ValueError('Xid 编号或规则格式不正确')
        row=item.get('row')
        if row is not None and (type(row) is not int or row<1):raise ValueError(f'Xid {key} 来源行号不正确')
        actions=item.get('actions',[])
        if not isinstance(actions,list) or len(actions)>16:raise ValueError(f'Xid {key} 建议格式不正确')
        parsed=[]
        for action in actions:
            if not isinstance(action,dict):raise ValueError(f'Xid {key} 建议格式不正确')
            parsed.append({name:text(action.get(name,''),'建议') for name in ('key','label','text')})
        codes[key]={'title':text(item.get('title',''),'标题'), 'description':text(item.get('description',''),'说明'),
                    'actions':parsed,'symbol':text(item.get('symbol',''),'符号'),
                    'sheet':text(item.get('sheet',''),'工作表',256),'row':row,
                    'association154':text(item.get('association154',''),'关联说明')}
        architectures=item.get('architectures',{})
        if not isinstance(architectures,dict) or len(architectures)>100 or any(not isinstance(k,str) or not isinstance(v,(str,int,float,bool,type(None))) for k,v in architectures.items()):raise ValueError('架构字段格式不正确')
        codes[key]['architectures']=architectures
    result={'file':file,'sha256':digest.lower(),'codes':codes}
    if data.get('sourceUrl'):
        url=text(data['sourceUrl'],'来源链接',2048)
        if url!='https://docs.nvidia.com/deploy/xid-errors/analyzing-xid-catalog.html':raise ValueError('来源链接不受支持')
        result.update(sourceUrl=url,provider='NVIDIA',language='en')
    if data.get('sourceSha256'):result['sourceSha256']=text(data['sourceSha256'],'来源 SHA-256',64)
    if data.get('importFile'):result['importFile']=basename(text(data['importFile'],'导入文件',512))
    return result


def unique_pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError('JSON 包含重复字段或 Xid 编号')
        result[key]=value
    return result


def read_json(raw):
    try:return json.loads(raw.decode('utf-8-sig'),object_pairs_hook=unique_pairs,parse_constant=lambda _: (_ for _ in ()).throw(ValueError('JSON 含无效数值')))
    except (UnicodeError,RecursionError,json.JSONDecodeError) as exc:raise ValueError('JSON 文件格式不正确') from exc


def bundled_catalog():
    raw = (Path(__file__).resolve().parent / 'xid_catalog.json').read_bytes()
    data = validate(read_json(raw))
    return data, hashlib.sha256(raw).hexdigest()


DEFAULT, BUNDLED_SHA256 = bundled_catalog()
