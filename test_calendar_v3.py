import unittest,pandas as pd
from calendar_v3 import is_session,next_session,previous_session,sessions_2026
class T(unittest.TestCase):
 def test_holiday_weekend(self):
  self.assertFalse(is_session('2026-02-16'));self.assertFalse(is_session('2026-10-01'));self.assertFalse(is_session('2026-10-10'))
  self.assertTrue(is_session('2026-10-22'));self.assertTrue(is_session('2026-10-23'))
  self.assertEqual(str(next_session('2026-10-01').date()),'2026-10-08')
  self.assertEqual(str(previous_session('2026-10-08').date()),'2026-09-30')
 def test_unknown(self):
  with self.assertRaises(ValueError):is_session('2027-01-04')
 def test_count(self):self.assertGreater(len(sessions_2026()),230);self.assertLess(len(sessions_2026()),260)
if __name__=='__main__':unittest.main(verbosity=2)
