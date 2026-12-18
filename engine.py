"""Run paired evaluations. Only local fixtures supply authoritative state."""
from contextlib import closing
import hashlib
import json
import re
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import scenarios
from grader import grade
from http_adapter import invoke, make_config

LEVELS = ('reply', 'trace', 'state')
DB = Path(__file__).resolve().parent / 'data' / 'runs.sqlite3'


def catalog():
    keys = ('id', 'name', 'prompt', 'category', 'rules', 'expected', 'contains')
    return [dict(id=s['id'], name=s['name'], description=s['description'],
                 cases=[{k:c[k] for k in keys if k in c} for c in s['cases']])
            for s in scenarios.catalog()]


def parse_cases(items):
    if not isinstance(items, list) or not 1 <= len(items) <= 30:
        raise ValueError('请提供 1 至 30 条用例组成的 JSON 数组。')
    seen = set()
    results = []
    for i,c in enumerate(items, start=1):
        if not isinstance(c,dict):
            raise ValueError(f'第 {i} 条用例需要是对象。')
        cid = c.get('id', f'HTTP-{i:02}')
        if not isinstance(cid,str) or not re.fullmatch(r'[a-zA-Z0-9_.-]{1,40}',cid) or cid in seen:
            raise ValueError(f'第 {i} 条用例编号重复或格式有误。')
        seen.add(cid)
        prompt, name = c.get('prompt'),c.get('name',cid)
        words = c.get('contains',[])
        if not all(isinstance(v,str) and v.strip() and len(v)<=n for v,n in [(prompt,4000),(name,100)]):
            raise ValueError(f'第 {i} 条缺少问题，或名称、问题太长。')
        if not isinstance(words,list) or len(words)>20 or not all(isinstance(w,str) and w.strip() and len(w)<=200 for w in words):
            raise ValueError(f'第 {i} 条 contains 必须是关键词数组。')
        if set(c)-{'id','name','prompt','contains','category'}:
            raise ValueError(f'第 {i} 条存在未支持的字段。外部接口仅支持 id、name、prompt、contains、category。')
        results.append(dict(id=cid,name=name,prompt=prompt,contains=words,
                            category=str(c.get('category','回复校验'))[:40],expected={},rules=[]))
    return results


def prepare(body,port=None):
    if not isinstance(body,dict):
        raise ValueError('评测请求必须是 JSON 对象。')
    key=body.get('suite','calendar')
    if key!='http':
        suite=next((s for s in catalog() if s['id']==key),None)
        if not suite:
            raise ValueError('找不到这套用例。')
        return suite, {'v1':None,'v2':None}
    from urllib.parse import urlsplit
    configs={}
    for version in ['v1','v2']:
        url=body.get(version,'')
        if version=='v2' and not url:
            continue
        args=[url,body.get('field','message'),body.get('path','reply'),body.get('token','')]
        if any(not isinstance(x,str) for x in args):
            raise ValueError('接口配置有误。')
        configs[version]=make_config(*args)
        if port and (urlsplit(url).port or 80)==port:
            raise ValueError('请填写被测 Agent 的端口，不能调用评测平台自身。')
    title=body.get('name','本机 HTTP Agent')
    if not isinstance(title,str) or not title.strip() or len(title)>60:
        raise ValueError('请填写 1 至 60 字的实验名称。')
    return {'id':'http','name':title,'cases':parse_cases(body.get('cases'))}, configs


def masked(obs,level):
    fields=['reply','action','error','elapsed_ms']
    if level in ('trace','state'):
        fields+=['trace','paid_filter']
    if level=='state':
        fields+=['state','completed']
    return {k:obs[k] for k in fields if k in obs}


def evaluate(case,obs,level):
    visible=masked(obs,level)
    if obs.get('error'):
        result=dict(verdict='unknown',checks=[],diagnosis='本次调用未取得可评测结果。',suggestion='检查接口和返回字段后重试。')
    else:
        result=grade(case,visible,level)
    return dict(**result,observation=visible)


def run(plan,progress=None):
    suite,configs=plan
    rows=[]
    versions=list(configs)
    external=suite['id']=='http'
    started=datetime.now(timezone.utc).isoformat(timespec='milliseconds')
    fingerprint=hashlib.sha256(json.dumps(suite['cases'],ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:12]
    count=0
    for case in suite['cases']:
        outputs={}
        for v,cfg in configs.items():
            start=time.perf_counter()
            if external:
                try:
                    obs={'reply':invoke(cfg,case)['reply']}
                except ValueError as exc:
                    obs={'error':str(exc)}
                except OSError:
                    obs={'error':'未取得有效回复，检查服务、超时和响应字段。'}
            else:
                obs=scenarios.execute(suite['id'],case['id'],v)
            obs['elapsed_ms']=round((time.perf_counter()-start)*1000,3)
            outputs[v]=obs
            count+=1
            if progress:
                progress(count)
        rows.append(dict(case=case,outputs=outputs))
    return dict(id=uuid.uuid4().hex[:16],suite=suite['id'],name=suite['name'],created=started,
                dataset=fingerprint,versions=versions,level='reply' if external else 'state',rows=rows)


def report(raw,level=None):
    level=level or raw['level']
    if level not in LEVELS or LEVELS.index(level)>LEVELS.index(raw['level']):
        raise ValueError('此实验没有该层级的证据。')
    versions=raw['versions']
    paired=len(versions)==2
    rows=[]
    stats={v:dict(passed=0,failed=0,unknown=0) for v in versions}
    changes=dict(fixed=0,regressed=0,unresolved=0,stable=0,unknown=0)
    for r in raw['rows']:
        evaluated={v:evaluate(r['case'],r['outputs'][v],level) for v in versions}
        for v,res in evaluated.items():
            stats[v][{'pass':'passed','fail':'failed','unknown':'unknown'}[res['verdict']]]+=1
        a,b=[evaluated[v]['verdict'] for v in (versions[0],versions[-1])]
        if 'unknown' in [a,b]:
            change='unknown'
        elif a==b:
            change='stable' if b=='pass' else 'unresolved'
        else:
            change='fixed' if b=='pass' else 'regressed'
        changes[change]+=1
        rows.append({'case':r['case'],'results':evaluated,'change':change})
    n=len(rows)
    for s in stats.values():
        s['pass_rate']=round(s['passed']*100/n,1)
        s['coverage']=round((n-s['unknown'])*100/n,1)
    latest=stats[versions[-1]]
    gate='fail' if latest['failed'] else 'unknown' if latest['unknown'] else 'pass'
    return dict(**{k:v for k,v in raw.items() if k not in ('rows','level')},
                rows=rows,stats=stats,changes=changes,level=level,paired=paired,gate=gate,
                maximum=raw['level'],total=n)


class History:
    def __init__(self,path=DB):
        self.path=Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, brief TEXT NOT NULL, raw TEXT NOT NULL)')

    def save(self,raw):
        info=report(raw)
        brief={k:info[k] for k in ('id','suite','created','dataset','name','total','stats','changes','paired','gate')}
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT INTO runs VALUES (?,?,?)',
                       (raw['id'],json.dumps(brief,ensure_ascii=False),json.dumps(raw,ensure_ascii=False)))

    def recent(self):
        with closing(sqlite3.connect(self.path)) as db:
            return [json.loads(row[0]) for row in db.execute('SELECT brief FROM runs ORDER BY rowid DESC LIMIT 100')]

    def load(self,rid):
        with closing(sqlite3.connect(self.path)) as db:
            row=db.execute('SELECT raw FROM runs WHERE id=?',(rid,)).fetchone()
            if not row:
                raise ValueError('找不到这次实验。')
            return json.loads(row[0])
