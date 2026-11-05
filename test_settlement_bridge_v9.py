"""Meaningful boundaries for physical accounting and fixed holding selection."""
import unittest

import pandas as pd

from asr_settlement_v9 import holding_exposures
from settlement_bridge_v9 import replay_event_orders,require_model_qualification


def fixture():
    sessions=pd.bdate_range('2024-06-03',periods=5)
    bars=pd.DataFrame(dict(date=sessions,raw_open=[10,10,9,9,9],raw_close=[10,10,9,9,9],
                           adjust_factor=[1,1,10/9,10/9,10/9]))
    event=dict(event_id='cash',symbol='sh600036',announcement_date='2024-05-31',
        record_date='2024-06-04',ex_date='2024-06-05',pay_date='2024-06-06',cash_per_share='1',
        bonus_per_share='0',transfer_per_share='0',primary_verified=True,primary_sha256='a'*64)
    orders=[dict(date=sessions[0],symbol='sh600036',side='buy',quantity=1000),
            dict(date=sessions[-1],symbol='sh600036',side='sell',quantity='all')]
    return sessions,bars,event,orders


class TestPhysicalBridge(unittest.TestCase):
    def test_physical_shares_not_rebased_and_cash_not_advanced(self):
        days,b,e,orders=fixture();r=replay_event_orders(orders,{'sh600036':b},days,[e],slippage_bps=0)
        snapshots=r['snapshots']
        self.assertEqual(snapshots[2]['physical_shares']['sh600036'],1000)
        self.assertEqual(snapshots[2]['dividend_receivable'],'1000.00')
        self.assertEqual(snapshots[2]['cash'],snapshots[1]['cash'])
        receipts=r['receipts'];pay=[x for x in receipts if x['kind']=='cash_dividend']
        self.assertEqual(pay[0]['date'],'2024-06-06')
        self.assertEqual(r['final_snapshot']['locked_tax'],'200.00')
        self.assertFalse(any(x['kind']=='tax_debit' for x in receipts))

    def test_future_factor_mutation_cannot_create_physical_shares(self):
        days,b,e,orders=fixture();a=replay_event_orders(orders,{'sh600036':b},days,[e])
        b['adjust_factor']=1000
        z=replay_event_orders(orders,{'sh600036':b},days,[e])
        self.assertEqual(a,z)

    def test_same_day_exit_reentry_keeps_daily_net_tax_holding_period(self):
        days,b,e,orders=fixture()
        orders[1:1]=[dict(date=days[2],symbol='sh600036',side='sell',quantity=500),
                     dict(date=days[2],symbol='sh600036',side='buy',quantity=500)]
        r=replay_event_orders(orders,{'sh600036':b},days,[e])
        self.assertEqual(r['snapshots'][2]['locked_tax'],'0')
        self.assertEqual(r['final_snapshot']['locked_tax'],'200.00')

    def test_t1_exit_rejected(self):
        days,b,e,orders=fixture();orders[-1]['date']=days[0]
        with self.assertRaisesRegex(ValueError,'T\\+1'):
            replay_event_orders(orders,{'sh600036':b},days,[e])

    def test_missing_exact_open_or_close_rejected(self):
        days,b,e,orders=fixture();b=b.iloc[1:]
        with self.assertRaisesRegex(ValueError,'exact raw order'):
            replay_event_orders(orders,{'sh600036':b},days,[e])
        days,b,e,orders=fixture();b=b.drop(1)
        with self.assertRaisesRegex(ValueError,'exact raw closing'):
            replay_event_orders(orders,{'sh600036':b},days,[e])

    def test_unverified_and_unsupported_actions_rejected(self):
        days,b,e,orders=fixture();e['primary_verified']=False
        with self.assertRaises(ValueError):replay_event_orders(orders,{'sh600036':b},days,[e])
        e['primary_verified']=True;e['bonus_per_share']='0.5'
        with self.assertRaises(ValueError):replay_event_orders(orders,{'sh600036':b},days,[e])

    def test_insufficient_cash_cannot_resize_or_drop_orders(self):
        days,b,e,orders=fixture()
        with self.assertRaisesRegex(ValueError,'Insufficient'):
            replay_event_orders(orders,{'sh600036':b},days,[e],initial_cash=1000)

    def test_false_or_unknown_model_qualification_rejected(self):
        for e in [{},{'complete_event_coverage':True},{'complete_event_coverage':1}]:
            with self.assertRaisesRegex(ValueError,'Full physical model replay blocked'):
                require_model_qualification(e)


class TestHoldingEvidence(unittest.TestCase):
    def test_entry_record_close_exit_ex_open_entitled_but_record_open_exit_not(self):
        e=pd.DataFrame([dict(symbol='sh600036',record_date='2024-06-04',ex_date='2024-06-05')])
        b=pd.DataFrame([dict(symbol='sh600036',batch_id=i,entry_date=a,exit_date=z) for i,a,z in
                        [(0,'2024-06-04','2024-06-05'),(1,'2024-06-03','2024-06-04'),
                         (2,'2024-06-05','2024-06-06')]])
        x=holding_exposures(e,b,'2024-06-07')
        self.assertEqual(x.batch_id.tolist(),[0])

    def test_proxy_never_becomes_primary_evidence_or_requires_pnl(self):
        e=pd.DataFrame([dict(symbol='sh600036',record_date=None,ex_date='2024-06-05',primary_event_verified=False)])
        b=pd.DataFrame([dict(symbol='sh600036',batch_id=1,entry_date='2024-06-03',exit_date=None)])
        x=holding_exposures(e,b,'2024-06-07')
        self.assertEqual(x.entitlement_evidence.tolist(),['factor_proxy_only'])
        self.assertFalse(x.primary_event_verified.any())

    def test_open_position_keeps_cutoff_record_entitlement_but_not_future_events(self):
        e=pd.DataFrame([dict(symbol='sh600036',record_date=d,ex_date=x) for d,x in
                        [('2024-06-07','2024-06-11'),('2024-06-11','2024-06-12')]])
        b=pd.DataFrame([dict(symbol='sh600036',batch_id=1,entry_date='2024-06-03',exit_date=None)])
        x=holding_exposures(e,b,'2024-06-07')
        self.assertEqual(x.record_date.tolist(),['2024-06-07'])


if __name__=='__main__':unittest.main()
