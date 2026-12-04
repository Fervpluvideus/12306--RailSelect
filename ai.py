"""Optional OpenAI-compatible preference extraction. No ticket data or credentials in prompt."""
import os,json,urllib.request
from datetime import datetime,timezone,timedelta
ALLOWED={'from','to','date','budget','max_hours','sleep_start','sleep_end','hour_value','sleep_penalty','min_transfer','max_wait','hubs','require_bed','split','transfer','mixed'}
def interpret(text):
    if not text.strip() or len(text)>1500: raise ValueError('请输入 1–1500 字出行偏好')
    key=os.getenv('RAIL_AI_KEY'); base=os.getenv('RAIL_AI_BASE'); model=os.getenv('RAIL_AI_MODEL')
    if not all([key,base,model]): raise ValueError('请按 README 配置 RAIL_AI_KEY、RAIL_AI_BASE、RAIL_AI_MODEL')
    if not base.startswith('https://'): raise ValueError('模型 API 必须使用 HTTPS')
    today=datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    sysmsg=f'你是铁路出行偏好解析器。北京时间今天 {today}。只输出 JSON 对象，禁止生成车次、票价、余票、订单。仅提取用户明确提供的字段，不猜测。字段：from,to（车站/地名），date (YYYY-MM-DD)，budget (元)，max_hours (小时)，sleep_start,sleep_end (HH:MM)，hour_value,sleep_penalty (元/小时)，min_transfer (分钟)，max_wait (小时)，hubs (逗号分隔车站名)，require_bed,split,transfer,mixed (布尔值)。未提供的字段省略。'
    payload={'model':model,'messages':[{'role':'system','content':sysmsg},{'role':'user','content':text}],'temperature':0}
    req=urllib.request.Request(base.rstrip('/')+'/chat/completions',json.dumps(payload).encode(),{'Authorization':'Bearer '+key,'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=45) as response: data=json.load(response)
    s=data['choices'][0]['message']['content'].strip()
    if s.startswith('```'): s=s.removeprefix('```json').removeprefix('```').removesuffix('```').strip()
    obj=json.loads(s)
    if not isinstance(obj,dict): raise ValueError('模型未返回对象')
    return {k:v for k,v in obj.items() if k in ALLOWED and isinstance(v,(str,int,float,bool))}
