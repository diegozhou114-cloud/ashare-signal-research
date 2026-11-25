"""Complete the H3 paper ledger with the issuer's verified cash distribution."""
from collections import Counter
from decimal import Decimal
import sys
from urllib.parse import urlparse

import pandas as pd
from pypdf import PdfReader

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed, path, read, sha
from cash_settlement import ZERO, money, number
from physical_replay_v139 import opening_guard, order_fees
from research.paper_replay_live_opening import CAPITAL
from research.paper_replay_verified_h3 import public_tables
from run_cash_conservation_v139 import write
from verify_modern_cash_batch_v270 import quote


def cash_terms(spec, sessions):
    document = spec['issuer_notice']
    public_set = read(spec['public_notices'])
    assert len(public_set['records']) == len(public_set['matched_main_board_codes'])
    assert document in public_set['records']
    indexed = read(spec['public_ex_index'])
    issuer, = [row for row in indexed['result']['data'] if row['SECURITY_CODE'] == '002827']
    assert issuer['ASSIGN_PROGRESS'] == '实施分配'
    assert {issuer[k][:10] for k in ('EQUITY_RECORD_DATE', 'EX_DIVIDEND_DATE')} == set(sessions[-2:])
    assert issuer['EQUITY_RECORD_DATE'][:10] == sessions[-2]
    assert issuer['EX_DIVIDEND_DATE'][:10] == sessions[-1]
    assert sha(document['file']) == document['sha256']
    url = urlparse(document['url'])
    assert url.hostname == 'static.cninfo.com.cn' and url.path.split('/')[-2] < sessions[0]
    file = document['file']
    pages = PdfReader(path(file)).pages[:3]
    requirements = {
        'identity': r'证券代码:002827',
        'cash_only': r'每10股派发现金红利2[.]5元\(含税\),不送红股,不以公积金转增股本',
        'no_upfront_personal_withholding': r'无限售流通股的个人股息红利税实行差别化税率征收,本公司暂不扣缴个人所得税',
        'short_holding_tax': r'每10股补缴税款0[.]5元',
        'record_and_ex': r'A股股权登记日为:2026年11月23日,除权日\(除息日\)为:2026年11月24日',
        'payment': r'A股股东现金红利将于2026年11月24日',
    }
    evidence = {key: quote(file, pages, pattern)[1] for key, pattern in requirements.items()}
    assert Decimal(str(issuer['PRETAX_BONUS_RMB'])) == Decimal('2.5') and issuer['BONUS_IT_RATIO'] is None
    return dict(symbol='sz002827', record_date=sessions[-2], pay_date=sessions[-1],
                cash_per_share=Decimal('.25'), short_tax_per_share=Decimal('.05'),
                source=document['url'], evidence=evidence)


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    base = read(spec['base_replay'])
    assert base['status'] == 'FROZEN_SIGNAL_H3_OPENING_PAPER_SCENARIOS'
    assert base['factor_status'] == {'UNCHANGED': 61, 'CHANGED': 1}
    paper = read(spec['paper_protocol'])
    assert base['protocol_sha256'] == sha(spec['paper_protocol'])
    terms = cash_terms(spec, base['sessions'])
    symbol, prior_day, due_day = terms['symbol'], *base['sessions'][-2:]
    capture = public_tables(paper['exit_session_manifest'], paper['exit_session_audit'])
    previous = public_tables(paper['prior_session_manifest'], paper['prior_session_audit'])
    bars = capture(symbol)
    prior = previous(symbol).loc[prior_day]
    assert (bars.loc[prior_day, ['open', 'close', 'raw_close', 'adjust_factor']] ==
            prior[['open', 'close', 'raw_close', 'adjust_factor']]).all()
    today = bars.loc[due_day]
    assert today.adjust_factor != prior.adjust_factor
    frame = pd.DataFrame([prior, today], index=pd.DatetimeIndex([prior_day, due_day]))
    frame['is_suspended'] = False
    frame['is_st'] = False
    assert opening_guard(frame, pd.Timestamp(due_day), pd.Timestamp(prior_day), 'sell') == ''
    raw = number(today.raw_open)
    capacity = int(number(prior.amount) * Decimal('.01') / raw)
    assert pd.Timestamp(due_day) < pd.Timestamp(base['sessions'][1]) + pd.DateOffset(months=1)
    results, closed = {}, []
    for model, scenarios in base['scenario_results'].items():
        results[model] = []
        for scenario in scenarios:
            if not scenario['unresolved']:
                assert scenario['net_pnl_cny'] is not None
                results[model].append(scenario)
                continue
            pending, = scenario['unresolved']
            assert pending['symbol'] == symbol and pending['reason'] == 'POTENTIAL_ENTITLEMENT_NEEDS_PRIMARY_TERMS'
            assert scenario['net_pnl_cny'] is None
            orders = list(scenario['orders'])
            purchase, = [r for r in orders if r['symbol'] == symbol]
            qty = pending['shares']
            assert purchase['side'] == 'buy' and purchase['shares'] == qty and 0 < qty <= capacity
            sale_price = raw * (1 - Decimal(scenario['slippage_bps']) / 10000)
            costs = order_fees(due_day, 'sell', sale_price * qty)
            proceeds = money(sale_price * qty - costs['total'])
            credit = money(terms['cash_per_share'] * qty)
            withholding = money(terms['short_tax_per_share'] * qty)
            opening_cash = Decimal(scenario['cash_at_scheduled_exit_cny'])
            assert opening_cash == CAPITAL + sum((Decimal(r.get('cash_delta', '0')) for r in orders), ZERO)
            orders.extend((
                dict(symbol=symbol, side='sell', shares=qty, fee=str(costs['total']), cash_delta=str(proceeds)),
                dict(symbol=symbol, side='cash_dividend', shares=qty, cash_delta=str(credit)),
                dict(symbol=symbol, side='dividend_tax', shares=qty, cash_delta=str(-withholding)),
            ))
            cash = opening_cash + proceeds + credit - withholding
            assert cash == CAPITAL + sum((Decimal(r.get('cash_delta', '0')) for r in orders), ZERO)
            result = dict(scenario, net_pnl_cny=str(cash - CAPITAL), unresolved=[], orders=orders,
                          cash_at_scheduled_exit_cny=str(cash))
            results[model].append(result)
            closed.append(dict(model=model, slippage_bps=scenario['slippage_bps'], registered_shares=qty,
                               dividend_cny=str(credit), dividend_tax_cny=str(withholding)))
    assert len(closed) == 6 and Counter(r['slippage_bps'] for r in closed) == {5:2, 10:2, 20:2}
    report = dict(base, status='FROZEN_SIGNAL_H3_PAPER_SCENARIOS_WITH_VERIFIED_CASH',
                  checked_at=utcnow(), protocol_sha256=sha(protocol), scenario_results=results,
                  issuer_cash_source=terms['source'], issuer_cash_evidence=terms['evidence'],
                  completed_cash_cases=closed)
    write(path(spec['report']), report)
    print({model: [r['net_pnl_cny'] for r in scenarios] for model, scenarios in results.items()})


if __name__ == '__main__':
    run(sys.argv[1])
