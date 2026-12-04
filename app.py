from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from planner import *
from demo import Demo
import webbrowser, math, hmac, base64, threading
from time import sleep
from collections import deque
LIVE_LOCK=threading.Lock()
AI_LOCK=threading.Lock()
from urllib.parse import urlsplit
CLOUD = os.environ.get("RENDER") == "true" or os.environ.get("RAIL_CLOUD") == "1"
ACCESS = os.environ.get("RAIL_ACCESS_PASSWORD", "")
PUBLIC = os.environ.get("RAIL_PUBLIC", "1") == "1"
RATE_LOCK=threading.Lock()
RATE={"ai":deque(),"rail":deque()}
def allow_request(kind):
    now=monotonic(); limit=8 if kind=="ai" else 20
    with RATE_LOCK:
        q=RATE[kind]
        while q and now-q[0]>=60: q.popleft()
        if len(q)>=limit: return False
        q.append(now); return True


def preferences(raw):
    p=DEFAULT.copy()
    for k in ['sleep_start','sleep_end']:
        if k in raw: time.fromisoformat(raw[k]); p[k]=raw[k]
    if p['sleep_start']==p['sleep_end']: raise ValueError('睡眠起止时间不能相同')
    for k,lo,hi in [('budget',1,100000),('max_hours',1,96),('hour_value',0,1000),('sleep_penalty',0,1000),('min_transfer',15,180),('max_wait',1,24)]:
        if k in raw:
            v=float(raw[k]);
            if not math.isfinite(v) or not lo<=v<=hi: raise ValueError(k+' 超出允许范围')
            p[k]=v
    for k in ['require_bed','split','transfer','mixed','offline']:
        if k in raw: p[k]=raw[k] is True
    p['hubs']=[x.strip() for x in str(raw.get('hubs','')).split(',') if x.strip()][:3]
    return p

class Handler(BaseHTTPRequestHandler):
    def send(self,data,status=200,content='application/json; charset=utf-8'):
        body=data if isinstance(data,bytes) else json.dumps(data,ensure_ascii=False).encode()
        self.send_response(status); self.send_header('Content-Type',content); self.send_header('Content-Length',str(len(body))); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(body)
    def cloud_access(self):
        if PUBLIC or not CLOUD or not ACCESS: return True
        expected = 'Basic ' + base64.b64encode(('railselect:'+ACCESS).encode()).decode()
        if hmac.compare_digest(self.headers.get('Authorization',''),expected): return True
        self.send_response(401); self.send_header('WWW-Authenticate','Basic realm="RailSelect"'); self.send_header('Content-Length','0'); self.end_headers(); return False
    def do_GET(self):
        path=urlsplit(self.path).path.rstrip('/') or '/'
        if path=='/health': return self.send({'ok':True})
        if not self.cloud_access(): return
        if path in ('/', '/index.html'): self.send((ROOT/'index.html').read_bytes(),content='text/html; charset=utf-8')
        else: self.send({'error':'不存在'},404)
    def do_POST(self):
        if not self.cloud_access(): return
        path=urlsplit(self.path).path.rstrip('/') or '/'
        if path not in ('/direct','/plan','/interpret','/agent','/match','/match-step','/match-cancel','/algorithm','/algorithm-step','/algorithm-cancel'): return self.send({'error':'不存在'},404)
        try:
            origin=self.headers.get('Origin')
            allowed=os.environ.get('RENDER_EXTERNAL_URL','').rstrip('/') if CLOUD else 'http://127.0.0.1:8765'
            if origin and origin.rstrip('/')!=allowed: raise ValueError('拒绝跨站请求')
            if path in ('/interpret','/agent','/match') and not allow_request('ai'): return self.send({'error':'AI 服务繁忙，请稍后重试'},429)
            n=int(self.headers['Content-Length']);
            if not 0<n<=20000: raise ValueError('请求大小不合法')
            data=json.loads(self.rfile.read(n))
            if path in ('/algorithm-step','/algorithm-cancel'):
                from algorithm_search import step,cancel,TASKS
                token=str(data.get('session',''))
                if path=='/algorithm-cancel':
                    cancel(token)
                    return self.send({'ok':True})
                e=TASKS.get(token)
                if e is None:raise ValueError('规划任务已过期，请重新开始')
                if e.live:
                    if not LIVE_LOCK.acquire(False):return self.send({'busy':True,'retry_after':2})
                    try:
                        if not allow_request('rail'):return self.send({'busy':True,'retry_after':4})
                        result=step(token,lambda fn,*args:fn(*args))
                    finally:LIVE_LOCK.release()
                else:result=step(token,lambda fn,*args:fn(*args))
                return self.send(result)
            if path in ('/match-step','/match-cancel'):
                from search_session import step,cancel
                key=data.get('api_key',''); model=data.get('model','deepseek-flash')
                token=str(data.get('session',''))
                if path=='/match-cancel':
                    cancel(token,key,model)
                    return self.send({'ok':True})
                if not AI_LOCK.acquire(False): return self.send({'busy':True,'retry_after':4})
                try:
                    def rail_call(fn,*args):
                        until=monotonic()+60
                        while True:
                            if LIVE_LOCK.acquire(False):
                                if allow_request('rail'):break
                                LIVE_LOCK.release()
                            if monotonic()>=until:raise RuntimeError('铁路查询限流，请稍后继续')
                            sleep(1)
                        try:return fn(*args)
                        finally:LIVE_LOCK.release()
                    result=step(token,key,model,rail_call)
                finally:AI_LOCK.release()
                return self.send(result)
            if path=='/agent':
                from ai import ask_agent
                live=data.get('live',True) is True
                if live and CLOUD and os.environ.get('RAIL_ENABLE_LIVE')!='1':
                    raise ValueError('实时查询暂未启用')
                def dispatch(name,args):
                    a,b,d=[str(args.get(k,'')).strip() for k in ('from','to','date')]
                    parsed=date.fromisoformat(d)
                    if not a or not b or a==b or max(len(a),len(b))>40:
                        raise ValueError('需要两个不同的有效车站名')
                    if live:
                        today=datetime.now(__import__('datetime').timezone(timedelta(hours=8))).date()
                        if not today<=parsed<=today+timedelta(days=14): raise ValueError('实时查询仅支持未来15天（含今日）')
                    else: a,b='甲站','丁站'
                    p=preferences(args)
                    p.update(train_limit=1,split_limit=1,transfer_limit=2,offline=False)
                    start=monotonic()
                    if live and not allow_request('rail'): raise RuntimeError('铁路查询频率已达上限，请稍后重试')
                    if live and not LIVE_LOCK.acquire(blocking=False):
                        raise RuntimeError('服务器正在进行其他实时查询，请稍后重试')
                    try:
                        provider=Live() if live else Demo()
                        result=direct_trains(provider,a,b,d) if name=='query_direct' else plan(provider,a,b,d,p)
                    finally:
                        if live: LIVE_LOCK.release()
                    result['live']=live
                    result['elapsed_seconds']=round(monotonic()-start,2)
                    return result
                if not AI_LOCK.acquire(blocking=False): return self.send({'error':'已有 AI 查询正在执行，请稍后重试'},429)
                try: result=ask_agent(str(data.get('text','')),dispatch,live,api_key=data.get('api_key',''),model=data.get('model','deepseek-flash'))
                finally: AI_LOCK.release()
                return self.send(result)
            if path=='/interpret':
                from ai import interpret
                if not AI_LOCK.acquire(blocking=False): return self.send({'error':'已有 AI 查询正在执行，请稍后重试'},429)
                try: extracted=interpret(str(data.get('text','')),api_key=data.get('api_key',''),model=data.get('model','deepseek-flash'))
                finally: AI_LOCK.release()
                preferences(extracted)
                if 'date' in extracted: date.fromisoformat(extracted['date'])
                return self.send(extracted)
            if path=='/match':
                from ai import model_config
                model_config(data.get('api_key',''),data.get('model','deepseek-flash'))
            p=DEFAULT.copy() if path=='/direct' else preferences(data)
            p['ai_match']=path=='/match'
            a,b,d=[str(data[k]).strip() for k in ('from','to','date')]; date.fromisoformat(d)
            if not a or not b or a==b or max(len(a),len(b))>40: raise ValueError('请输入不同的有效车站名')
            live=data.get('live') is True
            if live:
                if CLOUD and os.environ.get('RAIL_ENABLE_LIVE')!='1': raise ValueError('公网实时查询尚未启用')
                today=datetime.now(__import__('datetime').timezone(timedelta(hours=8))).date()
                if not today<=date.fromisoformat(d)<=today+timedelta(days=14): raise ValueError('实时查询限定未来15天（含今日），具体起售时间以12306为准')
            else: a,b='甲站','丁站'; p['offline']=False
            if live and path not in ('/match','/algorithm') and not allow_request('rail'): return self.send({'error':'铁路查询频率已达上限，请稍后重试'},429)
            started=monotonic()
            if path=='/direct':
                if live:
                    if not LIVE_LOCK.acquire(blocking=False): return self.send({'error':'正在进行另一轮实时查询，请稍后重试'},429)
                    try: result=direct_trains(Live(),a,b,d)
                    finally: LIVE_LOCK.release()
                else: result=direct_trains(Demo(),a,b,d)
                result['live']=live; result['elapsed_seconds']=round(monotonic()-started,2)
                return self.send(result)
            deep=data.get('search_depth')=='deep'
            if path=='/algorithm':
                from algorithm_search import start
                p['priority']=data.get('priority','balanced')
                if p['priority'] not in ('balanced','hsr_sleeper','classic_daynight'):raise ValueError('无效出行策略')
                if p['priority']=='classic_daynight':p['mixed']=False
                elif p['priority']=='hsr_sleeper':p['mixed']=True
                return self.send(start(Live(deep=True,adaptive=True) if live else Demo(),a,b,d,p,live,data.get('query_budget',300 if deep else 60)))
            if path=='/match':
                from search_session import start
                p['offline']=False
                p['priority']=data.get('priority','balanced')
                if p['priority'] not in ('balanced','hsr_sleeper','classic_daynight'): raise ValueError('无效的出行策略')
                if p['priority']=='classic_daynight': p['mixed']=False
                elif p['priority']=='hsr_sleeper': p['mixed']=True
                budget=int(data.get('query_budget',300 if deep else 60))
                provider=Live(deep=True,adaptive=True) if live else Demo()
                token=start(provider,a,b,d,p,data.get('api_key',''),data.get('model','deepseek-flash'),live,budget)
                return self.send({'session':token,'done':False,'live':live,'query_budget':max(9,min(300,budget))})
            if live and not deep:
                p.update(train_limit=1,split_limit=1,transfer_limit=2,offline=False)
            if live and CLOUD: p['offline']=False
            if live:
                if not LIVE_LOCK.acquire(blocking=False): return self.send({'error':'服务器已有实时查询，请稍后重试'},429)
                try: result=plan(Live(deep=deep),a,b,d,p)
                finally: LIVE_LOCK.release()
            else: result=plan(Demo(),a,b,d,p)
            result['live']=live
            result['elapsed_seconds']=round(monotonic()-started,1)
            self.send(result)
        except Exception as e:
            # Never include raw provider errors or a credential in responses/logs.
            if path in ('/agent','/interpret','/match','/match-step','/match-cancel'):
                msg=str(e)[:250] if isinstance(e,(ValueError,RuntimeError)) else 'AI 请求失败，请检查配置后重试'
                key=data.get('api_key','') if 'data' in locals() and isinstance(data,dict) else ''
                if isinstance(key,str) and key: msg=msg.replace(key,'[已隐藏]')
                self.send({'error':msg},400)
            else: self.send({'error':str(e)[:250]},400)
    def log_message(self,*args): pass

if __name__=='__main__':
    host='0.0.0.0' if CLOUD else '127.0.0.1'
    port=int(os.environ.get('PORT','10000' if CLOUD else '8765'))
    print(f'铁路智选 listening on {host}:{port}',flush=True)
    if not CLOUD: webbrowser.open(f'http://{host}:{port}')
    ThreadingHTTPServer((host,port),Handler).serve_forever()
