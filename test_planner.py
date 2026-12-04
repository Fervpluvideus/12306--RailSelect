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
if __name__=='__main__': unittest.main()
