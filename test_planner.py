import unittest
from planner import *
from demo import Demo
from app import preferences
class TestPlanner(unittest.TestCase):
    def test_demo(self):
        r=plan(Demo(),'甲站','丁站','2026-12-05',DEFAULT.copy()); self.assertTrue(r['results']); self.assertIn('同车接续',r['winners']); self.assertIn('高普混搭',r['winners']); self.assertEqual(r['winners']['同车接续']['fare'],255); self.assertEqual(r['winners']['同车接续']['bed_hours'],8.0)
    def test_midnight(self):
        self.assertEqual(night_minutes(dt('2026-12-05','22:00'),dt('2026-12-06','08:00'),'23:00','07:00'),480)
    def test_wrong_connection(self):
        a=Leg('K1','a@1','甲','乙',dt('2026-12-05','20:00'),dt('2026-12-05','21:00'),'hard_seat',20);b=Leg('G1','b@1','乙','丙',dt('2026-12-05','21:10'),dt('2026-12-05','23:00'),'second_class',20);self.assertFalse(list(combine([[a],[b]],DEFAULT)))
    def test_budget(self):
        self.assertFalse(plan(Demo(),'甲站','丁站','2026-12-05',{**DEFAULT,'budget':1})['results'])
    def test_preference(self):
        with self.assertRaises(ValueError): preferences({'budget':'NaN'})
    def test_no_price_no_ticket(self):
        self.assertFalse(options([{'train_no':'x','can_web_buy':'Y','train_code':'K1','start_time':'10:00','arrive_time':'11:00','duration':'01:00','hard_seat':'有'}],'2026-12-05'))
    def test_connection_days(self):
        self.assertEqual(connection_days(dt('2026-12-05','12:00'),6),['2026-12-05'])
        self.assertEqual(connection_days(dt('2026-12-05','23:30'),1),['2026-12-05','2026-12-06'])
    def test_live_exhausted(self):
        provider=Live()
        provider.deadline=monotonic()-1
        self.assertEqual(provider.tickets('甲','乙','2026-12-05'),[])
        self.assertTrue(provider.stopped)
        self.assertEqual(provider.count,0)
    def test_live_first_failure(self):
        from unittest.mock import patch
        LIVE_CACHE.clear()
        provider=Live()
        with patch('planner.Path.is_file',return_value=True), patch('planner.subprocess.run',side_effect=subprocess.TimeoutExpired('client',8)) as run:
            self.assertEqual(provider.tickets('甲','乙','2026-12-05'),[])
            self.assertTrue(provider.stopped)
            self.assertEqual(provider.transfer('甲','乙','2026-12-05'),[])
            self.assertEqual(run.call_count,1)
    def test_live_cache(self):
        from unittest.mock import patch
        LIVE_CACHE.clear()
        with patch('planner.Path.is_file',return_value=True), patch('planner.subprocess.run',return_value=subprocess.CompletedProcess([],0,'{"rows":[{"train_code":"TEST"}]}','')) as run:
            self.assertEqual(Live().tickets('甲','乙','2026-12-05'),[{'train_code':'TEST'}])
            provider=Live()
            self.assertEqual(provider.tickets('甲','乙','2026-12-05'),[{'train_code':'TEST'}])
            self.assertEqual(provider.hits,1)
            self.assertEqual(run.call_count,1)
        LIVE_CACHE.clear()
    def test_direct_all_trains_one_query(self):
        provider=Demo()
        result=direct_trains(provider,'甲站','丁站','2026-12-05')
        self.assertEqual(result['queries'],1)
        self.assertEqual(len(result['trains']),3)
        self.assertIn('K002',[r['train'] for r in result['trains']])
        self.assertNotIn('secret_str',str(result))
    def test_direct_unknown_fare_and_sold_out(self):
        class Stub:
            count=1
            warnings=[]
            def tickets(self,*args):
                return [{'train_code':'K999','can_web_buy':'N','hard_seat':'无','hard_sleeper':'有'}]
        result=direct_trains(Stub(),'甲','乙','2026-12-05')
        row=result['trains'][0]
        self.assertFalse(row['can_buy'])
        self.assertEqual(row['seats'][0]['availability'],'无')
        self.assertIsNone(row['seats'][0]['fare'])
    def test_agent_executes_real_tool_protocol(self):
        from unittest.mock import patch
        from ai import ask_agent
        frames=[{'choices':[{'message':{'content':None,'tool_calls':[{'id':'test1','type':'function','function':{'name':'query_direct','arguments':'{"from":"甲站","to":"丁站","date":"2026-12-05"}'}}]}}]},
                {'choices':[{'message':{'content':'已查询测试数据。'}}]}]
        def respond(req,**kwargs):
            body=json.loads(req.data)
            if len(frames)==1:
                self.assertEqual(body['messages'][-1]['role'],'tool')
                self.assertEqual(body['messages'][-1]['tool_call_id'],'test1')
            self.assertEqual(req.get_header('Authorization'),'Bearer sk-test-user-a')
            self.assertNotIn('sk-test-user-a',req.data.decode())
            self.assertEqual(req.full_url,'https://api.deepseek.com/chat/completions')
            return frames.pop(0)
        def dispatch(name,args):
            self.assertEqual(name,'query_direct')
            return direct_trains(Demo(),args['from'],args['to'],args['date'])
        with patch('ai.model_request',side_effect=respond):
            result=ask_agent('模拟测试',dispatch,False,api_key='sk-test-user-a')
            self.assertEqual(result['tool_count'],1)
            self.assertEqual(len(result['evidence'][0]['result']['trains']),3)
            self.assertFalse(result['live'])
    def test_byok_no_server_key_fallback(self):
        from unittest.mock import patch
        from ai import model_config
        with patch.dict(os.environ,{'RAIL_AI_KEY':'sk-server-key','RAIL_AI_BASE':'https://example.invalid','RAIL_AI_MODEL':'wrong'}):
            with self.assertRaises(ValueError): model_config()
            self.assertEqual(model_config('sk-user-a'),('https://api.deepseek.com','sk-user-a','deepseek-flash'))
            self.assertEqual(model_config('sk-user-b','deepseek-v4-pro'),('https://api.deepseek.com','sk-user-b','deepseek-v4-pro'))
            with self.assertRaises(ValueError): model_config('sk-user-a','unknown')
    def test_byok_reject_redirect(self):
        from ai import NoRedirect
        self.assertIsNone(NoRedirect().redirect_request(None,None,302,'redirect',{},'https://example.invalid'))
    def test_ai_pool_preserves_route_families(self):
        p={**DEFAULT,'ai_match':True}
        result=plan(Demo(),'甲站','丁站','2026-12-05',p)
        self.assertTrue(any(r['mixed'] for r in result['results']))
        self.assertTrue(any(r['seat_switches'] for r in result['results']))
        self.assertTrue(any(not r['transfers'] and not r['seat_switches'] for r in result['results']))
        self.assertLessEqual(len(result['results']),80)
    def test_ai_ranking_uses_only_verified_ids_not_score(self):
        from unittest.mock import patch
        from ai import match_candidates
        rows=plan(Demo(),'甲站','丁站','2026-12-05',DEFAULT.copy())['results'][:3]
        self.assertGreaterEqual(len(rows),2)
        def respond(req,timeout):
            payload=json.loads(req.data)
            raw=json.loads(payload['messages'][1]['content'])
            self.assertNotIn('score',raw['candidates']['1'])
            self.assertEqual(payload['response_format'],{'type':'json_object'})
            return {'choices':[{'message':{'content':json.dumps({'summary':'test','matches':[{'id':'2','label':'第二项优先','reason':'test'},{'id':'999','reason':'invalid'},{'id':'1','reason':'test'}]})}}]}
        with patch('ai.model_request',side_effect=respond):
            result=match_candidates(rows,{'priority':'balanced'},'sk-test-user-a',live=False)
        self.assertEqual([m['id'] for m in result['matches']],['2','1'])
        self.assertEqual(result['matches'][0]['route'],rows[1])
    def test_ai_rank_invalid_does_not_fake_recommendation(self):
        from unittest.mock import patch
        from ai import match_candidates
        rows=plan(Demo(),'甲站','丁站','2026-12-05',DEFAULT.copy())['results']
        with patch('ai.model_request',return_value={'choices':[{'message':{'content':'{"matches":[{"id":"9999","reason":"bad"}]}'}}]}):
            with self.assertRaises(RuntimeError): match_candidates(rows,{},'sk-test-user-a',live=False)
    def test_autonomous_search_starts_with_ai_and_explores_new_hub(self):
        from unittest.mock import patch
        from agent_search import run_search
        class NoDirect(Demo):
            def tickets(self,a,b,d):
                if (a,b)==('甲站','丁站'):
                    self.count+=1
                    return []
                return super().tickets(a,b,d)
        provider=NoDirect()
        # No useful direct train; mock model must choose both legs on its own.
        def tc(name,args,ident):
            return {'id':ident,'type':'function','function':{'name':name,'arguments':json.dumps(args,ensure_ascii=False)}}
        rounds=[]
        def respond(req,timeout):
            payload=json.loads(req.data); messages=payload['messages']
            i=len(rounds); rounds.append(i)
            self.assertEqual(payload['thinking']['type'],'enabled')
            if i==0:
                self.assertEqual(provider.count,0)
                calls=[tc('query_intervals',{'intervals':[{'from':'甲站','to':'丁站','date':'2026-12-05'}]},'a')]
            elif i==1:
                self.assertEqual(messages[2]['reasoning_content'],'mock')
                calls=[tc('query_intervals',{'intervals':[{'from':'甲站','to':'乙站','date':'2026-12-05'},{'from':'乙站','to':'丁站','date':'2026-12-05'}]},'b')]
            elif i==2:
                data=json.loads(messages[-1]['content'])['intervals']
                first=next(t for t in data[0]['trains'] if t['train']=='K001')['tickets'][0]['id']
                second=next(t for t in data[1]['trains'] if t['train']=='K001')['tickets'][0]['id']
                calls=[tc('recommend_routes',{'routes':[{'legs':[first,second],'label':'昼座夜卧','reason':'模型自主查询组合'},{'legs':['L99999'],'label':'假','reason':'拒绝'}]},'c')]
            else:
                result=json.loads(messages[-1]['content'])
                self.assertEqual(len(result['accepted']),1)
                self.assertEqual(len(result['rejected']),1)
                return {'choices':[{'message':{'content':'已完成搜索','reasoning_content':'mock'}}]}
            return {'choices':[{'message':{'content':None,'reasoning_content':'mock','tool_calls':calls}}]}
        with patch('agent_search.model_request',side_effect=respond),patch('planner.plan',side_effect=AssertionError('不得调用固定候选规划器')):
            result=run_search(provider,'甲站','丁站','2026-12-05',DEFAULT.copy(),'sk-test-a','deepseek-flash',False,lambda fn,*args:fn(*args),True)
        self.assertEqual(result['match_status'],'matched')
        self.assertEqual(result['matches'][0]['route']['fare'],255)
        self.assertEqual(result['queries'],3)
        self.assertEqual(result['model_rounds'],4)
    def test_autonomous_search_rejects_broken_connections(self):
        from agent_search import Search
        provider=Demo()
        search=Search(provider,'甲站','丁站','2026-12-05',DEFAULT.copy(),False,lambda fn,*args:fn(*args))
        a=search.query_interval({'from':'甲站','to':'乙站','date':'2026-12-05'})
        b=search.query_interval({'from':'乙站','to':'丁站','date':'2026-12-05'})
        first=next(t for t in a['trains'] if t['train']=='K001')['tickets'][0]['id']
        second=next(t for t in b['trains'] if t['train']=='Z003')['tickets'][0]['id']
        with self.assertRaises(ValueError): search.verify([first,second])
        with self.assertRaises(ValueError): search.verify([first])
    def test_adaptive_query_survives_first_failure(self):
        from unittest.mock import patch
        LIVE_CACHE.clear()
        provider=Live(adaptive=True)
        with patch('planner.Path.is_file',return_value=True),patch('planner.subprocess.run',side_effect=[subprocess.TimeoutExpired('client',8),subprocess.CompletedProcess([],0,'{"rows":[{"train_code":"TEST"}]}','')]):
            self.assertEqual(provider.tickets('甲','乙','2026-12-05'),[])
            self.assertFalse(provider.stopped)
            self.assertEqual(provider.tickets('丙','丁','2026-12-05'),[{'train_code':'TEST'}])
        LIVE_CACHE.clear()
    def test_join_known_returns_full_itinerary_and_seat_switch(self):
        from agent_search import Search
        search=Search(Demo(),'甲站','丁站','2026-12-05',DEFAULT.copy(),False,lambda fn,*a:fn(*a))
        search.query_interval({'from':'甲站','to':'乙站','date':'2026-12-05'})
        search.query_interval({'from':'乙站','to':'丁站','date':'2026-12-05'})
        found=search.join_known(18)
        self.assertGreater(found['complete_count'],0)
        route=next(r['route'] for r in found['routes'] if r['route']['fare']==255)
        self.assertTrue(route['connections'][0]['same_train'])
        self.assertEqual(route['connections'][0]['station'],'乙站')
        self.assertEqual(route['connections'][0]['from_seat'],'硬座')
        self.assertEqual(route['connections'][0]['to_seat'],'硬卧')
        self.assertEqual(route['legs'][-1]['arr'],'2026-12-06T08:00')
    def test_query_onward_uses_actual_arrival_date(self):
        from agent_search import Search
        search=Search(Demo(),'甲站','丁站','2026-12-05',DEFAULT.copy(),False,lambda fn,*a:fn(*a))
        data=search.query_interval({'from':'甲站','to':'丁站','date':'2026-12-05'})
        lid=next(t for t in data['trains'] if t['train']=='K001')['tickets'][0]['id']
        result=search.dispatch('query_onward',{'leg_id':lid,'to':'其他站'})
        self.assertEqual(result['intervals'][0]['date'],'2026-12-06')
    def test_resumable_session_retains_partial_routes(self):
        from unittest.mock import patch
        from search_session import start,step,cancel,SESSIONS
        def tc(args):
            return {'id':'q','type':'function','function':{'name':'query_intervals','arguments':json.dumps({'intervals':args},ensure_ascii=False)}}
        responses=[{'choices':[{'message':{'tool_calls':[tc([{'from':'甲站','to':'乙站','date':'2026-12-05'}])],'reasoning_content':'mock'}}]},
                   {'choices':[{'message':{'tool_calls':[tc([{'from':'乙站','to':'丁站','date':'2026-12-05'}])],'reasoning_content':'mock'}}]}]
        token=start(Demo(),'甲站','丁站','2026-12-05',DEFAULT.copy(),'sk-test-a','deepseek-flash',False,300)
        try:
            with patch('search_session.model_request',side_effect=responses):
                a=step(token,'sk-test-a','deepseek-flash',lambda fn,*args:fn(*args))
                self.assertEqual(a['query_budget'],300)
                self.assertEqual(a['queries'],1)
                self.assertFalse(a['done'])
                b=step(token,'sk-test-a','deepseek-flash',lambda fn,*args:fn(*args))
                self.assertEqual(b['queries'],2)
                self.assertTrue(b['results'])
                self.assertEqual(b['match_status'],'verified_unranked')
                with self.assertRaises(ValueError):step(token,'sk-other','deepseek-flash',lambda fn,*args:fn(*args))
                self.assertNotIn('sk-test-a',repr(SESSIONS[token]))
        finally:cancel(token,'sk-test-a','deepseek-flash')
    def test_three_strategy_constraints(self):
        from agent_search import Search
        provider=Demo()
        p={**DEFAULT,'priority':'balanced'}
        search=Search(provider,'甲站','丁站','2026-12-05',p,False,lambda fn,*a:fn(*a))
        first=search.query_interval({'from':'甲站','to':'乙站','date':'2026-12-05'})
        second=search.query_interval({'from':'乙站','to':'丁站','date':'2026-12-05'})
        direct=search.query_interval({'from':'甲站','to':'丁站','date':'2026-12-05'})
        def lid(data,train,seat):
            return next(z['id'] for t in data['trains'] if t['train']==train for z in t['tickets'] if z['seat']==seat)
        hybrid=[lid(first,'G002','二等座'),lid(second,'Z003','硬卧')]
        classic=[lid(first,'K001','硬座'),lid(second,'K001','硬卧')]
        fast=[lid(direct,'G001','二等座')]
        self.assertTrue(search.verify(fast))
        self.assertTrue(search.verify(hybrid))
        self.assertTrue(search.verify(classic))
        p['priority']='hsr_sleeper'
        self.assertTrue(search.verify(hybrid)['strategy_metrics']['high_speed_sleeper_transfer'])
        with self.assertRaises(ValueError):search.verify(fast)
        with self.assertRaises(ValueError):search.verify(classic)
        p['priority']='classic_daynight'
        route=search.verify(classic)
        self.assertTrue(route['strategy_metrics']['pure_classic'])
        self.assertEqual(route['strategy_metrics']['night_bed_hours'],8.0)
        self.assertEqual(route['strategy_metrics']['day_hard_seat_hours'],7.83)
        with self.assertRaises(ValueError):search.verify(hybrid)
        with self.assertRaises(ValueError):search.verify(fast)
        self.assertTrue(search.join_known()['routes'])
    def test_balanced_allows_high_speed_to_high_speed(self):
        from agent_search import Search
        search=Search(Demo(),'甲站','丁站','2026-12-05',{**DEFAULT,'priority':'balanced'},False,lambda fn,*a:fn(*a))
        a=Leg('G1','a@1','甲站','乙站',dt('2026-12-05','09:00'),dt('2026-12-05','11:00'),'second_class',80)
        b=Leg('G2','b@1','乙站','丁站',dt('2026-12-05','11:45'),dt('2026-12-05','13:00'),'second_class',60)
        search.legs={'L1':(a,'甲站','乙站'),'L2':(b,'乙站','丁站')}
        self.assertEqual(search.verify(['L1','L2'])['fare'],140)
    def test_sleeper_then_morning_high_speed(self):
        from agent_search import Search
        search=Search(Demo(),'甲站','丁站','2026-12-05',{**DEFAULT,'priority':'hsr_sleeper'},False,lambda fn,*a:fn(*a))
        a=Leg('K1','a@1','甲站','乙站',dt('2026-12-05','22:00'),dt('2026-12-06','07:00'),'hard_sleeper',120)
        b=Leg('G2','b@1','乙站','丁站',dt('2026-12-06','07:45'),dt('2026-12-06','10:00'),'second_class',90)
        search.legs={'L1':(a,'甲站','乙站'),'L2':(b,'乙站','丁站')}
        r=search.verify(['L1','L2'])
        self.assertEqual(r['bed_hours'],8.0)
        self.assertEqual(r['strategy_metrics']['day_hsr_hours'],2.25)
        self.assertTrue(r['strategy_metrics']['high_speed_sleeper_transfer'])
    def test_algorithm_no_model_credentials_and_three_strategies(self):
        from algorithm_search import start,step,cancel
        from unittest.mock import patch
        for mode in ('balanced','hsr_sleeper','classic_daynight'):
            p={**DEFAULT,'priority':mode,'hour_value':30}
            with patch('ai.model_request',side_effect=AssertionError('algorithm must never call AI')):
                v=start(Demo(),'甲站','丁站','2026-12-05',p,False,60)
                token=v['session']
                try:
                    for _ in range(45):
                        v=step(token,lambda fn,*args:fn(*args))
                        if v['done']:break
                    self.assertTrue(v['results'],mode)
                    self.assertEqual(v['engine'],'algorithm')
                    self.assertGreater(v['combinations_checked'],0)
                    self.assertEqual(v['strategy'],mode)
                    if mode=='hsr_sleeper':
                        self.assertTrue(all(r['strategy_metrics']['high_speed_sleeper_transfer'] for r in v['results']))
                    if mode=='classic_daynight':
                        self.assertTrue(all(r['strategy_metrics']['pure_classic'] for r in v['results']))
                        self.assertTrue(any(r['fare']==255 for r in v['results']))
                finally:cancel(token)
    def test_algorithm_balanced_ranking_and_pareto(self):
        from agent_search import Search
        p={**DEFAULT,'priority':'balanced','hour_value':30}
        s=Search(Demo(),'甲站','丁站','2026-12-05',p,False,lambda fn,*a:fn(*a))
        for a,b in [('甲站','丁站'),('甲站','乙站'),('乙站','丁站')]:
            s.query_interval({'from':a,'to':b,'date':'2026-12-05'})
        out=s.join_known(12,ranked=True)
        self.assertTrue(out['routes'])
        vals=[r['route']['algorithm_rank'] for r in out['routes']]
        self.assertEqual(vals,sorted(vals))
        self.assertTrue(out['pareto'])
    def test_timetable_index_from_gtfs(self):
        import tempfile,zipfile
        from pathlib import Path
        from timetable import Topology
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'feed.zip'
            with zipfile.ZipFile(path,'w') as z:
                z.writestr('stops.txt','stop_id,stop_name,stop_lat,stop_lon\na,甲站,30,110\nb,乙站,31,111\nc,丁站,32,112\n')
                z.writestr('trips.txt','trip_id,trip_short_name\nx,G1\ny,K2\n')
                z.writestr('stop_times.txt','trip_id,stop_id,stop_sequence\nx,a,1\nx,b,2\ny,b,1\ny,c,2\n')
            top=Topology(path)
            self.assertTrue(top.available)
            self.assertIn('乙站',top.hubs('甲站','丁站'))
if __name__=='__main__': unittest.main()
