"""Client-driven resumable search; no background jobs or stored API keys."""
import json, secrets, threading, urllib.request, hashlib
from time import monotonic
from agent_search import Search, TOOLS
from ai import model_config, model_request
SESSIONS={}
LOCK=threading.Lock()
MAX_SESSIONS=4
TTL=600
MAX_AGE=2700
SYSTEM=('你是铁路自主规划智能体。用户已输入结构化条件。'
        '自主选择铁路走廊、枢纽、经停站及日期。先探索终点接入走廊，再连接出发地。'
        '根据实际抵达日期查次日、第三日车次；优先用 query_onward 自动查可衔接日期。'
        'query_split 根据实际经停站核验日间硬座、夜间卧铺，可指定换席站。'
        'join_queried 将你已选择的区间机械连接，核验日期、同站与时间，不替你选择搜索方向。'
        '有完整组合立即使用 recommend_routes 提交票据ID，后续可以继续探索。'
        '提交的行程须从出发地到目的地，严禁编造时刻、余票、票价。'
        '不要只给查询日志；按性价比输出完整购票方案及取舍。若未找到完整方案，探索新枢纽或日期。'
        '不要重复查相同区间；不因某次接口失败就宣布无路线。'
        '只在已获得足够有差异且符合本次策略的方案、明确搜索无法继续或预算耗尽时停止。'
        '用户预算和最长耗时等硬限制不可违反；不能声称全网最优。')
STRATEGY_PROMPTS={
 'balanced':('综合性价比：首要目标为票价与总耗时的实际权衡。直达、同车分段、高铁接高铁、高铁接普速、普速接普速都必须考虑，不强制混搭、不强制卧铺。尤其比较直达与多段票价之和；不要用最快或最便宜替代综合性价比。比较可行的省钱和提速方案，说明额外花费换来多少时间。'),
 'hsr_sleeper':('高铁＋卧铺：专项探索高铁坐席与夜间卧铺之间的异车接续。重点找晚班高铁接夜间卧铺并于次日抵达，或夜间卧铺接清晨高铁并于上午抵达；也允许合理的多段组合。优先比较全高铁过贵、全卧铺过慢时的折中方案。核验夜间卧铺覆盖、换乘等待与实际到达时刻。'),
 'classic_daynight':('纯普速昼座夜卧：仅普速列车硬座、硬卧、软卧。白天尽量硬座，夜间尽量卧铺；既探索同车换席，也探索不同普速车次接续。跨越多个昼夜时，围绕睡眠开始和结束分别使用 query_split 的 boundary 参数查真实经停站，尽量减少白天卧铺和夜间硬座。若无法完整覆盖睡眠，明确显示缺口，不得伪装成全夜卧铺。')
}
def clean():
    now=monotonic()
    for token,s in list(SESSIONS.items()):
        if not s['lock'].locked() and (now-s['touched']>TTL or now-s['created']>MAX_AGE):
            del SESSIONS[token]
def fingerprint(key):return hashlib.sha256(key.encode()).digest()
def start(provider,a,b,d,p,key,model,live,budget):
    base,key,model=model_config(key,model)
    budget=max(9,min(300,int(budget)))
    now=monotonic()
    search=Search(provider,a,b,d,p,live,lambda fn,*args:fn(*args),budget)
    prefs={k:p[k] for k in ('budget','max_hours','sleep_start','sleep_end','min_transfer','max_wait','require_bed','split','transfer','mixed','hubs')}
    prefs.update({'from':a,'to':b,'date':d,'priority':p.get('priority','balanced'),'query_budget':budget})
    prompt=SYSTEM+' 本次专属策略：'+STRATEGY_PROMPTS.get(prefs['priority'],STRATEGY_PROMPTS['balanced'])+' 推荐理由只写1–2句，每条最多100个汉字，不复述行程，不使用内部字段名或英文变量。'+(' 当前为虚构模拟数据，只探索甲站、乙站、丁站。' if not live else '')
    s={'search':search,'key_hash':fingerprint(key),'model':model,'created':now,'touched':now,
       'lock':threading.Lock(),'prompt':prompt,'prefs':prefs,'messages':[],
       'rounds':0,'errors':[],'done':False,'summary':'','nudges':0,'fallback':[],'joined':0,'model_failures':0}
    s['messages']=[{'role':'system','content':prompt},{'role':'user','content':json.dumps(prefs,ensure_ascii=False)}]
    with LOCK:
        clean()
        if len(SESSIONS)>=MAX_SESSIONS:raise RuntimeError('搜索任务已满，请稍后重试')
        token=secrets.token_urlsafe(24);SESSIONS[token]=s
    return token
def snapshot(token,s):
    search=s['search']; matches=search.matches
    fallback=s['fallback'] if not matches else []
    return {'session':token,'done':s['done'],'live':search.live,'matches':matches,
            'results':[m['route'] for m in matches] or fallback,
            'match_status':'matched' if matches else 'verified_unranked' if fallback else 'searching' if not s['done'] else 'failed',
            'summary':s['summary'],'warnings':list(dict.fromkeys(search.provider.warnings[-15:]+s['errors'][-5:])),
            'trace':search.trace[-300:],'model_rounds':s['rounds'],'queries':search.calls,
            'query_budget':search.budget,'strategy':search.p.get('priority','balanced'),'total':len(matches) or len(fallback),
            'combinations_checked':s['joined'],'elapsed_seconds':round(monotonic()-s['created'],1)}
def step(token,key,model,rail_call):
    base,key,model=model_config(key,model)
    with LOCK:
        clean();s=SESSIONS.get(token)
        if s is None:raise ValueError('搜索任务已过期或服务器重启，请重新开始')
        if s['model']!=model or s['key_hash']!=fingerprint(key):raise ValueError('请使用启动任务时的同一模型和密钥')
        if not s['lock'].acquire(False):raise RuntimeError('该任务正在执行，请勿重复提交')
    try:
        search=s['search'];s['touched']=monotonic();search.rail_call=rail_call if search.live else lambda fn,*args:fn(*args)
        if s['done']:return snapshot(token,s)
        if monotonic()-s['created']>MAX_AGE or s['rounds']>=max(15,search.budget):
            s['done']=True;s['errors'].append('达到任务时间或模型调用预算')
            return snapshot(token,s)
        if hasattr(search.provider,'deadline'):
            search.provider.deadline=monotonic()+65
            search.provider.limit=search.budget
            search.provider.stopped=False
            search.provider.failures=0
        # Bound context growth; retain the queried graph and all ticket IDs server-side.
        if len(json.dumps(s['messages'],ensure_ascii=False))>150000:
            joined=search.join_known(12)
            recent=[{'from':a,'to':b,'date':d,'count':v.get('returned_count',0)} for (a,b,d),v in search.queries.items()]
            context={'preferences':s['prefs'],'queried_intervals':recent,'verified_options':joined,
                'already_recommended':search.matches,'remaining_queries':search.budget-search.calls,
                'note':'保留了所有票据ID，可重复读取已查区间（不消耗铁路查询次数），继续探索缺失路线。'}
            s['messages']=[{'role':'system','content':s['prompt']},{'role':'user','content':json.dumps(context,ensure_ascii=False)}]
        payload={'model':model,'messages':s['messages'],'tools':TOOLS,'tool_choice':'auto','thinking':{'type':'enabled'},'max_tokens':3200}
        req=urllib.request.Request(base+'/chat/completions',json.dumps(payload,ensure_ascii=False).encode(),{'Authorization':'Bearer '+key,'Content-Type':'application/json'})
        try:
            s['rounds']+=1
            msg=model_request(req,timeout=50)['choices'][0]['message']
        except (RuntimeError,ValueError,KeyError,IndexError,TypeError) as e:
            s['errors'].append(str(e)[:200]);s['model_failures']+=1
            if s['model_failures']>=3:s['done']=True
            return snapshot(token,s)
        s['model_failures']=0
        if hasattr(search.provider,'deadline'):search.provider.deadline=monotonic()+100
        tc=msg.get('tool_calls') or []
        assistant={'role':'assistant','content':msg.get('content') or '', 'reasoning_content':msg.get('reasoning_content') or ''}
        if tc:assistant['tool_calls']=tc
        s['messages'].append(assistant)
        if not tc:
            s['summary']=str(msg.get('content') or '')[:1600]
            if search.matches or search.calls>=search.budget or s['nudges']>=5:
                s['done']=True
            else:
                s['nudges']+=1
                s['messages'].append({'role':'user','content':'继续搜索未核验区间或使用 join_queried 组合路线，再提交 recommend_routes。不要只写文字。剩余查询预算：'+str(search.budget-search.calls)})
            return snapshot(token,s)
        before=search.calls
        for i,t in enumerate(tc):
            try:
                args=json.loads(t['function']['arguments'])
                if i>=3:result={'error':'单轮工具调用上限，请在下一轮继续'}
                elif not isinstance(args,dict):raise ValueError('参数格式错误')
                else:result=search.dispatch(t['function']['name'],args)
            except (ValueError,RuntimeError,TypeError,KeyError,AttributeError) as e:result={'error':str(e)[:200]}
            s['messages'].append({'role':'tool','tool_call_id':t['id'],'content':json.dumps(result,ensure_ascii=False)})
        if search.calls!=before:
            joined=search.join_known(12)
            s['joined']+=joined['connections_examined']
            if joined['routes']:s['fallback']=[r['route'] for r in joined['routes'][:5]]
            if not search.matches and joined['routes']:
                s['messages'].append({'role':'user','content':'已从你查询的区间机械核验出可行组合，请先提交推荐再继续搜索：'+json.dumps(joined,ensure_ascii=False)})
        if search.calls>=search.budget and search.matches:s['done']=True
        elif search.calls>=search.budget:
            s['nudges']+=1
            if s['nudges']>=3:s['done']=True
        s['touched']=monotonic()
        return snapshot(token,s)
    finally:
        search.rail_call=lambda fn,*args:fn(*args)
        s['lock'].release()
def cancel(token,key,model):
    _,key,model=model_config(key,model)
    with LOCK:
        s=SESSIONS.get(token)
        if s and s['key_hash']==fingerprint(key) and s['model']==model:
            if s['lock'].locked():s['done']=True
            else:SESSIONS.pop(token,None)
