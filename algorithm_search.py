"""Deterministic, incremental railway planner. No model calls or model credentials."""
import heapq,secrets,threading
from time import monotonic
from datetime import date,timedelta,datetime,timezone
from collections import defaultdict
from planner import dt,mins,night_minutes,connection_days,options
from agent_search import Search
from timetable import topology,SOURCE
# Search hints only; these names do not assert actual service or availability.
HUBS='北京 北京西 北京南 北京朝阳 天津 天津西 石家庄 济南 济南西 郑州 郑州东 西安 西安北 兰州 兰州西 西宁 太原 太原南 张家口 呼和浩特 银川 乌鲁木齐 沈阳 沈阳北 长春 哈尔滨 大连 山海关 唐山 锦州 锦州南 徐州 徐州东 南京 南京南 上海 上海虹桥 合肥 合肥南 杭州 杭州东 武昌 汉口 武汉 长沙 长沙南 南昌 南昌西 广州 广州南 成都 成都东 重庆 重庆北 贵阳 贵阳北 昆明 昆明南 南宁 南宁东 桂林 福州 厦门 青岛 宝鸡 天水 广元 绵阳 格尔木 拉萨 柳州 衡阳 赣州'.split()
REGIONS={
'拉萨':'西宁 格尔木 兰州 兰州西 西安 西安北 郑州 郑州东 北京西 成都 成都东 重庆北 广州 上海',
'乌鲁木齐':'兰州 兰州西 西宁 西安 西安北 哈密 吐鲁番北 郑州 北京西',
'沈阳':'沈阳北 山海关 锦州 锦州南 北京 北京朝阳 北京西 天津 天津西 唐山 长春',
'哈尔滨':'长春 沈阳 沈阳北 山海关 北京 北京朝阳',
'昆明':'贵阳 贵阳北 成都 成都东 重庆 重庆北 南宁 南宁东 长沙南',
}
TASKS={}; LOCK=threading.Lock(); TTL=600; MAX_AGE=2700
class Engine:
    def __init__(self,provider,a,b,d,p,live,budget):
        self.s=Search(provider,a,b,d,p,live,lambda fn,*args:fn(*args),budget)
        self.a=a;self.b=b;self.d=d;self.p=p;self.live=live;self.budget=budget
        self.created=monotonic();self.touched=self.created;self.lock=threading.Lock()
        self.queue=[];self.queued=set();self.seq=0;self.results=[];self.pareto=[]
        self.complete=0;self.examined=0;self.done=False;self.errors=[];self.rounds=0
        self.top=topology() if live else None
        feed=self.top.hubs(a,b,42) if self.top and self.top.available else []
        regional=REGIONS.get(b,'').split()+REGIONS.get(a,'').split()
        self.hubs=list(dict.fromkeys(p['hubs']+feed+regional+HUBS)) if live else ['乙站']
        self.hubs=[h for h in self.hubs if h not in (a,b)][:65]
        self.add('interval',(a,b,d),0)
        if p['transfer']:
            self.add('official',(a,b,d),7)
            for i,h in enumerate(self.hubs):self.add('interval',(a,h,d),12+i)
    def add(self,kind,args,priority):
        k=(kind,args)
        if k in self.queued:return
        if kind=='interval':
            a,b,d=args
            if a==b:return
            try:self.s.interval({'from':a,'to':b,'date':d})
            except ValueError:return
        self.queued.add(k);self.seq+=1;heapq.heappush(self.queue,(priority,self.seq,kind,args))
    def interval(self,a,b,d,priority=4):
        before=len(self.s.train_index)
        q=self.s.query_interval({'from':a,'to':b,'date':d})
        if q.get('error'):return
        # Use actual arrivals and physical station names, not assumed same-day connections.
        reached=defaultdict(set)
        for tr in q['trains']:
            for t in tr['tickets']:
                leg=self.s.legs[t['id']][0]
                if self.p['priority']=='classic_daynight' and leg.train[0] in 'GDC':continue
                if self.p['priority']=='classic_daynight' and leg.seat not in ('hard_seat','hard_sleeper','soft_sleeper'):continue
                if b!=self.b and self.p['transfer']:
                    for dd in connection_days(leg.arr,self.p['max_wait']):
                        reached[leg.dest].add(dd)
        for st,days in reached.items():
            for dd in sorted(days):
                self.add('interval',(st,self.b,dd),3)
                # Explore intermediate hub pairs using the timetable's onward connections.
                if self.p['transfer'] and st!=self.a:
                    nh=self.top.hubs(st,self.b,8) if self.top and self.top.available else self.hubs[:5]
                    for i,h in enumerate(nh):
                        if h not in (st,self.a,self.b,a):
                            self.add('interval',(st,h,dd),44+i)
        if self.p['split']:
            for tid in list(self.s.train_index)[before:]:
                row,_,_,_=self.s.train_index[tid]
                code=row.get('train_code','')
                if not code or not row.get('start_train_date'):continue
                if self.p['priority']=='classic_daynight' and code[0] in 'GDC':continue
                try:
                    dep=dt(d,row['start_time']);arr=dep+timedelta(minutes=mins(row['duration']))
                    n=night_minutes(dep,arr,self.p['sleep_start'],self.p['sleep_end'])
                except (ValueError,TypeError,KeyError):continue
                # Consider same-train split both for sold-out trains and for price/seat changes.
                useful=not options([row],d) or n>=60 or self.p['priority']=='balanced'
                if useful:
                    base=6 if a==self.a and b==self.b else 25 if b==self.b else 65
                    if self.p['priority']=='classic_daynight' and n>=60:base-=4
                    self.add('stops',(tid,),base)
    def stops(self,tid):
        row,a,b,d=self.s.train_index[tid]
        rows=self.s.query(self.s.provider.stops,row,a,b,d)
        origin=row.get('from_station');dest=row.get('to_station')
        names=[x.get('station_name') for x in rows]
        if origin not in names or dest not in names or names.index(origin)>=names.index(dest):return
        dep=dt(d,row['start_time']);end=dep+timedelta(minutes=mins(row['duration']));clock=dep
        mids=[]
        for x in rows[names.index(origin)+1:names.index(dest)]:
            try:
                t=dt(clock.date().isoformat(),x['start_time'])
                while t<clock:t+=timedelta(days=1)
                clock=t
                if dep<t<end:mids.append((x['station_name'],t))
            except (ValueError,TypeError,KeyError):continue
        if not mids:return
        targets=[]
        if self.p['priority']!='balanced':
            for i in range(5):
                for boundary in ('sleep_start','sleep_end'):
                    t=dt(d,self.p[boundary])+timedelta(days=i)
                    if dep<t<end:targets.append(t)
        targets.append(dep+(end-dep)/2)
        # Select stops around sleep transitions and midpoint, retaining both sides.
        selected=[]
        for t in sorted(targets):
            close=sorted(mids,key=lambda v:abs((v[1]-t).total_seconds()))[:2]
            selected.extend(close)
        selected=sorted(set(selected),key=lambda v:v[1])[:10]
        points=[(origin,dep)]+selected+[(dest,end)]
        for i,(x,tx) in enumerate(points[:-1]):
            for j,(y,ty) in enumerate(points[i+1:],i+1):
                if x==origin and y==dest:continue
                if j==i+1 or i==0 or j==len(points)-1:
                    self.add('interval',(x,y,tx.date().isoformat()),8 if a==self.a and b==self.b else 24)
        self.s.trace.append({'action':'经停站核验','train':row.get('train_code'),'count':len(mids)})
    def official(self):
        try:
            rows=self.s.query(self.s.provider.transfer,self.a,self.b,self.d)
            for r in rows[:24]:
                f,m,t=r.get('from_station'),r.get('middle_station'),r.get('to_station')
                if all((f,m,t)): self.add('interval',(self.a,m,self.d),5)
            self.s.trace.append({'action':'官方中转线索','count':len(rows)})
        except (RuntimeError,ValueError) as e:
            self.s.trace.append({'action':'官方中转线索','error':str(e)[:180]})
    def advance(self,rail_call):
        if self.done:return
        s=self.s;s.rail_call=rail_call if self.live else lambda fn,*a:fn(*a)
        if hasattr(s.provider,'deadline'):
            s.provider.deadline=monotonic()+15;s.provider.limit=self.budget
            s.provider.stopped=False;s.provider.failures=0
        if s.calls>=self.budget or not self.queue or monotonic()-self.created>MAX_AGE:
            self.done=True;return
        priority,seq,kind,args=heapq.heappop(self.queue)
        self.rounds+=1
        try:
            if kind=='interval':self.interval(*args)
            elif kind=='stops':self.stops(*args)
            else:self.official()
        except (RuntimeError,ValueError,KeyError,TypeError) as e:
            self.errors.append(str(e)[:180])
        finally:s.rail_call=lambda fn,*a:fn(*a)
        if len(s.legs) and (not self.results or self.rounds%3==0 or not self.queue or s.calls>=self.budget):
            found=s.join_known(12,ranked=True)
            self.examined+=found['connections_examined'];self.complete=found['complete_count']
            if found['routes']:
                self.results=[r['route'] for r in found['routes']]
                self.pareto=found.get('pareto',[])
        self.done=s.calls>=self.budget or not self.queue
        self.touched=monotonic()
    def snapshot(self,token):
        return {'session':token,'done':self.done,'live':self.live,'results':self.results,'pareto':self.pareto,
                'total':self.complete,'strategy':self.p['priority'],'queries':self.s.calls,'query_budget':self.budget,
                'combinations_checked':self.examined,'elapsed_seconds':round(monotonic()-self.created,1),
                'warnings':list(dict.fromkeys(self.s.provider.warnings[-6:]+self.errors[-3:])),
                'trace':self.s.trace[-300:],'engine':'algorithm','time_value':self.p['hour_value'],
                'topology':bool(self.top and self.top.available),'topology_source':self.top.meta if self.top and self.top.available else {},
                'partial':True}
def clean():
    now=monotonic()
    for token,e in list(TASKS.items()):
        if not e.lock.locked() and (now-e.touched>TTL or now-e.created>MAX_AGE):del TASKS[token]
def start(provider,a,b,d,p,live,budget):
    budget=max(9,min(300,int(budget)))
    with LOCK:
        clean()
        if len(TASKS)>=4:raise RuntimeError('规划任务已满，请稍后重试')
        token=secrets.token_urlsafe(32);e=Engine(provider,a,b,d,p,live,budget);TASKS[token]=e
    return e.snapshot(token)
def step(token,rail_call):
    with LOCK:
        clean();e=TASKS.get(token)
        if not e:raise ValueError('搜索任务已过期或服务器重启，请重新开始')
        if not e.lock.acquire(False):return {'busy':True,'retry_after':2}
    try:e.advance(rail_call);return e.snapshot(token)
    finally:e.lock.release()
def cancel(token):
    with LOCK:
        e=TASKS.get(token)
        if e and not e.lock.locked():TASKS.pop(token,None)
