"""Validate and serve the read-only bilingual references bundled with XidLens."""
import copy
from datetime import date
from pathlib import Path
import re
from urllib.parse import urlparse
from catalog import read_json, validate as validate_catalog, text

KINDS=('xid','manual')
MAX_PACKAGE=10*1024*1024


def source_url(value):
    text(value,'来源链接',2048)
    url=urlparse(value)
    if url.scheme!='https' or url.username or url.password or url.port not in (None,443):raise ValueError('来源链接无效')
    if url.hostname!='docs.nvidia.com' and not (url.hostname=='github.com' and url.path.startswith('/NVIDIA/')):
        raise ValueError('来源链接无效')
    return value


def strings(value,maximum=128):
    if not isinstance(value,list) or len(value)>maximum:raise ValueError('资料列表无效')
    return [text(v,'资料文本') for v in value]


def parse_table(table):
    rows=table['rows']
    if not isinstance(rows,list) or len(rows)>256:raise ValueError('手册表格无效')
    head=strings(table['head'],8)
    if not 2<=len(head)<=8:raise ValueError('手册表格无效')
    parsed_rows=[strings(r,len(head)) for r in rows]
    if any(len(r)!=len(head) for r in parsed_rows):raise ValueError('手册表格无效')
    return {'title':text(table['title'],'表格标题'),'head':head,'rows':parsed_rows}


def parse_topics(topics,refs):
    if not isinstance(topics,list) or not 1<=len(topics)<=128:raise ValueError('手册目录无效')
    ids=set();parsed=[]
    for t in topics:
        key=text(t['id'],'主题编号',64)
        if not re.fullmatch(r'[a-zA-Z0-9_-]+',key) or key in ids:raise ValueError('主题编号无效')
        ids.add(key)
        item={k:text(t[k],k,50000) for k in ('id','group','title','sub','scope')}
        for k in ('refs','related','next'):item[k]=strings(t[k])
        if not set(item['refs'])<=set(refs):raise ValueError('主题来源缺失')
        if any(not re.fullmatch(r'\d{1,5}',c) for c in item['related']):raise ValueError('关联 Xid 无效')
        steps=t['steps']
        if not isinstance(steps,list) or not 1<=len(steps)<=64:raise ValueError('排查步骤缺失')
        item['steps']=[strings(s,2) for s in steps]
        if any(len(s)!=2 for s in item['steps']):raise ValueError('排查步骤无效')
        if 'note' in t:item['note']=text(t['note'],'补充说明')
        if 'extracts' in t:
            item['extracts']=strings(t['extracts'])
            if any(not re.fullmatch(r'\d{1,5}',c) for c in item['extracts']):raise ValueError('详细说明编号无效')
        if 'branches' in t:
            if not isinstance(t['branches'],list) or not 1<=len(t['branches'])<=32:raise ValueError('分支无效')
            item['branches']=[{k:text(b.get(k,''),k) for k in ('label','title','text','code','extra')} for b in t['branches']]
            if any(not re.fullmatch(r'\d{1,5}',b['code']) for b in item['branches']):raise ValueError('分支编号无效')
        if 'table' in t:
            item['table']=parse_table(t['table'])
        if 'tables' in t:
            if not isinstance(t['tables'],list) or not 1<=len(t['tables'])<=8:raise ValueError('手册表格无效')
            item['tables']=[parse_table(tb) for tb in t['tables']]
        if 'commands' in t:
            if not isinstance(t['commands'],list) or len(t['commands'])>32:raise ValueError('命令示例无效')
            item['commands']=[{k:text(c[k],k) for k in ('title','code','note')} for c in t['commands']]
        if 'figures' in t:
            if not isinstance(t['figures'],list) or not 1<=len(t['figures'])<=16:raise ValueError('手册图示无效')
            parsed_figures=[]
            for fig in t['figures']:
                if not isinstance(fig,dict):raise ValueError('手册图示无效')
                fid=text(fig['id'],'图示编号',64)
                if not re.fullmatch(r'[a-zA-Z0-9_-]+',fid):raise ValueError('图示编号无效')
                step_idx=fig.get('step')
                if type(step_idx) is not int or not 0<=step_idx<len(item['steps']):raise ValueError('图示步骤无效')
                parsed_figures.append({'id':fid,'step':step_idx,'caption':text(fig.get('caption',''),'图示说明',512)})
            item['figures']=parsed_figures
        parsed.append(item)
    if any(not set(t['next'])<=ids for t in parsed):raise ValueError('后续主题缺失')
    return parsed


def validate(raw,kind):
    if kind not in KINDS or len(raw)>MAX_PACKAGE:raise ValueError('资料包无效')
    data=read_json(raw)
    if not isinstance(data,dict) or type(data.get('schema')) is not int or data['schema']!=1 or data.get('kind')!=kind:raise ValueError('资料包格式不兼容')
    version=data.get('version','')
    if not isinstance(version,str) or not re.fullmatch(r'\d{1,4}\.\d{1,4}\.\d{1,4}',version):raise ValueError('资料版本无效')
    stamp=data.get('updatedAt','')
    if not isinstance(stamp,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',stamp):raise ValueError('资料日期无效')
    date.fromisoformat(stamp)
    refs=data.get('sources')
    if not isinstance(refs,list) or not 1<=len(refs)<=32:raise ValueError('资料来源缺失')
    sources=[{'title':text(r['title'],'来源名称',256),'url':source_url(r['url'])} for r in refs]
    content=data.get('content')
    if not isinstance(content,dict):raise ValueError('资料内容无效')
    if kind=='xid':
        cn,en=validate_catalog(content['cn']),validate_catalog(content['en'])
        if set(cn['codes'])!=set(en['codes']):raise ValueError('中英文条目不一致')
        unused=strings(content['unused'],4096)
        if not set(unused)<=set(cn['codes']):raise ValueError('未使用条目无效')
        tables={}
        for name in ('Xid 144-150 Decode','Customer User Guide'):
            rows=content['extra'][name]
            if not isinstance(rows,list) or not 1<=len(rows)<=4096:raise ValueError('解码表无效')
            tables[name]=[strings(row,32) for row in rows]
        content={'cn':cn,'en':en,'unused':unused,'extra':tables}
    else:
        refs=content['sources']
        if not isinstance(refs,dict) or not 1<=len(refs)<=64:raise ValueError('手册来源无效')
        refs={text(k,'来源编号',64):[text(v[0],'来源名称',256),source_url(v[1])] for k,v in refs.items() if isinstance(v,list) and len(v)==2}
        if not refs:raise ValueError('手册目录无效')
        parsed=parse_topics(content['topics'],refs)
        out={'topics':parsed,'sources':refs}
        if 'en' in content:
            en_topics=parse_topics(content['en'],refs)
            if [t['id'] for t in en_topics]!=[t['id'] for t in parsed]:raise ValueError('中英文主题不一致')
            out['en']=en_topics
        content=out
    result={'schema':1,'kind':kind,'version':version,'updatedAt':stamp,'publisher':'XidLens','sources':sources,'content':content}
    for field in ('license','notice'):
        if field in data:result[field]=text(data[field],field,256)
    if 'scope' in data:result['scope']=text(data['scope'],'适用范围',256)
    return result


def checked(raw,kind):
    try:return validate(raw,kind)
    except (ValueError,KeyError,TypeError,IndexError,AttributeError,OverflowError,RecursionError) as exc:
        raise ValueError('资料包格式无效或不兼容') from exc


class KnowledgeStore:
    def __init__(self):
        folder = Path(__file__).resolve().parent / 'knowledge'
        self.data = {kind: checked((folder / (kind + '.json')).read_bytes(), kind) for kind in KINDS}

    def status(self):
        return {kind: {'version': pack['version'], 'updatedAt': pack['updatedAt'],
                       'sources': copy.deepcopy(pack['sources']), 'origin': '内置',
                       'state': {'state': 'current', 'message': '内置 · 随软件更新'}}
                for kind, pack in self.data.items()}

    def content(self):
        return {'packages': copy.deepcopy(self.data), 'status': self.status()}
