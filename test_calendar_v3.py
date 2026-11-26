import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from calendar_v3 import is_session,next_session,previous_session,sessions_2026
from research.archive_exchange_calendar import URL, parse
class T(unittest.TestCase):
 def test_holiday_weekend(self):
  self.assertFalse(is_session('2026-01-02'))
  self.assertFalse(is_session('2026-02-16'));self.assertFalse(is_session('2026-10-01'));self.assertFalse(is_session('2026-10-10'))
  self.assertTrue(is_session('2026-10-22'));self.assertTrue(is_session('2026-10-23'))
  self.assertEqual(str(next_session('2026-10-01').date()),'2026-10-08')
  self.assertEqual(str(previous_session('2026-10-08').date()),'2026-09-30')
 def test_unknown(self):
  with TemporaryDirectory() as folder, patch('calendar_v3.EXCHANGE_CALENDARS', Path(folder)):
   with self.assertRaises(ValueError):is_session('2027-01-04')
 def test_count(self):self.assertGreater(len(sessions_2026()),230);self.assertLess(len(sessions_2026()),260)

 def test_new_year_requires_a_matching_archived_notice(self):
  # A test schedule, independent of any future exchange publication.
  rows = {
   '元旦': '2027年1月1日（星期五）至1月3日（星期日）休市。',
   '春节': '2月8日（星期一）休市。',
   '清明节': '4月5日（星期一）休市。',
   '劳动节': '5月3日（星期一）休市。',
   '端午节': '6月9日（星期三）休市。',
   '中秋节': '9月15日（星期三）休市。',
   '国庆节': '10月1日（星期五）休市。',
  }
  table = ''.join(f'<tr><td>{name}：</td><td>{notice}</td></tr>' for name, notice in rows.items())
  html = f'<div class="sse_colContent"><strong>2027年休市安排</strong><div><table>{table}</table></div></div>'.encode()
  with TemporaryDirectory() as folder, patch('calendar_v3.EXCHANGE_CALENDARS', Path(folder)):
   archive = Path(folder) / '2027'
   archive.mkdir()
   (archive/'notice.html').write_bytes(html)
   schedule = dict(parse(html, 2027), source_url=URL, notice_sha256=hashlib.sha256(html).hexdigest())
   (archive/'schedule.json').write_text(json.dumps(schedule))
   self.assertEqual(next_session('2026-12-31').date().isoformat(), '2027-01-04')
   self.assertEqual(previous_session('2027-01-04').date().isoformat(), '2026-12-31')
   schedule['closed_weekdays'].remove('2027-01-01')
   (archive/'schedule.json').write_text(json.dumps(schedule))
   with self.assertRaisesRegex(ValueError, 'differ from the archived notice'):
    is_session('2027-01-01')
if __name__=='__main__':unittest.main(verbosity=2)
