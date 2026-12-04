"""Local itinerary optimizer. No credentials or orders handled here."""
from dataclasses import dataclass, asdict
from datetime import datetime, date, timedelta, time
from itertools import product
import json, subprocess, sys, os, urllib.request, urllib.parse
from pathlib import Path
from time import monotonic
from collections import OrderedDict

# Shared short-lived cache; only public, read-only train data, no account credentials.
LIVE_CACHE=OrderedDict()
CACHE_LIMIT=180
ROOT=Path(__file__).resolve().parent
SEATS={'hard_seat':('硬座','1'),'hard_sleeper':('硬卧','3'),'soft_sleeper':('软卧','4'),'second_class':('二等座','O'),'first_class':('一等座','M')}
BEDS={'hard_sleeper','soft_sleeper'}

def dt(d,t): return datetime.combine(date.fromisoformat(d),time.fromisoformat(t))
def mins(t):
    h,m=map(int,t.split(':')); return h*60+m

def avail(v): return str(v)=='有' or (str(v).isdigit() and int(v)>0)
def price(v):
    try:
        x=float(str(v).replace('¥','').replace('￥','')); return x if 0<x<100000 else None
    except (ValueError,TypeError): return None

@dataclass(frozen=True)
class Leg:
    train:str; identity:str; origin:str; dest:str; dep:datetime; arr:datetime; seat:str; fare:float
    def data(self):
        return {**asdict(self),'dep':self.dep.isoformat(timespec='minutes'),'arr':self.arr.isoformat(timespec='minutes'),'seat_name':SEATS[self.seat][0]}

def night_minutes(a,b,start,end):
    total=0; day=a.date()-timedelta(days=1)
    while day<=b.date():
        s=datetime.combine(day,time.fromisoformat(start)); e=datetime.combine(day,time.fromisoformat(end))
        if e<=s: e+=timedelta(days=1)
        total+=max(0,(min(b,e)-max(a,s)).total_seconds()/60)
        day+=timedelta(days=1)
    return total

def evaluate(legs,p):
    total=sum(l.fare for l in legs); duration=(legs[-1].arr-legs[0].dep).total_seconds()/60
    night=night_minutes(legs[0].dep,legs[-1].arr,p['sleep_start'],p['sleep_end'])
    sleep=sum(night_minutes(l.dep,l.arr,p['sleep_start'],p['sleep_end']) for l in legs if l.seat in BEDS)
    changes=sum(a.identity!=b.identity for a,b in zip(legs,legs[1:])); switches=len(legs)-1-changes
    # Nighttime seat changes carry an additional disruption cost.
    interruptions=sum(night_minutes(b.dep,b.dep+timedelta(minutes=1),p['sleep_start'],p['sleep_end'])>0 for a,b in zip(legs,legs[1:]))
    score=total + p['hour_value']*duration/60 + p['sleep_penalty']*(night-sleep)/60 + 20*changes + 12*interruptions + 3*switches
    if total>p['budget'] or duration>p['max_hours']*60 or (p['require_bed'] and night-sleep>15): return None
    types={l.train[0] in 'GDC' for l in legs}
    return {'legs':[l.data() for l in legs],'fare':round(total,2),'hours':round(duration/60,2),'night_hours':round(night/60,2),'bed_hours':round(sleep/60,2),'transfers':changes,'seat_switches':switches,'mixed':len(types)>1,'score':round(score,2)}

class Live:
    def __init__(self,deep=False,adaptive=False):
        self.cache={}; self.warnings=[]; self.count=0; self.hits=0
        self.limit=24 if deep else 10
        self.deadline=monotonic()+(55 if deep else 22)
        self.failures=0; self.stopped=False; self.adaptive=adaptive
    def exhausted(self):
        if self.stopped: return True
        if self.failures>=(4 if self.adaptive else 2) or self.count>=self.limit or monotonic()>=self.deadline-1:
            self.stopped=True
            self.warnings.append('已达到本轮搜索时间、请求次数或连续失败上限；仅展示已核验方案，不代表全网最优。可使用深度搜索扩大范围。')
        return self.stopped
    def call(self,cmd,*args):
        key=(cmd,*args)
        if key in self.cache: return self.cache[key]
        now=monotonic()
        if key in LIVE_CACHE:
            ts,rows=LIVE_CACHE[key]
            if now-ts<(300 if cmd=='route' else 45):
                self.hits+=1; self.cache[key]=rows; LIVE_CACHE.move_to_end(key); return rows
            del LIVE_CACHE[key]
        if self.exhausted(): return []
        client=Path(os.environ.get('TRAIN_ASSISTANT',str(ROOT/'vendor'/'12306-train-assistant'/'client.py'))).resolve()
        if not client.is_file(): raise RuntimeError('请先运行 setup.py 安装上游购票助手')
        self.count+=1
        try:
            timeout=min(8,max(0.5,self.deadline-monotonic()))
            r=subprocess.run([sys.executable,str(client),'--timeout','4','--json',cmd,*args],cwd=client.parent,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout)
            if r.returncode: raise RuntimeError(f'{cmd} 查询失败（退出码 {r.returncode}）')
            data=json.loads(r.stdout)
            if not isinstance(data,dict) or not isinstance(data.get('rows'),list): raise RuntimeError('上游返回格式异常')
        except (subprocess.TimeoutExpired,ValueError,RuntimeError) as e:
            self.failures+=1; self.cache[key]=[]
            self.warnings.append(f'{cmd} 超时或失败；未核验区间不会作为可购方案。')
            if not self.adaptive and self.count==1 and cmd=='left-ticket':
                self.stopped=True
                self.warnings.append('首次12306查询失败，已停止后续查询，避免重复等待。请稍后重试或使用官方12306。')
            return []
        self.failures=0
        rows=data['rows']; self.cache[key]=rows
        LIVE_CACHE[key]=(monotonic(),rows); LIVE_CACHE.move_to_end(key)
        while len(LIVE_CACHE)>CACHE_LIMIT: LIVE_CACHE.popitem(last=False)
        return rows
    def tickets(self,a,b,d): return self.call('left-ticket','--date',d,'--from',a,'--to',b)
    def stops(self,row,a,b,d): return self.call('route','--train-no',row['train_no'],'--date',d,'--from',a,'--to',b)
    def transfer(self,a,b,d): return self.call('transfer-ticket','--date',d,'--from',a,'--to',b)

def exhausted(provider):
    return getattr(provider,'exhausted',lambda:False)()

def connection_days(arr, max_wait):
    end=arr+timedelta(hours=max_wait)
    return [arr.date().isoformat()]+([(arr.date()+timedelta(days=1)).isoformat()] if end.date()>arr.date() else [])

def options(rows,d,code=None,identity=None):
    out=[]
    for r in rows:
        if code and r.get('train_code')!=code: continue
        if not r.get('train_no'): continue
        # Include service origin date in identity to distinguish daily runs.
        ident=r['train_no']+'@'+str(r.get('start_train_date') or '')
        if identity and (not r.get('start_train_date') or ident!=identity): continue
        if r.get('can_web_buy')!='Y': continue
        try: dep=dt(d,r['start_time']); arr=dep+timedelta(minutes=mins(r['duration']))
        except (KeyError,ValueError,TypeError): continue
        if arr.strftime('%H:%M')!=r.get('arrive_time') or arr<=dep: continue
        for seat,(_,key) in SEATS.items():
            fare=price(r.get('ticket_price',{}).get(key))
            if avail(r.get(seat)) and fare is not None:
                out.append(Leg(r['train_code'],ident,r['from_station'],r['to_station'],dep,arr,seat,fare))
    return out

def safe(provider,fn,*args):
    try: return fn(*args)
    except Exception as e:
        msg=str(e); provider.warnings.append(msg[:180]); return []

def combine(groups,p,same=False):
    # Bound combinatorial search; no claim of global optimum.
    partial=[()]
    for group in groups:
        nxt=[]
        for prefix in partial:
            for b in group[:120]:
                if prefix:
                    a=prefix[-1]; gap=(b.dep-a.arr).total_seconds()/60
                    is_same=a.identity==b.identity and not a.identity.endswith('@')
                    if a.dest!=b.origin or gap<0 or gap>p['max_wait']*60: continue
                    if same and not is_same: continue
                    if is_same and gap>60: continue
                    if not is_same and gap<p['min_transfer']: continue
                nxt.append(prefix+(b,))
        if p.get('ai_match'):
            # In AI mode do not prune by the monetary comfort formula.
            # Bounded diversity across price, duration, sleep, and seat combination.
            measured=[]
            for ls in nxt:
                r=evaluate(ls,p)
                if r:
                    r['_path']=ls; measured.append(r)
            partial=[r['_path'] for r in diverse_candidates(measured,500)]
        else:
            partial=sorted(nxt,key=lambda ls:sum(l.fare for l in ls)+p['sleep_penalty']*sum(night_minutes(l.dep,l.arr,p['sleep_start'],p['sleep_end'])/60 for l in ls if l.seat not in BEDS))[:500]
        if not partial: break
    yield from partial

def offline_candidates(a,b,d,p):
    url='http://127.0.0.1:17890/api/search?'+urllib.parse.urlencode({'from':a,'to':b,'date':d,'seat':'auto'})
    with urllib.request.urlopen(url,timeout=25) as f: data=json.load(f)
    if not isinstance(data.get('routes'),list): raise RuntimeError('离线规划器返回异常')
    return data['routes'][:p['offline_limit']]

def diverse_candidates(rows,limit):
    # Sample multiple independent criteria, never just the old weighted score.
    if len(rows)<=limit: return list(rows)
    def signature(r):
        return ('mixed' if r['mixed'] else 'split' if r['seat_switches'] else 'transfer' if r['transfers'] else 'direct',
                tuple(l['seat'] for l in r['legs']))
    def departure(r): return r['legs'][0]['dep']
    def arrival(r): return r['legs'][-1]['arr']
    views=[lambda r:(r['fare'],r['hours']),lambda r:(r['hours'],r['fare']),
           lambda r:(r['night_hours']-r['bed_hours'],-r['bed_hours'],r['fare']),
           lambda r:(-r['bed_hours'],r['fare']),lambda r:(r['transfers'],r['seat_switches'],r['fare']),
           lambda r:(arrival(r),r['fare']),lambda r:(departure(r),r['fare'])]
    groups={}
    for r in rows: groups.setdefault(signature(r),[]).append(r)
    selected=[]; seen=set()
    def add(r):
        if id(r) not in seen and len(selected)<limit:
            seen.add(id(r)); selected.append(r)
    # Guarantee representation of route families before choosing more.
    for family in ('direct','split','transfer','mixed'):
        group=[r for r in rows if signature(r)[0]==family]
        if group:
            for fn in views[:5]: add(min(group,key=fn))
    for fn in views:
        for group in groups.values():
            if len(selected)>=limit: break
            add(min(group,key=fn))
    queues=[iter(sorted(rows,key=fn)) for fn in views]
    while len(selected)<limit and queues:
        remaining=[]
        for q in queues:
            for r in q:
                if id(r) not in seen:
                    add(r); remaining.append(q); break
        queues=remaining
    return selected

def plan(provider,a,b,d,p):
    direct=safe(provider,provider.tickets,a,b,d); paths=[(l,) for l in options(direct,d)]
    # Same train: inspect limited services and choose stops nearest sleep transition.
    if p['split']:
        def split_priority(row):
            # Prioritize sold-out and overnight trains rather than the earliest trains.
            try:
                dep=dt(d,row['start_time']); arr=dep+timedelta(minutes=mins(row['duration']))
                night=night_minutes(dep,arr,p['sleep_start'],p['sleep_end'])
            except Exception: night=0
            return (any(avail(row.get(k)) for k in SEATS) and row.get('can_web_buy')=='Y',-night)
        for row in sorted(direct,key=split_priority)[:p['train_limit']]:
            if exhausted(provider): break
            if not row.get('start_train_date'): continue
            stops=safe(provider,provider.stops,row,a,b,d); names=[s.get('station_name') for s in stops]
            orig=row.get('from_station'); dest=row.get('to_station')
            if orig not in names or dest not in names or names.index(orig)>=names.index(dest): continue
            mid=stops[names.index(orig)+1:names.index(dest)]
            def proximity(s):
                try:
                    x=mins(s['start_time']); return min(min(abs(x-mins(t)),1440-abs(x-mins(t))) for t in [p['sleep_start'],p['sleep_end']])
                except Exception: return 1440
            # Select closest bedtime and wake time first, plus midpoint if budget permits.
            for st in sorted(mid,key=proximity)[:p['split_limit']]:
                if exhausted(provider): break
                m=st['station_name']; ident=row['train_no']+'@'+row['start_train_date']
                first=options(safe(provider,provider.tickets,orig,m,d),d,row['train_code'],ident)
                for x in first:
                    days=connection_days(x.arr,1)
                    for dd in days:
                        second=options(safe(provider,provider.tickets,m,dest,dd),dd,row['train_code'],ident)
                        paths.extend(combine([[x],second],p,True))
    # Official two-leg proposals: verify exact stations, dates, identities and fares again.
    if p['transfer']:
        rows=safe(provider,provider.transfer,a,b,d)
        for r in rows[:p['transfer_limit']]:
            if exhausted(provider): break
            f,m,t=r.get('from_station'),r.get('middle_station'),r.get('to_station')
            if not all([f,m,t,r.get('first_leg_train_code'),r.get('second_leg_train_code')]): continue
            first=options(safe(provider,provider.tickets,f,m,d),d,r['first_leg_train_code'])
            for x in first:
                for dd in connection_days(x.arr,p['max_wait']):
                    second=options(safe(provider,provider.tickets,m,t,dd),dd,r['second_leg_train_code'])
                    paths.extend(combine([[x],second],p))
        # Extra user-selected hubs: enumerate both train classes, not just official recommendations.
        for m in p['hubs'][:3]:
            if exhausted(provider): break
            first=options(safe(provider,provider.tickets,a,m,d),d)
            for dd in sorted({dd for x in first for dd in connection_days(x.arr,p['max_wait'])}):
                second=options(safe(provider,provider.tickets,m,b,dd),dd)
                paths.extend(combine([first,second],p))
    if p['offline'] and not exhausted(provider):
        candidates=safe(provider,offline_candidates,a,b,d,p)
        for r in candidates:
            groups=[]
            for leg in r.get('legs',[]):
                # DepartMin is the absolute service-day minute in upstream schema.
                dd=(date.fromisoformat(d)+timedelta(days=int(leg['departMin'])//1440)).isoformat()
                groups.append(options(safe(provider,provider.tickets,leg['from'],leg['to'],dd),dd,leg['trainNo']))
            if groups and len(groups)<=4: paths.extend(combine(groups,p))
    unique={}
    for path in paths:
        if not path: continue
        if not p['mixed'] and len({l.train[0] in 'GDC' for l in path})>1: continue
        result=evaluate(path,p)
        if result:
            key=tuple((l.identity,l.origin,l.dest,l.dep,l.seat) for l in path); unique[key]=result
    results=sorted(unique.values(),key=lambda x:x['score'])
    # Retain distinct winning strategies alongside comprehensive ordering.
    winners={}
    for label,fn,filterfn in [('综合优先',lambda x:x['score'],lambda x:True),('最低票价',lambda x:x['fare'],lambda x:True),('最快到达',lambda x:x['hours'],lambda x:True),('睡眠优先',lambda x:(x['night_hours']-x['bed_hours'],x['score']),lambda x:True),('高普混搭',lambda x:x['score'],lambda x:x['mixed']),('同车接续',lambda x:x['score'],lambda x:x['seat_switches']>0)]:
        subset=[r for r in results if filterfn(r)]
        if subset: winners[label]=min(subset,key=fn)
    pool=diverse_candidates(list(unique.values()),80) if p.get('ai_match') else results[:30]
    return {'results':pool,'winners':winners,'queries':provider.count,'cache_hits':getattr(provider,'hits',0),'partial':getattr(provider,'stopped',False),'warnings':list(dict.fromkeys(provider.warnings)),'total':len(results)}

DEFAULT={'sleep_start':'23:00','sleep_end':'07:00','budget':1000,'max_hours':48,'hour_value':15,'sleep_penalty':80,'require_bed':False,'min_transfer':30,'max_wait':6,'split':True,'transfer':True,'mixed':True,'hubs':[],'offline':False,'train_limit':3,'split_limit':2,'transfer_limit':4,'offline_limit':3}

# Ordinary timetable / inventory query: no route search, no budget or seat filtering.
DIRECT_SEATS={
    'second_class':('二等座','O'),'first_class':('一等座','M'),
    'business':('商务座','A9'),'hard_seat':('硬座','1'),
    'hard_sleeper':('硬卧','3'),'soft_sleeper':('软卧','4'),
    'dynamic_sleeper':('动卧','F'),'soft_seat':('软座','2'),
    'no_seat':('无座','WZ'),'premium_first_class':('优选一等座','D'),
    'special_class':('特等座','P'),'deluxe_soft_sleeper':('高级软卧','6'),
    'second_class_compartment':('二等包座','S'),'other':('其他','H')
}

def direct_trains(provider,a,b,d):
    rows=provider.tickets(a,b,d)
    if not rows and getattr(provider,'failures',0):
        raise RuntimeError('12306接口未成功返回数据，请稍后重试。'+'；'.join(provider.warnings))
    out=[]
    for row in rows:
        seats=[]
        for field,(label,key) in DIRECT_SEATS.items():
            value=row.get(field)
            if value in (None,'','--','***'): continue
            fare=price((row.get('ticket_price') or {}).get(key))
            seats.append({'name':label,'availability':str(value),'fare':fare})
        out.append({'train':str(row.get('train_code') or ''),'origin':str(row.get('from_station') or ''),
                    'dest':str(row.get('to_station') or ''),'departure':str(row.get('start_time') or ''),
                    'arrival':str(row.get('arrive_time') or ''),'duration':str(row.get('duration') or ''),
                    'can_buy':row.get('can_web_buy')=='Y','seats':seats})
    return {'trains':sorted(out,key=lambda x:x['departure']),'queries':provider.count,
            'cache_hits':getattr(provider,'hits',0),'warnings':provider.warnings}
