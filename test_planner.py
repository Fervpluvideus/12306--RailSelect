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
if __name__=='__main__': unittest.main()
