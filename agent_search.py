"""Model-directed railway search. No precomputed route pool, no invented tickets."""
import json, urllib.request
from datetime import date, datetime, timedelta, timezone
from time import monotonic
from bisect import bisect_left,bisect_right
from collections import defaultdict
from planner import options, evaluate, avail, price, SEATS, dt, mins, night_minutes, BEDS
from ai import model_config, model_request

def schema(name,description,props,required):
    return {'type':'function','function':{'name':name,'description':description,'parameters':
        {'type':'object','properties':props,'required':required,'additionalProperties':False}}}
strtype={'type':'string'}
interval={'type':'object','properties':{'from':strtype,'to':strtype,'date':strtype},
          'required':['from','to','date'],'additionalProperties':False}
TOOLS=[
    schema('query_intervals','自主查询任意区间的真实直达车次、席别余票和票价。一次最多3个区间；返回列车ID及可核验车票ID。可以逐轮改变枢纽、日期。',{'intervals':{'type':'array','items':interval,'minItems':1,'maxItems':3}},['intervals']),
    schema('query_stops','查询已查到列车的实际经停站，用于发现同车分段、昼座夜卧的换段地点。',{'train_id':strtype},['train_id']),
    schema('query_transfer','查询12306官方中转建议，仅作线索；失败不代表没有其他路线，必须自行查区间核验。',interval['properties'],interval['required']),
    schema('query_onward','以已查车票ID实际抵达的车站和日期为起点，自动查可衔接日期的下一段，不必猜日期。',{'leg_id':strtype,'to':strtype},['leg_id','to']),
    schema('query_split','对已查列车查询经停站，根据入睡或起床时刻寻找最近经停站，核验该车分段席别。也可指定已知中间站。',{'train_id':strtype,'station':strtype,'boundary':{'type':'string','enum':['sleep_start','sleep_end']}},['train_id']),
    schema('join_queried','在你已经探索的区间中，自动核验跨日、同站及同车换席衔接。返回多种完整组合供你选择，不发送网络请求。',{},[]),
    schema('recommend_routes','提交你自行组合的完整路线，以实际车票ID依次连接，后端核验硬性条件与时间。可提交1–5个，按你认为的性价比排序，可在核验失败后继续搜索。',{'routes':{'type':'array','minItems':1,'maxItems':5,'items':{'type':'object','properties':{'legs':{'type':'array','items':strtype,'minItems':1,'maxItems':6},'label':strtype,'reason':strtype},'required':['legs','label','reason'],'additionalProperties':False}}},['routes'])
]


STRATEGIES={
    'balanced':'综合性价比',
    'hsr_sleeper':'高铁＋卧铺',
    'classic_daynight':'纯普速·昼座夜卧'
}
def strategy_metrics(legs,p):
    high_seated=[]; sleepers=[]; classic_seat=0; day_hsr=0; day_hard=0; day_bed=0; night_bed=0
    for l in legs:
        hours=(l.arr-l.dep).total_seconds()/3600
        night=night_minutes(l.dep,l.arr,p['sleep_start'],p['sleep_end'])/60
        day=max(0,hours-night)
        high=l.train[0] in 'GDC'
        if high and l.seat in ('second_class','first_class'):
            high_seated.append(l);day_hsr+=day
        if l.seat in BEDS:
            sleepers.append(l);night_bed+=night;day_bed+=day
        if not high and l.seat=='hard_seat':
            classic_seat+=hours;day_hard+=day
    return {'day_hsr_hours':round(day_hsr,2),'day_hard_seat_hours':round(day_hard,2),
            'day_bed_hours':round(day_bed,2),'night_bed_hours':round(night_bed,2),
            'high_speed_sleeper_transfer':any(x.identity!=y.identity for x in high_seated for y in sleepers),
            'pure_classic':all(l.train[0] not in 'GDC' for l in legs),
            'classic_seat_hours':round(classic_seat,2),
            'classic_seats_only':all(l.seat in BEDS or l.seat=='hard_seat' for l in legs)}

def strategy_check(legs,p,result):
    mode=p.get('priority','balanced')
    m=strategy_metrics(legs,p)
    if mode=='hsr_sleeper':
        if not m['high_speed_sleeper_transfer'] or m['night_bed_hours']<=0:
            raise ValueError('高铁＋卧铺模式需要不同列车之间的高铁坐席与实际覆盖夜间的卧铺接续')
    elif mode=='classic_daynight':
        if not m['pure_classic'] or not m['classic_seats_only']:
            raise ValueError('纯普速模式只允许普速硬座和卧铺')
        # Day-only and night-only journeys do not need a redundant seat switch.
        if result['night_hours']>0.25 and m['night_bed_hours']<=0:
            raise ValueError('昼座夜卧模式夜间须有实际卧铺覆盖')
        if result['hours']-result['night_hours']>0.25 and m['day_hard_seat_hours']<=0:
            raise ValueError('昼座夜卧模式白天须有实际硬座区间')
    return m

class Search:
    def __init__(self,provider,a,b,d,p,live,rail_call,budget=16):
        self.provider=provider; self.a=a; self.b=b; self.d=d; self.p=p; self.live=live
        self.rail_call=rail_call; self.budget=budget; self.train_index={}; self.legs={}; self.queries={}
        self.trace=[]; self.matches=[]; self.calls=0; self.stop_reason=''
    def query(self,fn,*args):
        if self.calls>=self.budget: raise RuntimeError('铁路查询预算用尽，请用已查询的票据ID组合路线')
        self.calls+=1
        prior=len(self.provider.warnings)
        rows=self.rail_call(fn,*args)
        warnings=self.provider.warnings[prior:]
        if warnings and not rows: raise RuntimeError('；'.join(warnings)[:300])
        return rows
    def interval(self,args):
        a,b,d=[str(args.get(k,'')).strip() for k in ('from','to','date')]
        if not a or not b or a==b or max(len(a),len(b))>40: raise ValueError('区间车站无效')
        dd=date.fromisoformat(d)
        first=date.fromisoformat(self.d)
        if not first<=dd<=first+timedelta(days=5): raise ValueError('区间日期超出本次行程范围')
        if self.live:
            today=datetime.now(timezone(timedelta(hours=8))).date()
            if not today<=dd<=today+timedelta(days=14): raise ValueError('超出12306实时查询日期范围')
        return a,b,d
    def query_interval(self,args):
        a,b,d=self.interval(args); k=(a,b,d)
        if k in self.queries: return self.queries[k]
        info={'from':a,'to':b,'date':d,'trains':[]}
        try:
            rows=self.query(self.provider.tickets,a,b,d)
            for row in rows[:160]:
                tid='T'+str(len(self.train_index)+1)
                self.train_index[tid]=(row,a,b,d)
                seats=[]
                for leg in options([row],d):
                    lid='L'+str(len(self.legs)+1)
                    self.legs[lid]=(leg,a,b)
                    seats.append({'id':lid,'seat':SEATS[leg.seat][0],'fare':leg.fare})
                unknown=[SEATS[f][0] for f,(_,code) in SEATS.items() if avail(row.get(f)) and price((row.get('ticket_price') or {}).get(code)) is None]
                info['trains'].append({'id':tid,'train':row.get('train_code'),'from':row.get('from_station'),'to':row.get('to_station'),'dep':row.get('start_time'),'arr':row.get('arrive_time'),'duration':row.get('duration'),'departure_at':(self.legs[seats[0]['id']][0].dep.isoformat(timespec='minutes') if seats else None),'arrival_at':(self.legs[seats[0]['id']][0].arr.isoformat(timespec='minutes') if seats else None),'tickets':seats,'available_price_unknown':unknown})
            info['returned_count']=len(rows)
            info['truncated']=len(rows)>160
            self.queries[k]=info
            self.trace.append({'action':'区间查询','from':a,'to':b,'date':d,'count':len(rows),'verified_seats':sum(len(t['tickets']) for t in info['trains'])})
        except (RuntimeError,ValueError,KeyError) as e:
            info['error']=str(e)[:250]
            self.trace.append({'action':'区间查询','from':a,'to':b,'date':d,'error':info['error']})
        return info
    def verify(self,ids):
        if not isinstance(ids,list) or not 1<=len(ids)<=6 or len(set(ids))!=len(ids): raise ValueError('车票ID数量或重复项不合法')
        records=[self.legs.get(x) for x in ids]
        if any(x is None for x in records): raise ValueError('存在未查询或无票价的车票ID')
        legs=[x[0] for x in records]
        # Exact endpoints or station returned by a query explicitly made for the requested endpoint.
        if self.a not in (legs[0].origin,records[0][1]) or self.b not in (legs[-1].dest,records[-1][2]):
            raise ValueError('方案起终点不符合用户请求')
        if legs[0].dep.date().isoformat()!=self.d: raise ValueError('出发日期不符')
        for x,y in zip(legs,legs[1:]):
            same=x.identity==y.identity and not x.identity.endswith('@')
            gap=(y.dep-x.arr).total_seconds()/60
            if x.dest!=y.origin: raise ValueError('不满足同站换乘')
            if gap<0 or gap>self.p['max_wait']*60: raise ValueError('换乘时间不可行')
            if same and (not self.p['split'] or gap>60): raise ValueError('同车接续不符合条件')
            if not same and (not self.p['transfer'] or gap<self.p['min_transfer']): raise ValueError('异车换乘不符合条件')
        if not self.p['mixed'] and len({x.train[0] in 'GDC' for x in legs})>1: raise ValueError('不允许高普混搭')
        result=evaluate(legs,self.p)
        if result is None: raise ValueError('超出预算、最长耗时或卧铺硬性约束')
        result['strategy']=self.p.get('priority','balanced')
        result['strategy_metrics']=strategy_check(legs,self.p,result)
        result.pop('score',None)
        result['connections']=[]
        for x,y in zip(legs,legs[1:]):
            same=x.identity==y.identity and not x.identity.endswith('@')
            result['connections'].append({'station':x.dest,'arrival':x.arr.isoformat(timespec='minutes'),'departure':y.dep.isoformat(timespec='minutes'),'minutes':int((y.dep-x.arr).total_seconds()/60),'same_train':same,'from_seat':SEATS[x.seat][0],'to_seat':SEATS[y.seat][0]})
        return result

    def join_known(self,limit=18,ranked=False):
        # Time-aware graph joining is arithmetic, not a fixed recommendation score.
        # Only search the segments the model has chosen to query.
        starts=[]; by_station=defaultdict(list)
        for lid,(leg,qa,qb) in self.legs.items():
            if self.p.get('priority')=='classic_daynight' and (leg.train[0] in 'GDC' or leg.seat not in BEDS|{'hard_seat'}):continue
            by_station[leg.origin].append((leg.dep,lid))
            if (leg.origin==self.a or qa==self.a) and leg.dep.date().isoformat()==self.d:
                starts.append((lid,))
        for station in by_station: by_station[station].sort()
        starts.sort(key=lambda ids:(self.legs[ids[0]][0].dep,self.legs[ids[0]][0].fare))
        complete=[]; seen=set(); explored=0
        def retain(paths,n):
            if len(paths)<=n: return paths
            def measures(ids):
                ls=[self.legs[i][0] for i in ids]
                fare=sum(l.fare for l in ls)
                dur=(ls[-1].arr-ls[0].dep).total_seconds()/60
                from planner import night_minutes,BEDS
                bed=sum(night_minutes(l.dep,l.arr,self.p['sleep_start'],self.p['sleep_end']) for l in ls if l.seat in BEDS)
                m=strategy_metrics(ls,self.p)
                mode=self.p.get('priority','balanced')
                # Preserve strategy-relevant partial paths without imposing a monetary score.
                if mode=='hsr_sleeper': extra=(-int(m['high_speed_sleeper_transfer']),-m['day_hsr_hours'])
                elif mode=='classic_daynight': extra=(-m['day_hard_seat_hours'],-m['night_bed_hours'])
                else: extra=()
                return (fare,dur,-bed,ls[-1].arr)+extra
            metrics={ids:measures(ids) for ids in paths}
            orders=[sorted(paths,key=lambda x:(metrics[x][i],metrics[x][0])) for i in range(len(next(iter(metrics.values()))))]
            out=[]; used=set()
            for j in range(max(len(q) for q in orders)):
                for q in orders:
                    if j<len(q) and q[j] not in used:
                        used.add(q[j]); out.append(q[j])
                        if len(out)>=n:return out
            return out
        frontier=retain(starts,900)
        for depth in range(6):
            nxt=[]; depth_examined=0
            for ids in frontier:
                last,_,qb=self.legs[ids[-1]]
                if last.dest==self.b or qb==self.b:
                    try:
                        route=self.verify(list(ids))
                        if ids not in seen:
                            seen.add(ids); complete.append((ids,route))
                    except ValueError:pass
                    continue
                if depth==5:continue
                visited={self.legs[i][0].origin for i in ids}
                items=by_station.get(last.dest,[])
                lo=bisect_left(items,(last.arr,''))
                hi=bisect_right(items,(last.arr+timedelta(hours=self.p['max_wait']),'\uffff'))
                first=self.legs[ids[0]][0]
                paid=sum(self.legs[i][0].fare for i in ids)
                for _,lid in items[lo:hi]:
                    if depth_examined>=40000: break
                    explored+=1; depth_examined+=1
                    leg=self.legs[lid][0]
                    if lid in ids or leg.dest in visited or paid+leg.fare>self.p['budget'] or (leg.arr-first.dep).total_seconds()>self.p['max_hours']*3600:continue
                    same=last.identity==leg.identity and not last.identity.endswith('@')
                    gap=(leg.dep-last.arr).total_seconds()/60
                    if same and (not self.p['split'] or gap>60):continue
                    if not same and (not self.p['transfer'] or gap<self.p['min_transfer']):continue
                    nxt.append(ids+(lid,))
                if depth_examined>=40000: break
            if not nxt:break
            frontier=retain(nxt,900)
        # Give each route family and independent dimension a chance.
        chosen=[]
        families=defaultdict(list)
        for ids,r in complete:
            families[(r['mixed'],r['seat_switches']>0,r['transfers']>0)].append((ids,r))
        criteria=[lambda r:(r['fare'],r['hours']),lambda r:(r['hours'],r['fare']),
                  lambda r:(r['night_hours']-r['bed_hours'],-r['bed_hours'],r['fare']),
                  lambda r:(r['transfers'],r['seat_switches'],r['fare'])]
        if self.p.get('priority')=='hsr_sleeper':
            criteria.insert(0,lambda r:(r['night_hours']-r['bed_hours'],r['fare'],r['hours']))
        elif self.p.get('priority')=='classic_daynight':
            criteria.insert(0,lambda r:(r['night_hours']-r['bed_hours'],r['strategy_metrics']['day_bed_hours'],r['fare']))
        if ranked:
            mode=self.p.get('priority','balanced')
            def rank(r):
                m=r['strategy_metrics'];gap=max(0,r['night_hours']-r['bed_hours'])
                base=r['fare']+self.p['hour_value']*r['hours']
                if mode=='hsr_sleeper': return (gap,base,r['transfers'])
                if mode=='classic_daynight': return (gap,r['fare']+self.p['hour_value']*r['hours']+self.p['sleep_penalty']*m['day_bed_hours'],r['transfers'])
                return (base,r['fare'],r['hours'],r['transfers'])
            # Preserve Pareto frontier for price and duration, as well as distinct strategies.
            ordered=sorted(complete,key=lambda x:rank(x[1]))
            pareto=[]; fastest=float('inf')
            for item in sorted(complete,key=lambda x:(x[1]['fare'],x[1]['hours'])):
                if item[1]['hours']<fastest:
                    pareto.append(item);fastest=item[1]['hours']
            for ids,r in ordered:r['algorithm_rank']=round(r['fare']+self.p['hour_value']*r['hours'],2)
            selected=[];signatures=set()
            for item in ordered:
                sig=tuple((l['identity'],l['origin'],l['dest'],l['seat']) for l in item[1]['legs'])
                if sig not in signatures:
                    selected.append(item);signatures.add(sig)
                if len(selected)>=limit:break
            return {'routes':[{'legs':list(ids),'route':r} for ids,r in selected], 'pareto':[r for _,r in pareto[:30]],'complete_count':len(complete),'connections_examined':explored,'bounded':True}
        added=set()
        def add(item):
            if item[0] not in added and len(chosen)<limit: added.add(item[0]); chosen.append(item)
        for group in families.values():
            for metric in criteria:add(min(group,key=lambda x:metric(x[1])))
        for metric in criteria:
            for item in sorted(complete,key=lambda x:metric(x[1]))[:limit]:add(item)
        return {'routes':[{'legs':list(ids),'route':r} for ids,r in chosen],
                'complete_count':len(complete),'connections_examined':explored,'bounded':True}

    def dispatch(self,name,args):
        if name=='join_queried': return self.join_known()
        if name=='query_onward':
            leg=self.legs[args['leg_id']][0]
            last=leg.arr+timedelta(hours=self.p['max_wait'])
            days=[leg.arr.date()+timedelta(days=i) for i in range((last.date()-leg.arr.date()).days+1)]
            return {'arrived_at':leg.arr.isoformat(timespec='minutes'),'station':leg.dest,
                'intervals':[self.query_interval({'from':leg.dest,'to':args['to'],'date':d.isoformat()}) for d in days]}
        if name=='query_split':
            row,a,b,d=self.train_index[args['train_id']]
            rows=self.query(self.provider.stops,row,a,b,d)
            origin=row.get('from_station'); dest=row.get('to_station')
            names=[x.get('station_name') for x in rows]
            if origin not in names or dest not in names or names.index(origin)>=names.index(dest):
                raise ValueError('经停站资料不足，无法确定真实换席站')
            # Anchor to the queried boarding date and advance dates only on clock rollover.
            clock=dt(d,row['start_time']); stops=[]
            for x in rows[names.index(origin)+1:names.index(dest)]:
                try:
                    t=dt(clock.date().isoformat(),x['start_time'])
                    while t<clock:t+=timedelta(days=1)
                    clock=t; stops.append((x['station_name'],t))
                except (ValueError,TypeError,KeyError):continue
            end=dt(d,row['start_time'])+timedelta(minutes=mins(row['duration']))
            stops=[(n,t) for n,t in stops if t<end]
            if args.get('station'):stops=[(n,t) for n,t in stops if n==args['station']]
            if not stops: raise ValueError('没有可核验的中间换席站')
            boundary=args.get('boundary','sleep_start')
            if boundary not in ('sleep_start','sleep_end'):raise ValueError('换席时刻类型无效')
            targets=[dt(d,self.p[boundary])+timedelta(days=i) for i in range(5)]
            targets=[t for t in targets if dt(d,row['start_time'])<t<end]
            n,t=min(stops,key=lambda st:min((abs((st[1]-x).total_seconds()) for x in targets),default=abs((st[1]-(dt(d,row['start_time'])+(end-dt(d,row['start_time']))/2)).total_seconds())))
            self.trace.append({'action':'经停换席核验','train':row.get('train_code'),'from':origin,'to':n,'date':t.date().isoformat(),'count':len(stops)})
            first=self.query_interval({'from':origin,'to':n,'date':d})
            second=self.query_interval({'from':n,'to':dest,'date':t.date().isoformat()})
            identity=row.get('train_no')+'@'+str(row.get('start_train_date') or '')
            def filtered(info):
                return {**info,'trains':[r for r in info.get('trains',[]) if any(self.legs[z['id']][0].identity==identity for z in r.get('tickets',[]))]}
            return {'station':n,'departure_at':t.isoformat(timespec='minutes'),'intervals':[filtered(first),filtered(second)]}
        if name=='query_intervals':
            items=args.get('intervals',[])
            if not isinstance(items,list) or not 1<=len(items)<=3: raise ValueError('每次只能查询1–3个区间')
            out=[]
            for item in items:
                try: out.append(self.query_interval(item))
                except (ValueError,TypeError,AttributeError) as e: out.append({'error':str(e)[:180]})
            return {'intervals':out,'remaining_queries':max(0,self.budget-self.calls)}
        if name=='query_stops':
            row,a,b,d=self.train_index[args['train_id']]
            rows=self.query(self.provider.stops,row,a,b,d)
            self.trace.append({'action':'经停站查询','train':row.get('train_code'),'count':len(rows)})
            return {'train':row.get('train_code'),'stops':[{k:s[k] for k in ('station_name','start_time','arrive_time','station_no') if k in s} for s in rows[:100]]}
        if name=='query_transfer':
            a,b,d=self.interval(args)
            try:
                rows=self.query(self.provider.transfer,a,b,d)
                self.trace.append({'action':'官方中转建议','from':a,'to':b,'date':d,'count':len(rows)})
                return {'suggestions':[{k:r.get(k) for k in ('from_station','middle_station','to_station','first_leg_train_code','second_leg_train_code')} for r in rows[:30]]}
            except (RuntimeError,ValueError) as e:
                self.trace.append({'action':'官方中转建议','from':a,'to':b,'date':d,'error':str(e)[:180]})
                return {'error':str(e)[:180],'hint':'继续自行选择枢纽并查询区间，不能据此断定无路线'}
        if name=='recommend_routes':
            proposed=args.get('routes',[])
            if not isinstance(proposed,list) or not 1<=len(proposed)<=5: raise ValueError('每次提交1–5个方案')
            accepted=[]; rejected=[]; seen=set()
            for i,m in enumerate(proposed):
                try:
                    ids=m['legs']; route=self.verify(ids)
                    if tuple(ids) in seen: continue
                    seen.add(tuple(ids)); accepted.append({'id':str(i+1),'label':str(m['label'])[:50],'reason':str(m['reason'])[:500],'route':route})
                except (ValueError,TypeError,KeyError,AttributeError) as e: rejected.append({'index':i+1,'error':str(e)[:180]})
            if accepted: self.matches=accepted
            return {'accepted':[{k:m[k] for k in ('id','label','route')} for m in accepted],'rejected':rejected}
        raise ValueError('不支持该工具')

def run_search(provider,a,b,d,p,api_key,model,live,rail_call,deep=True):
    base,key,model=model_config(api_key,model)
    deadline=monotonic()+(110 if deep else 65)
    budget=20 if deep else 9
    if hasattr(provider,'deadline'): provider.deadline=deadline; provider.limit=budget
    search=Search(provider,a,b,d,p,live,rail_call,budget)
    pref={k:p[k] for k in ('budget','max_hours','sleep_start','sleep_end','min_transfer','max_wait','require_bed','split','transfer','mixed','hubs')}
    pref.update({'from':a,'to':b,'date':d,'priority':p.get('priority','balanced'),'rail_query_budget':budget})
    sys=('你是自主铁路路线搜索智能体，不是候选排序器。用户已填写结构化出行条件。'
         '必须先自主决定探索哪些铁路区间和枢纽，再调用查询工具；根据实际结果迭代。'
         '不能只依赖直达或官方中转建议。对长距离先考虑终点接入铁路走廊和多个枢纽，'
         '从起点和终点双向探索，跨日按真实到发时间查询；必要时查询列车经停站做昼座夜卧、同车分段。'
         '官方中转接口失败、某区间无票或缺价格时要改变策略，不能立即宣布没有方案。'
         '每次可批量查1–3个区间，避免重复查询。尽早将已验证的可行方案提交 recommend_routes，'
         '再继续找更好的组合；请保留最终推荐顺序，最多5个方案。所有车票必须是查询返回的 L 编号，'
         'T 编号只用于经停站查询；不得猜测车次、票价、余票。'
         '遵守硬性条件；模型独立判断性价比，考虑舒适、时间、换乘风险。'
         '如果查询预算不足、无法核实或没有可行结果，请说明具体限制，不能声称全网最优。'
         '工具查询记录不是完整网络图，所有结论限于已查询数据。')
    if not live: sys+=' 当前数据全为虚构测试；请从甲站到丁站，探索乙站。'
    messages=[{'role':'system','content':sys},{'role':'user','content':json.dumps(pref,ensure_ascii=False)}]
    model_rounds=0; summary=''; errors=[]; nudged=False
    for _ in range(9 if deep else 5):
        remaining=deadline-monotonic()
        if remaining<3: search.stop_reason='达到搜索时间预算'; break
        payload={'model':model,'messages':messages,'tools':TOOLS,'tool_choice':'auto','thinking':{'type':'enabled'},'max_tokens':2800}
        req=urllib.request.Request(base+'/chat/completions',json.dumps(payload,ensure_ascii=False).encode(),{'Authorization':'Bearer '+key,'Content-Type':'application/json'})
        try:
            model_rounds+=1
            msg=model_request(req,timeout=min(35,remaining))['choices'][0]['message']
        except (RuntimeError,ValueError,KeyError,IndexError,TypeError) as e:
            errors.append(str(e)[:200]); search.stop_reason='模型请求失败或超时'; break
        tc=msg.get('tool_calls') or []
        assistant={'role':'assistant','content':msg.get('content') or '', 'reasoning_content':msg.get('reasoning_content') or ''}
        if tc: assistant['tool_calls']=tc
        messages.append(assistant)
        if not tc:
            summary=str(msg.get('content') or '')[:1600]
            if not search.matches and not nudged and search.calls<budget and remaining>8:
                nudged=True
                messages.append({'role':'user','content':'请继续使用查询工具，探索其他区间或提交已查询票据ID组成的路线，不要仅输出文字。'})
                continue
            break
        for i,t in enumerate(tc):
            try:
                args=json.loads(t['function']['arguments'])
                if not isinstance(args,dict): raise ValueError('工具参数格式错误')
                if i>=6 or monotonic()>=deadline-1: result={'error':'本轮工具数量或时间预算用尽'}
                else: result=search.dispatch(t['function']['name'],args)
            except (ValueError,RuntimeError,TypeError,KeyError,AttributeError) as e: result={'error':str(e)[:250]}
            messages.append({'role':'tool','tool_call_id':t['id'],'content':json.dumps(result,ensure_ascii=False)})
    else: search.stop_reason='达到模型迭代轮数上限'
    warnings=list(dict.fromkeys(provider.warnings+errors+([search.stop_reason] if search.stop_reason else [])))
    return {'matches':search.matches,'results':[m['route'] for m in search.matches],
            'summary':summary or ('已核验 AI 自主组合的路线。' if search.matches else '本轮没有核验成功的完整路线，不代表没有其他路线。'),
            'match_status':'matched' if search.matches else 'failed','match_error':'' if search.matches else ('；'.join(errors) or '本轮自主搜索未能核验完整路线，请参考查询记录与限制。'),
            'trace':search.trace,'model_rounds':model_rounds,'queries':search.calls,'candidate_count':len(search.matches),'total':len(search.matches),
            'warnings':warnings,'partial':bool(search.stop_reason or warnings),'live':live}
