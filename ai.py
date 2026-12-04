"""Per-request DeepSeek BYOK. Keys are not persisted or included in prompts."""
import os,json,urllib.request,urllib.error
from urllib.parse import urlsplit
from time import monotonic
from datetime import datetime,timezone,timedelta
ALLOWED={'from','to','date','budget','max_hours','sleep_start','sleep_end','hour_value','sleep_penalty','min_transfer','max_wait','hubs','require_bed','split','transfer','mixed'}
def interpret(text,api_key='',model='deepseek-flash'):
    if not text.strip() or len(text)>1500: raise ValueError('请输入 1–1500 字出行偏好')
    base,key,model=model_config(api_key,model)
    today=datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    sysmsg=f'你是铁路出行偏好解析器。北京时间今天 {today}。只输出 JSON 对象，禁止生成车次、票价、余票、订单。仅提取用户明确提供的字段，不猜测。字段：from,to（车站/地名），date (YYYY-MM-DD)，budget (元)，max_hours (小时)，sleep_start,sleep_end (HH:MM)，hour_value,sleep_penalty (元/小时)，min_transfer (分钟)，max_wait (小时)，hubs (逗号分隔车站名)，require_bed,split,transfer,mixed (布尔值)。未提供的字段省略。'
    payload={'model':model,'messages':[{'role':'system','content':sysmsg},{'role':'user','content':text}],'temperature':0,'max_tokens':800,'thinking':{'type':'disabled'}}
    headers={'Content-Type':'application/json'}
    if key: headers['Authorization']='Bearer '+key
    req=urllib.request.Request(base+'/chat/completions',json.dumps(payload).encode(),headers)
    data=model_request(req,timeout=30)
    s=data['choices'][0]['message']['content'].strip()
    if s.startswith('```'): s=s.removeprefix('```json').removeprefix('```').removesuffix('```').strip()
    obj=json.loads(s)
    if not isinstance(obj,dict): raise ValueError('模型未返回对象')
    return {k:v for k,v in obj.items() if k in ALLOWED and isinstance(v,(str,int,float,bool))}

MODELS=('deepseek-flash','deepseek-v4-pro')

def model_config(api_key='',model='deepseek-flash'):
    if not isinstance(api_key,str): raise ValueError('请输入自己的 DeepSeek API Key')
    key=api_key.strip()
    if not key or len(key)>256 or not key.startswith('sk-') or any(c.isspace() or ord(c)<33 or ord(c)>126 for c in key):
        raise ValueError('请输入有效的个人 DeepSeek API Key（sk- 开头）')
    if model not in MODELS: raise ValueError('不支持的 DeepSeek 模型')
    # Never fall back to a server environment key; no user-controlled API destination.
    return 'https://api.deepseek.com',key,model

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def model_request(request,timeout):
    # Prevent credentials from following redirects. TLS verification is enabled by default.
    try:
        with urllib.request.build_opener(NoRedirect()).open(request,timeout=timeout) as res:
            return json.load(res)
    except urllib.error.HTTPError as e:
        msg={401:'API Key 无效或已撤销',402:'你的 DeepSeek 账户余额不足',429:'DeepSeek 请求频率超限'}.get(e.code,f'DeepSeek 接口错误 HTTP {e.code}')
        raise RuntimeError(msg) from None
    except (urllib.error.URLError,TimeoutError):
        raise RuntimeError('DeepSeek 接口暂时无法连接或超时') from None
    except (ValueError,TypeError):
        raise RuntimeError('DeepSeek 返回格式异常') from None

PROPS={
    'from':{'type':'string','description':'准确的出发铁路车站名称'},
    'to':{'type':'string','description':'准确的到达铁路车站名称'},
    'date':{'type':'string','description':'中国当地乘车日期 YYYY-MM-DD'},
}
PREFS={
    'budget':{'type':'number'},'max_hours':{'type':'number'},
    'sleep_start':{'type':'string'},'sleep_end':{'type':'string'},
    'hour_value':{'type':'number'},'sleep_penalty':{'type':'number'},
    'min_transfer':{'type':'number'},'max_wait':{'type':'number'},
    'hubs':{'type':'string','description':'最多三个额外中转站，英文逗号分隔'},
    'require_bed':{'type':'boolean'},'split':{'type':'boolean'},
    'transfer':{'type':'boolean'},'mixed':{'type':'boolean'}
}
def tool(name,description,props):
    return {'type':'function','function':{'name':name,'description':description,
        'parameters':{'type':'object','properties':props,'required':['from','to','date'],'additionalProperties':False}}}
TOOLS=[tool('query_direct','查询该日期两站之间全部直达车次和余票，普通查询只需调用一次。',PROPS),
       tool('plan_routes','实时核验同车分段、同站换乘、昼座夜卧、高普混搭及综合排序。仅在用户需要复杂规划时调用，范围有限。',{**PROPS,**PREFS})]

def ask_agent(text,dispatch,live=True,api_key='',model='deepseek-flash'):
    if not text.strip() or len(text)>1500: raise ValueError('请输入 1–1500 字出行要求')
    base,key,model=model_config(api_key,model)
    today=datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    system=f'你是铁路出行助手。北京时间今天 {today}。必须通过工具查询实时车次、余票及票价，不能凭记忆生成。普通A到B查询仅调用 query_direct，复杂方案调用 plan_routes。明确区分未知票价、售罄、查询失败、模拟数据与真实余票。不得假设未查询的方案可购，不得声称已下单。若缺出发站、到达站或日期，直接询问。搜索预算有限。工具返回的方案编号及字段是唯一可核验的结果。'
    if not live: system+=' 当前为模拟模式，必须明确说明所有数据均为虚构。'
    messages=[{'role':'system','content':system},{'role':'user','content':text}]
    evidence=[]; calls=0; deadline=monotonic()+85
    for _ in range(4):
        remaining=deadline-monotonic()
        if remaining<2: break
        payload={'model':model,'messages':messages,'tools':TOOLS,'tool_choice':'auto','max_tokens':1600}
        if base.startswith('https://api.deepseek.com'): payload['thinking']={'type':'disabled'}
        headers={'Content-Type':'application/json'}
        if key: headers['Authorization']='Bearer '+key
        request=urllib.request.Request(base+'/chat/completions',json.dumps(payload,ensure_ascii=False).encode(),headers)
        try:
            data=model_request(request,timeout=min(30,remaining))
            m=data['choices'][0]['message']
        except urllib.error.HTTPError as e:
            raise RuntimeError(f'模型接口返回 HTTP {e.code}，请检查 API 地址、模型名称和额度') from None
        except RuntimeError:
            if evidence: break
            raise
        tool_calls=m.get('tool_calls') or []
        if not tool_calls:
            return {'answer':m.get('content') or '模型未返回文字。','evidence':evidence,'live':live,'tool_count':calls}
        assistant={'role':'assistant','content':m.get('content'),'tool_calls':tool_calls}
        if m.get('reasoning_content') is not None: assistant['reasoning_content']=m['reasoning_content']
        messages.append(assistant)
        for tc in tool_calls:
            name=tc.get('function',{}).get('name')
            result={'error':'已达到工具调用上限'}
            if calls<2 and monotonic()<deadline-2:
                calls+=1
                try:
                    args=json.loads(tc['function']['arguments'])
                    if not isinstance(args,dict) or name not in ('query_direct','plan_routes'): raise ValueError('无效工具参数')
                    result=dispatch(name,args)
                    evidence.append({'tool':name,'result':result})
                except Exception as e:
                    result={'error':str(e)[:200]}
                    evidence.append({'tool':name,'result':result})
            # Keep model context bounded; full results remain in evidence shown to the user.
            compact=dict(result)
            if 'trains' in compact:
                compact['trains']=compact['trains'][:100]
                compact['returned_count']=len(result['trains'])
            if 'results' in compact: compact['results']=compact['results'][:10]
            messages.append({'role':'tool','tool_call_id':tc['id'],'content':json.dumps(compact,ensure_ascii=False)})
    return {'answer':'已返回工具查询结果；模型未在本轮预算内完成进一步分析。请以真实查询结果为准。','evidence':evidence,'live':live,'tool_count':calls}
