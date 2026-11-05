"""Historical-evidence and physical-cash boundary checks, independent of PnL."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pandas as pd

from asr_data_qualification import action_rows, daily_status, factor_gaps, status_rows
from cash_settlement import CashDividendLedger
from asr_reference_ingest import collect_one


def event(**changes):
    e=dict(event_id='fixture',symbol='sh600036',announcement_date='2024-07-04',
           record_date='2024-07-10',ex_date='2024-07-11',pay_date='2024-07-15',
           cash_per_share=2,bonus_per_share=0,transfer_per_share=0,
           primary_verified=True,primary_sha256='a'*64)
    return e|changes


class StatusEvidence(unittest.TestCase):
    def test_factor_date_match_never_qualifies_and_missing_event_stays_gap(self):
        b=pd.DataFrame(dict(date=pd.to_datetime(['2024-07-10','2024-07-11']),
                            raw_close=[100,98],adjust_factor=[1,100/98]))
        gap=factor_gaps('sh600036',b,pd.DataFrame())
        self.assertIn('no_candidate_event',gap[0]['issues'])
        a=pd.DataFrame([dict(ex_date='2024-07-11',event_id='fixture',candidate_cash_schema_ok=True,
                            bonus_per_share=0,transfer_per_share=0,cash_per_share=2)])
        gap=factor_gaps('sh600036',b,a)
        self.assertEqual(gap[0]['candidate_events'],1)
        self.assertNotIn('ratio_disagreement',gap[0]['issues'])
        self.assertIn('primary_event_not_verified',gap[0]['issues'])
        self.assertFalse(gap[0]['settlement_qualified'])
        a.loc[0,'cash_per_share']=1
        self.assertIn('cash_only_factor_ratio_disagreement',factor_gaps('sh600036',b,a)[0]['issues'])

    def test_explicit_unknowns_price_and_identity_conflicts(self):
        rec=dict(error_code='0',query=dict(start='2024-01-01',end='2024-01-05'),observed_at='2026-11-05',
            fields=['date','code','open','close','volume','tradestatus','isST'],
            rows=[['2024-01-02','sh.600036','10','10','1000','1','0'],
                  ['2024-01-03','sh.600036','10','10','1000','1',''],
                  ['2024-01-04','sh.600000','10','10','1000','1','1']])
        out=status_rows(rec,'sh600036');self.assertFalse(out.is_st.iloc[0]);self.assertTrue(pd.isna(out.is_st.iloc[1]));self.assertTrue(pd.isna(out.is_st.iloc[2]))
        bars=pd.DataFrame(dict(date=pd.to_datetime(['2024-01-02']),raw_open=[12],raw_close=[12],volume_shares=[1000]))
        out=status_rows(rec,'sh600036',bars);self.assertTrue(out.price_conflict.iloc[0]);self.assertTrue(pd.isna(out.is_st.iloc[0]))
        rec['rows'].append(rec['rows'][0])
        with self.assertRaisesRegex(ValueError,'Duplicate'):status_rows(rec,'sh600036')

    def test_no_forward_fill_or_future_name_or_global_pit_promotion(self):
        cal=pd.DatetimeIndex(['2015-12-31','2016-01-04','2016-01-05'])
        master=pd.DataFrame([dict(symbol='sh600036',identity_issues='',listing_date=pd.Timestamp('2000-01-01'),delisting_date=pd.NaT)])
        names=pd.DataFrame([dict(symbol='sh600036',effective_date=pd.Timestamp('2016-01-05'),after_name_state='risk_warning_name',name_chain_issue='')])
        evidence=pd.DataFrame(dict(date=[cal[0],cal[2]],is_st=[False,False],is_suspended=[False,False],identity_conflict=[False]*2,price_conflict=[False]*2,volume_conflict=[False]*2,observed_at=['2026-11-05']*2))
        d=daily_status('sh600036',cal,pd.DataFrame({'date':cal}),master,names,evidence)
        self.assertTrue(pd.isna(d.is_st.iloc[1]));self.assertFalse(d.name_risk_evidence.iloc[0]);self.assertTrue(d.status_name_conflict.iloc[2])
        self.assertFalse(d.eligible_reconstructed.any());self.assertFalse(d.pit_eligible.any())
        self.assertFalse(d.negative_st_history_validated.iloc[0])
        master.loc[0,'delisting_date']=cal[2]
        d=daily_status('sh600036',cal,None,master,names,None)
        self.assertFalse(d.within_reported_listing_interval.iloc[2]);self.assertTrue(d.is_st.isna().all())

    def test_dividend_units_and_missing_dates_are_not_assumed(self):
        r=dict(实施方案分红说明='10派19.72元(含税)',派息比例=19.72,送股比例=None,转增比例=None,
               实施方案公告日期='2024-07-04',股权登记日='2024-07-10',除权日='2024-07-11',派息日='2024-07-11',股份到账日=None)
        receipt=dict(rows=[r],observed_at='2026-11-05')
        out=action_rows(receipt,'sh600036');self.assertAlmostEqual(out.cash_per_share.iloc[0],1.972)
        self.assertTrue(out.candidate_cash_schema_ok.iloc[0]);self.assertFalse(out.settlement_supported.iloc[0]);self.assertFalse(out.primary_verified.iloc[0])
        r['派息日']=None;out=action_rows(receipt,'sh600036');self.assertFalse(out.candidate_cash_schema_ok.iloc[0])
        r['派息日']='2024-07-11';r['派息比例']=197.2
        out=action_rows(receipt,'sh600036');self.assertIn('per10_units',out.issues.iloc[0])


class CollectionEvidence(unittest.TestCase):
    def test_retry_keeps_failed_receipt_and_hash_checked_resume_skips_request(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'st').mkdir();outputs=[]
            def response(args,**kwargs):
                p=Path(args[args.index('--output')+1]);outputs.append(p)
                p.write_text(json.dumps(dict(rows=[] if len(outputs)==1 else [['fixture']],
                    query=dict(symbol='sh600036',start='2024-01-01',end='2024-01-31'))))
                return SimpleNamespace(returncode=1 if len(outputs)==1 else 0,stdout='',stderr='first failure')
            job=('st','sh600036',root,'2024-01-01','2024-01-31',2,45)
            with patch('asr_reference_ingest.subprocess.run',side_effect=response),patch('asr_reference_ingest.time.sleep'):
                status=collect_one(job)
            self.assertTrue(status['ok']);self.assertEqual(len(status['attempt_files']),2)
            self.assertEqual(json.loads(outputs[0].read_text())['rows'],[])
            self.assertEqual(json.loads(outputs[1].read_text())['rows'],[['fixture']])
            with patch('asr_reference_ingest.subprocess.run') as run:
                self.assertEqual(collect_one(job),status);run.assert_not_called()

    def test_timeout_and_resumed_failure_never_overwrite_evidence(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'st').mkdir()
            job=('st','sh600036',root,'2024-01-01','2024-01-31',1,45)
            with patch('asr_reference_ingest.subprocess.run',side_effect=subprocess.TimeoutExpired('fixture',45)):
                first=collect_one(job)
            self.assertFalse(first['ok']);self.assertTrue(first['attempt_files'][0]['log_sha256'])
            before={p.name:p.read_bytes() for p in (root/'st').iterdir()}
            def success(args,**kwargs):
                Path(args[args.index('--output')+1]).write_text(json.dumps(dict(rows=[['fixture']],
                    query=dict(symbol='sh600036',start='2024-01-01',end='2024-01-31'))))
                return SimpleNamespace(returncode=0,stdout='',stderr='')
            with patch('asr_reference_ingest.subprocess.run',side_effect=success):second=collect_one(job)
            self.assertTrue(second['ok']);self.assertNotEqual(first['call_id'],second['call_id'])
            for name,content in before.items():
                if not name.endswith('__status.json'):self.assertEqual((root/'st'/name).read_bytes(),content)
            archives=list((root/'st').glob('*__previous_sh600036__status.json'))
            self.assertEqual(len(archives),1);self.assertEqual(json.loads(archives[0].read_text()),first)


class CashSettlement(unittest.TestCase):
    def test_normalized_event_dates_fingerprint_and_missing_calendar(self):
        b=self.book(event(record_date='2024-07-10T13:00:00',announcement_date='2024-07-04T13:00:00',
                          ex_date='2024-07-11T13:00:00',pay_date='2024-07-15T13:00:00'))
        self.assertEqual(b.events[0]['record_date'],'2024-07-10')
        with self.assertRaisesRegex(ValueError,'fingerprint'):self.book(event(primary_sha256='z'*64))
        with self.assertRaisesRegex(ValueError,'Record date missing'):
            CashDividendLedger(20000,pd.DatetimeIndex(['2024-07-08','2024-07-11','2024-07-15']),[event()])

    def book(self,e=None,capital=20000):
        return CashDividendLedger(capital,pd.bdate_range('2024-07-08','2024-08-30'),[e or event()])

    def test_record_close_entitlement_deferred_cash_and_tax_are_separate(self):
        b=self.book()
        b.on_open('2024-07-08');b.buy('sh600036',100,100);b.on_close()
        b.on_open('2024-07-09');b.on_close()
        b.on_open('2024-07-10');b.on_close()
        b.on_open('2024-07-11');s=b.snapshot({'sh600036':98})
        self.assertEqual(s['physical_shares']['sh600036'],100)
        self.assertEqual(s['cash'],'10000.00');self.assertEqual(s['dividend_receivable'],'200.00')
        self.assertEqual(s['dividend_tax_reserve'],'40.00');self.assertEqual(s['nav_cny'],'19960.00')
        self.assertEqual(s['available_cash'],'9960.00');b.sell('sh600036',100,98);b.on_close()
        b.on_open('2024-07-12');b.on_close();b.on_open('2024-07-15')
        s=b.snapshot({});self.assertEqual(s['cash'],'19800.00');self.assertEqual(s['dividend_receivable'],'200.00')
        self.assertEqual(s['available_cash'],'19760.00');self.assertEqual(s['nav_cny'],'19960.00')
        b.on_close();self.assertEqual(b.snapshot({})['cash'],'20000.00');b.on_open('2024-07-16')
        self.assertFalse(any(r['kind']=='tax_debit' for r in b.receipts))
        b.debit_tax(40,'external-tax-receipt');s=b.snapshot({})
        self.assertEqual(s['cash'],'19960.00');self.assertEqual(s['nav_cny'],'19960.00')
        with self.assertRaises(ValueError):b.debit_tax(40,'external-tax-receipt')

    def test_buyer_on_ex_date_receives_no_dividend_and_t1(self):
        b=self.book();b.on_open('2024-07-10');b.on_close();b.on_open('2024-07-11');b.buy('sh600036',100,98)
        before=deepcopy(b.lots)
        with self.assertRaisesRegex(ValueError,r'T\+1'):b.sell('sh600036',100,98)
        self.assertEqual(before,b.lots);b.on_close()
        b.on_open('2024-07-12');b.sell('sh600036',100,98);b.on_close();b.on_open('2024-07-15')
        self.assertEqual(len(b.claims),0);self.assertEqual(b.snapshot({})['cash'],'20000.00')

    def test_record_date_sale_is_excluded_and_no_duplicate_claims(self):
        b=self.book();b.on_open('2024-07-09');b.buy('sh600036',100,100);b.on_close()
        b.on_open('2024-07-10');b.sell('sh600036',100,100);b.on_close()
        with self.assertRaises(ValueError):b.on_close()
        self.assertEqual(b.claims,[])

    def test_fees_and_long_tax_errors_do_not_partially_mutate(self):
        b=self.book(capital=10000);b.on_open('2024-07-08');b.buy('sh600036',100,100);b.on_close()
        b.on_open('2024-07-09');before=deepcopy((b.lots,b.claims,b.cash))
        with self.assertRaises(ValueError):b.sell('sh600036',100,1,fees=101)
        self.assertEqual(before,(b.lots,b.claims,b.cash));b.on_close()
        for day in pd.bdate_range('2024-07-10','2024-08-06'):b.on_open(day);b.on_close()
        b.on_open('2024-08-07');before=deepcopy((b.lots,b.claims,b.cash))
        with self.assertRaisesRegex(ValueError,'tax beyond'):b.sell('sh600036',100,100)
        self.assertEqual(before,(b.lots,b.claims,b.cash));self.assertTrue(b.snapshot({'sh600036':100})['tax_reserve_is_upper_bound'])

    def test_partial_fifo_and_unsupported_actions(self):
        b=self.book(capital=40000);b.on_open('2024-07-08');first=b.buy('sh600036',100,100);b.on_close()
        b.on_open('2024-07-09');b.buy('sh600036',100,100);b.on_close()
        b.on_open('2024-07-10');b.on_close();b.on_open('2024-07-11');b.sell('sh600036',100,98)
        self.assertEqual(b.lots[first]['quantity'],0);self.assertEqual(b.claims[0]['remaining_qty'],0)
        self.assertEqual(str(b.claims[0]['locked_tax']),'40.00');self.assertEqual(b.claims[1]['remaining_qty'],100)
        for e in [event(bonus_per_share=.3),event(primary_verified=False),event(pay_date=None),event(ex_date='2014-07-11')]:
            with self.assertRaises(ValueError):self.book(e)
        with self.assertRaisesRegex(ValueError,'Ambiguous'):
            CashDividendLedger(20000,pd.bdate_range('2024-07-08','2024-07-15'),[event(),event(event_id='other')])


if __name__=='__main__':unittest.main()
