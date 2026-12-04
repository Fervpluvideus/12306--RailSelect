"""Local itinerary optimizer. No credentials or orders handled here."""
from dataclasses import dataclass, asdict
from datetime import datetime, date, timedelta, time
from itertools import product
import json, subprocess, sys, os, urllib.request, urllib.parse
from pathlib import Path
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
    def __init__(self): self.cache={}; self.warnings=[]; self.count=0; self.limit=36
    def call(self,cmd,*args):
        key=(cmd,*args)
        if key in self.cache: return self.cache[key]
        if self.count>=self.limit: raise RuntimeError('本轮查询预算已用完，搜索非穷尽')
        client=Path(os.environ.get('TRAIN_ASSISTANT',str(ROOT/'vendor'/'12306-train-assistant'/'client.py'))).resolve()
        if not client.is_file(): raise RuntimeError('请先运行 setup.py 安装上游购票助手')
        self.count+=1
        r=subprocess.run([sys.executable,str(client),'--json',cmd,*args],cwd=client.parent,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=40)
        if r.returncode: raise RuntimeError(f'{cmd} 查询失败（退出码 {r.returncode}）')
        data=json.loads(r.stdout)
        if not isinstance(data,dict) or not isinstance(data.get('rows'),list): raise RuntimeError('上游返回格式异常')
        self.cache[key]=data['rows']; return data['rows']
    def tickets(self,a,b,d): return self.call('left-ticket','--date',d,'--from',a,'--to',b)
    def stops(self,row,a,b,d): return self.call('route','--train-no',row['train_no'],'--date',d,'--from',a,'--to',b)
    def transfer(self,a,b,d): return self.call('transfer-ticket','--date',d,'--from',a,'--to',b)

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
        partial=sorted(nxt,key=lambda ls:sum(l.fare for l in ls)+p['sleep_penalty']*sum(night_minutes(l.dep,l.arr,p['sleep_start'],p['sleep_end'])/60 for l in ls if l.seat not in BEDS))[:500]
        if not partial: break
    yield from partial

def offline_candidates(a,b,d,p):
    url='http://127.0.0.1:17890/api/search?'+urllib.parse.urlencode({'from':a,'to':b,'date':d,'seat':'auto'})
    with urllib.request.urlopen(url,timeout=25) as f: data=json.load(f)
    if not isinstance(data.get('routes'),list): raise RuntimeError('离线规划器返回异常')
    return data['routes'][:p['offline_limit']]

def plan(provider,a,b,d,p):
    direct=safe(provider,provider.tickets,a,b,d); paths=[(l,) for l in options(direct,d)]
    # Same train: inspect limited services and choose stops nearest sleep transition.
    if p['split']:
        for row in direct[:p['train_limit']]:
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
                m=st['station_name']; ident=row['train_no']+'@'+row['start_train_date']
                first=options(safe(provider,provider.tickets,orig,m,d),d,row['train_code'],ident)
                for x in first:
                    md=x.arr.date().isoformat(); days=[md,(x.arr.date()+timedelta(days=1)).isoformat()]
                    for dd in days:
                        second=options(safe(provider,provider.tickets,m,dest,dd),dd,row['train_code'],ident)
                        paths.extend(combine([[x],second],p,True))
    # Official two-leg proposals: verify exact stations, dates, identities and fares again.
    if p['transfer']:
        rows=safe(provider,provider.transfer,a,b,d)
        for r in rows[:p['transfer_limit']]:
            f,m,t=r.get('from_station'),r.get('middle_station'),r.get('to_station')
            if not all([f,m,t,r.get('first_leg_train_code'),r.get('second_leg_train_code')]): continue
            first=options(safe(provider,provider.tickets,f,m,d),d,r['first_leg_train_code'])
            for x in first:
                for dd in [x.arr.date().isoformat(),(x.arr.date()+timedelta(days=1)).isoformat()]:
                    second=options(safe(provider,provider.tickets,m,t,dd),dd,r['second_leg_train_code'])
                    paths.extend(combine([[x],second],p))
        # Extra user-selected hubs: enumerate both train classes, not just official recommendations.
        for m in p['hubs'][:3]:
            first=options(safe(provider,provider.tickets,a,m,d),d)
            for dd in sorted({x.arr.date().isoformat() for x in first} | {(x.arr.date()+timedelta(days=1)).isoformat() for x in first}):
                second=options(safe(provider,provider.tickets,m,b,dd),dd)
                paths.extend(combine([first,second],p))
    if p['offline']:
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
    return {'results':results[:30],'winners':winners,'queries':provider.count,'warnings':list(dict.fromkeys(provider.warnings)),'total':len(results)}

DEFAULT={'sleep_start':'23:00','sleep_end':'07:00','budget':1000,'max_hours':48,'hour_value':15,'sleep_penalty':80,'require_bed':False,'min_transfer':30,'max_wait':6,'split':True,'transfer':True,'mixed':True,'hubs':[],'offline':False,'train_limit':3,'split_limit':2,'transfer_limit':4,'offline_limit':3}
