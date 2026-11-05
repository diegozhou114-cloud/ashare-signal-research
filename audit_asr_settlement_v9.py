"""Independent frozen-selection, physical-share and cash/tax reconciliation."""
import json
from decimal import Decimal

import pandas as pd

from asr_reference_ingest import ROOT,dump,sha
from asr_settlement_v9 import V8,OUT,PUB
from asr_settlement_v7_scenarios import verified_inputs
from cash_settlement import money,number
from settlement_bridge_v9 import require_model_qualification


def run():
    summary=json.loads((PUB/'settlement_bridge.json').read_text())
    for name,digest in summary['source_sha256'].items():assert sha(ROOT/name)==digest,name
    for name,digest in summary['inputs_sha256'].items():assert sha(ROOT/name)==digest,name
    for name,digest in summary['output_sha256'].items():assert sha(ROOT/name)==digest,name
    primary={e['event_id']:e for e in verified_inputs()}
    fixtures=json.loads((OUT/'physical_exposure_fixtures.json').read_text())
    exposed=pd.read_csv(OUT/'holding_event_exposures.csv')
    unique=pd.read_csv(PUB/'event_priority.csv')
    assert len(unique)==len(exposed.drop_duplicates(['symbol','ex_date']))
    assert set(zip(unique.symbol,unique.ex_date))==set(zip(exposed.symbol,exposed.ex_date))
    expected=set();batches={};orders={}
    original=json.loads((ROOT/'reports_v3/asr_v8/source_complete_subset/summary.json').read_text())
    for account in original['runs']:
        key=account['id'];b=pd.read_csv(V8/(key+'__batches.csv'),parse_dates=['entry_date','exit_date'])
        batches[key]=b
        if account['slippage_bps']!=5:continue
        orders[key]=pd.read_csv(V8/(key+'__orders.csv'),parse_dates=['date'])
        for event in primary.values():
            r=pd.Timestamp(event['record_date'])
            selected=b[b.symbol.eq(event['symbol'])&b.entry_date.le(r)&(b.exit_date.isna()|b.exit_date.gt(r))]
            expected.update((key,event['event_id'],int(i)) for i in selected.batch_id)
    actual={(f['account'],f['event_id'],f['batch_id']) for f in fixtures}
    skipped={(f['account'],f['event_id'],f['batch_id']) for f in summary['skipped']}
    assert not actual.intersection(skipped) and actual|skipped==expected
    assert len(actual)==len(fixtures)
    comparisons=[];cash_error=Decimal('0')
    for f in fixtures:
        account=f['account'];event=primary[f['event_id']]
        batch=batches[account].set_index('batch_id').loc[f['batch_id']]
        buy=orders[account]
        buy=buy[buy.batch_id.eq(f['batch_id'])&buy.side.eq('buy')&buy.filled_qty.gt(0)]
        assert len(buy)==1 and buy.filled_qty.iloc[0]==f['quantity']
        q=f['quantity'];receipts=f['receipts'];snapshots=f['snapshots'];final=f['final_snapshot']
        cash=number(f['initial_cash_cny'])
        for snapshot in snapshots:
            day=snapshot['date']
            cash+=sum((number(r['cash_delta']) for r in receipts if r['date']==day),Decimal('0'))
            cash_error=max(cash_error,abs(cash-number(snapshot['cash'])))
            assert snapshot['physical_shares']==snapshot['tax_shares']
            nav=money(cash+number(snapshot['stock_value'])+number(snapshot['dividend_receivable'])-
                      number(snapshot['dividend_tax_reserve']))
            assert nav==number(snapshot['nav_cny'])
            assert number(snapshot['available_cash'])==max(Decimal('0'),cash-number(snapshot['dividend_tax_reserve']))
        assert not any(final['physical_shares'].values())
        gross=money(q*number(event['cash_per_share']))
        tax=money(gross*Decimal('.20'))
        assert number(final['locked_tax'])==tax
        payouts=[r for r in receipts if r['kind']=='cash_dividend']
        assert sum((number(r['cash_delta']) for r in payouts),Decimal('0'))==gross
        assert all(r['date']>=event['pay_date'] for r in payouts)
        assert not any(r['kind']=='tax_debit' for r in receipts)
        trades=[r for r in receipts if r['kind'] in ['buy','sell']]
        assert len(trades)==2 and [r['quantity'] for r in trades]==[q,q]
        assert trades[0]['date']==f['entry_date'] and trades[1]['date']==f['exit_date']
        economic=number(final['nav_cny'])-number(f['initial_cash_cny'])
        assert economic==number(f['economic_pnl_cny'])
        assert abs(float(batch.pnl)-f['synthetic_reference_pnl_cny'])<1e-6
        comparisons.append(dict(account=account,event_id=f['event_id'],symbol=f['symbol'],batch_id=f['batch_id'],
            quantity=q,entry_date=f['entry_date'],exit_date=f['exit_date'],gross_dividend_cny=str(gross),
            reserved_tax_cny=str(tax),physical_fixture_pnl_cny=str(economic),
            synthetic_reference_pnl_cny=f['synthetic_reference_pnl_cny'],
            difference_cny=float(economic)-f['synthetic_reference_pnl_cny'],
            positive_to_nonpositive=bool(f['synthetic_reference_pnl_cny']>0 and economic<=0),
            model_return_comparison_valid=False))
    assert cash_error==0
    try:require_model_qualification(summary['qualification'])
    except ValueError:pass
    else:raise AssertionError('Incomplete qualification accepted')
    table=pd.DataFrame(comparisons);table.to_csv(PUB/'physical_vs_synthetic_fixtures.csv',index=False)
    result=dict(status='PASS_PARTIAL_ACCOUNTING_AUDIT_NOT_MODEL_QUALIFICATION',fixtures=len(fixtures),
        frozen_primary_exposures=len(expected),skipped=len(skipped),
        max_cash_reconciliation_error_cny=str(cash_error),
        positive_to_nonpositive_fixed_exposures=int(table.positive_to_nonpositive.sum()),
        input_summary_sha256=sha(PUB/'settlement_bridge.json'),auditor_sha256=sha(ROOT/'audit_asr_settlement_v9.py'),
        comparison_sha256=sha(PUB/'physical_vs_synthetic_fixtures.csv'),
        checks=['every primary fixed exposure retained or explicitly skipped','actual frozen entry quantities',
            'physical shares never rebased','FIFO tax and physical quantity reconciliation',
            'cash receipts, dividend timing,20percent short-term reserve and NAV',
            'no fabricated broker debit','full model replay stays blocked'],
        qualified_win_rate=None,model_improvement_proven=False)
    dump(PUB/'settlement_audit.json',result);print(json.dumps(result,ensure_ascii=False));return result


if __name__=='__main__':run()
