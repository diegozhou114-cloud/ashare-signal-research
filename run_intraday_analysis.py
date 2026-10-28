"""每个交易日盘中分析：只写观察报告，不训练、不改模型。"""
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import subprocess,sys
ROOT=Path('/var/minis/shared/ashare_signal');CN=ZoneInfo('Asia/Shanghai')
def run():
 day=datetime.now(CN).strftime('%Y%m%d');src=ROOT.parent.parent/'workspace'/f'current_intraday_report_{day}.py'
 # daily script is generated from the checked-in analyzer to keep reports reproducible.
 p=ROOT/'intraday_analysis.py'
 if not p.exists():raise RuntimeError('intraday_analysis.py missing')
 r=subprocess.run([sys.executable,str(p)],capture_output=True,text=True,timeout=120)
 print(r.stdout[-2000:]);
 if r.returncode: raise RuntimeError(r.stderr[-1000:])
if __name__=='__main__':run()
