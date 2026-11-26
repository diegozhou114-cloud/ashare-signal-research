"""沪深交易日历。2026 年以冻结表为准，未来年份读取已核验的休市公告。"""
from pathlib import Path
import json
import pandas as pd
from datetime import datetime
from zoneinfo import ZoneInfo
ROOT=Path(__file__).resolve().parent;CN=ZoneInfo('Asia/Shanghai')
EXCHANGE_CALENDARS = ROOT / 'data_research' / 'asr_exchange_calendar'
# 官方上交所/深交所通知检索记录与已核验的2026休市区间。
OFFICIAL_SOURCES=[
 {'url':'https://www.sse.com.cn/disclosure/dealinstruc/closed/','title':'上海证券交易所交易日历/休市安排入口'},
 {'url':'https://www.szse.cn/disclosure/notice/general/index.html','title':'深圳证券交易所通知公告入口'},
 {'url':'https://www.gov.cn/zhengce/content/202511/content_7040000.htm','title':'国务院办公厅节假日安排（如页面版本可用）'}]
# 2026交易所休市：元旦1/1-1/3、春节2/15-2/23、清明4/4-4/6、劳动节5/1-5/5、端午6/19-6/21、中秋9/25-9/27、国庆10/1-10/7；周末自然休市。
# 证券交易所另有临时安排时需更新，不将周末补班当交易日。
HOLIDAYS_2026=pd.to_datetime(['2026-01-01','2026-01-02','2026-02-16','2026-02-17','2026-02-18','2026-02-19','2026-02-20','2026-02-23','2026-04-06','2026-05-01','2026-05-04','2026-05-05','2026-06-19','2026-09-25','2026-10-01','2026-10-02','2026-10-05','2026-10-06','2026-10-07'])
# 明确使用官方休市日列表作为黑名单，周一至周五其他日期才可能是交易日。
def is_session(date):
    day = pd.Timestamp(date).normalize()
    if day.year == 2026:
        return day.weekday() < 5 and day not in set(HOLIDAYS_2026)
    if day.year < 2026:
        raise ValueError(f'未知年份{day.year}：没有可靠交易日历')
    from research.archive_exchange_calendar import closed_days

    closures = closed_days(day.year, EXCHANGE_CALENDARS / str(day.year))
    return day.weekday() < 5 and day.date().isoformat() not in closures
def sessions_2026(start='2026-01-01',end='2026-12-31'):
 d=pd.date_range(start,end,freq='D');return pd.DatetimeIndex([x for x in d if is_session(x)])
def next_session(date):
 d=pd.Timestamp(date).normalize()+pd.Timedelta(days=1)
 for _ in range(370):
  if is_session(d):return d
  d+=pd.Timedelta(days=1)
 raise RuntimeError('next session not found')
def previous_session(date):
 d=pd.Timestamp(date).normalize()-pd.Timedelta(days=1)
 for _ in range(370):
  if is_session(d):return d
  d-=pd.Timedelta(days=1)
 raise RuntimeError('previous session not found')
def save_audit(observed=None):
 out=ROOT/'reports_v3';out.mkdir(exist_ok=True)
 obj={'generated_at':datetime.now(CN).isoformat(),'official_sources':OFFICIAL_SOURCES,'known_years':[2026],'holiday_blacklist_2026':[str(x.date())for x in HOLIDAYS_2026],'checks':{'2026-02-16':is_session('2026-02-16'),'2026-10-01':is_session('2026-10-01'),'2026-10-10':is_session('2026-10-10'),'2026-10-22':is_session('2026-10-22'),'2026-10-23':is_session('2026-10-23')},'limitation':'2026年官方通知链接需人工定期复核；未覆盖2027及以后，不按周末推测。'}
 (out/'calendar_v3.json').write_text(json.dumps(obj,ensure_ascii=False,indent=2));return obj
if __name__=='__main__':print(json.dumps(save_audit(),ensure_ascii=False,indent=2))
