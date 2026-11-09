"""Conversion, continuous-tax-context and independent reconciliation boundaries."""
import copy
from decimal import Decimal
import unittest

import pandas as pd

from asr_cash_v14 import connected_components, physical_orders, eligible_events, check_bars, run_case
from audit_asr_cash_v14 import component_for, independent_trace
from settlement_bridge_v9 import replay_event_orders


class CashV14Tests(unittest.TestCase):
    def setUp(self):
        self.b = dict(batch_id=1,symbol='sz000016',entry_date='2020-07-07',exit_date='2020-07-10',closed=True)
        base = dict(symbol='sz000016',batch_id=1,status='filled',raw_price=10,execution_price=10,
                    notional=1000,commission=5,transfer_fee=.02,stamp_tax=0)
        self.original = pd.DataFrame([dict(base,date='2020-07-07',side='buy',requested_qty=100,filled_qty=100,source_order_row=0),
            dict(base,date='2020-07-10',side='sell',requested_qty=101.234567,filled_qty=101.234567,source_order_row=4)])
        self.calendar = pd.bdate_range('2020-07-07','2020-07-14')
        self.bars = pd.DataFrame(dict(date=self.calendar,raw_open=10.,raw_close=10.,source_row_valid=True,is_suspended=False,is_st=False))
        self.event = dict(event_id='cash',symbol='sz000016',record_date='2020-07-08',ex_date='2020-07-09',
            pay_date='2020-07-13',announcement_date='2020-07-06',cash_per_share='.1',bonus_per_share='0',transfer_per_share='0',
            primary_verified=True,primary_sha256='a'*64)
        self.case = dict(case_id='test',mode='isolated',symbol='sz000016',target_events=['cash'])
        self.catalog = pd.DataFrame([dict(symbol='sz000016',record_date='2020-07-08',ex_date='2020-07-09')])

    def translated(self):
        return physical_orders([self.b],self.original)

    def test_synthetic_exit_becomes_original_integer_shares(self):
        rows = self.translated()
        self.assertEqual([o['quantity'] for o in rows],[100,100])
        self.assertEqual(rows[1]['original_filled_qty'],'101.234567')
        self.assertEqual([o['source_order_row'] for o in rows],[0,4])

    def test_partial_and_ambiguous_fills_rejected(self):
        for mode in ['partial','multiple']:
            rows = self.original.copy()
            if mode == 'partial': rows.loc[1,'requested_qty'] = 102
            else: rows = pd.concat([rows,rows.iloc[[1]]])
            with self.subTest(mode=mode),self.assertRaisesRegex(ValueError,'partial'):
                physical_orders([self.b],rows)

    def test_fractional_buy_and_open_component_rejected(self):
        rows = self.original.copy();rows.loc[0,['requested_qty','filled_qty']] = 100.5
        with self.assertRaisesRegex(ValueError,'round lot'): physical_orders([self.b],rows)
        with self.assertRaisesRegex(ValueError,'Open'): physical_orders([dict(self.b,closed=False)],self.original)

    def test_inclusive_components_include_bridge_non_target_and_open(self):
        data = pd.DataFrame([self.b,dict(self.b,batch_id=2,entry_date='2020-07-10',exit_date='2020-07-14'),
            dict(self.b,batch_id=3,entry_date='2020-07-14',exit_date=None,closed=False),
            dict(self.b,batch_id=4,entry_date='2020-06-01',exit_date='2020-06-02')])
        groups = connected_components(data,'2020-07-31')
        self.assertEqual([[b['batch_id'] for b in g] for g in groups],[[4],[1,2,3]])
        self.assertEqual(component_for(data,1,'2020-07-31'),[1,2,3])

    def test_unknown_entitlement_blocks_and_record_exit_excludes(self):
        rows = self.translated();events = {('sz000016','2020-07-09'):self.event}
        self.assertEqual(eligible_events(rows,self.catalog,events),[self.event])
        catalog = pd.concat([self.catalog,pd.DataFrame([dict(symbol='sz000016',record_date='2020-07-09',ex_date='2020-07-10')])],ignore_index=True)
        with self.assertRaisesRegex(ValueError,'unknown/unsupported'): eligible_events(rows,catalog,events)
        catalog.loc[catalog.index[-1],'record_date'] = '2020-07-10'
        self.assertEqual(eligible_events(rows,catalog,events),[self.event])

    def test_missing_record_factor_proxy_blocks(self):
        catalog = pd.DataFrame([dict(symbol='sz000016',record_date=None,ex_date='2020-07-10')])
        with self.assertRaisesRegex(ValueError,'unknown/unsupported'): eligible_events(self.translated(),catalog,{})

    def test_exact_raw_bar_and_status_gate(self):
        for field in ['source_row_valid','is_suspended','is_st','missing','raw_open','raw_close','unknown_st']:
            bars = self.bars.copy()
            if field == 'missing': bars = bars.iloc[1:]
            elif field == 'unknown_st': bars['is_st'] = bars.is_st.astype(object);bars.loc[0,'is_st'] = pd.NA
            elif field in ['raw_open','raw_close']: bars.loc[0,field] = 0
            else: bars.loc[0,field] = field != 'source_row_valid'
            with self.subTest(field=field),self.assertRaises(ValueError): check_bars(self.translated(),bars,self.calendar)

    def test_independent_trace_matches_and_detects_cash_tamper(self):
        rows = self.translated()
        # Use consistent synthetic source receipt values in the arithmetic bridge.
        for row in rows:
            row.update(original_notional='1000',original_commission='5',original_transfer_fee='.02',original_stamp_tax='0')
        calendar = self.calendar[self.calendar <= self.event['pay_date']]
        case = dict(self.case,orders=rows,events=[self.event],sessions=[str(d.date()) for d in calendar],
                    slippage_bps=0,initial_cash_cny=200000)
        case.update(replay_event_orders(rows,{'sz000016':self.bars},calendar,[self.event],slippage_bps=0))
        result = independent_trace(case,self.bars.assign(date=self.bars.date.dt.strftime('%Y-%m-%d')).set_index('date'),case['sessions'])
        self.assertEqual(result['gross_cash_cny'],'10.00');self.assertEqual(result['tax_reserve_cny'],'2.00')
        changed = copy.deepcopy(case);changed['snapshots'][0]['cash'] = '0'
        with self.assertRaises(AssertionError): independent_trace(changed,self.bars.assign(date=self.bars.date.dt.strftime('%Y-%m-%d')).set_index('date'),case['sessions'])

    def test_same_day_exit_reentry_preserves_tax_age_and_order_sequence(self):
        rows = self.translated();extra = dict(self.b,batch_id=2,entry_date='2020-07-10',exit_date='2020-07-14')
        added = self.original.copy();added['batch_id'] = 2;added['source_order_row'] = [5,8]
        added['date'] = ['2020-07-10','2020-07-14'];added['requested_qty'] = added['filled_qty'] = 100
        rows = physical_orders([self.b,extra],pd.concat([self.original,added]))
        self.assertEqual([(o['date'],o['side']) for o in rows][1:3],[('2020-07-10','sell'),('2020-07-10','buy')])
        value = replay_event_orders(rows,{'sz000016':self.bars},self.calendar,[self.event],slippage_bps=0)
        same = next(s for s in value['snapshots'] if s['date'] == '2020-07-10')
        self.assertEqual(Decimal(same['locked_tax']),0)
        self.assertEqual(Decimal(value['final_snapshot']['locked_tax']),2)
        self.assertFalse(any(r['kind'] == 'daily_net_tax_position' and r['date'] == '2020-07-10' for r in value['receipts']))

    def test_failures_retained_without_resizing(self):
        result = run_case(self.case,[self.b],self.original,self.bars,self.calendar,self.catalog,
                          {('sz000016','2020-07-09'):self.event},{'capital_cny':10},0)
        self.assertEqual(result['status'],'REJECTED')
        self.assertEqual(result['orders'][0]['quantity'],100)
        self.assertIn('Insufficient',result['reason'])

    def test_continuous_tax_age_over_28_days_is_not_reset_by_reentry(self):
        calendar = pd.bdate_range('2020-07-07','2020-08-07')
        bars = pd.DataFrame(dict(date=calendar,raw_open=10.,raw_close=10.))
        rows = self.translated()
        rows += [dict(rows[0],date='2020-07-10'),dict(rows[1],date='2020-08-07')]
        with self.assertRaisesRegex(ValueError,'Tax disposal beyond'):
            replay_event_orders(rows,{'sz000016':bars},calendar,[self.event],slippage_bps=0)

    def test_future_factor_does_not_change_physical_cash(self):
        bars = self.bars.assign(adjust_factor=999)
        a = run_case(self.case,[self.b],self.original,bars,self.calendar,self.catalog,
                     {('sz000016','2020-07-09'):self.event},{'capital_cny':200000},0)
        b = run_case(self.case,[self.b],self.original,self.bars,self.calendar,self.catalog,
                     {('sz000016','2020-07-09'):self.event},{'capital_cny':200000},0)
        self.assertEqual(a['economic_pnl_cny'],b['economic_pnl_cny'])
        self.assertEqual([r['cash_delta'] for r in a['receipts'] if r['kind'] == 'cash_dividend'],['10.00'])


if __name__ == '__main__': unittest.main()
