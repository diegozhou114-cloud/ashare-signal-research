"""Independent CSV/Decimal arithmetic path; does not import the v36 executor."""
import ast
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal as D, ROUND_HALF_UP
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v36'
DATA = ROOT/'data_research/asr_v36'


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def saved(name):
    return json.loads((ROOT/name).read_text())


def cents(value):
    return D(str(value)).quantize(D('.01'), rounding=ROUND_HALF_UP)


def numeric(value):
    return D(str(value))


def independent_fee(date, side, gross):
    commission = max(D(5), cents(gross*D('.0003')))
    transfer = cents(gross*D('.00001' if date >= '2022-04-29' else '.00002'))
    stamp = cents(gross*D('.0005' if date >= '2023-08-28' else '.001')) if side == 'sell' else D(0)
    return commission+transfer+stamp


def verify():
    started = time.monotonic()
    summary = saved('reports_v3/asr_v36/summary.json')
    inputs = saved('reports_v3/asr_v35/input_readiness.json')
    assert summary['source_review_sha256'] == digest(PUB/'source_review.json')
    for name, expected in {**inputs['inputs_sha256'], **inputs['output_sha256'],
                           **summary['implementation_sha256'], **summary['output_sha256']}.items():
        assert digest(ROOT/name) == expected, name
    for name, commit in [('research/asr_v35_execution_registration.json', 'adc130e'),
                         ('research/asr_v35_input_extension.json', '9cb1ebc'),
                         ('research/asr_v35_publication_metadata.json', '0665f88'),
                         ('research/asr_v36_first_interruptions.json', '77ccbb5'),
                         ('research/asr_v36_pagination_amendment.json', '76b2f68'),
                         ('research/asr_v36_replay_plan.json', '913be46')]:
        assert (ROOT/name).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+name], cwd=ROOT)
    for name, expected in saved('research/asr_v36_first_interruptions.json')['input_sha256'].items():
        assert digest(ROOT/name) == expected
    for name, expected in saved('reports_v3/asr_v35/summary.json')['output_sha256'].items():
        assert digest(ROOT/name) == expected
    old = saved('data_research/asr_v35/old_output_hashes.json')
    for path, expected in old.items():
        assert digest(path) == expected, path
    weights = saved('reports_v3/asr_v8/summary.json')['model_folds']
    for weight in weights:
        assert digest(ROOT/weight['file']) == weight['sha256']
    assert digest(ROOT/'models_v3/bundle.joblib') == 'a4da94dfb2471fee6c15a5373a7dc9edac56a9d67b4482b0b2c1567d868a9d37'
    original = pd.read_csv(ROOT/'reports_v3/asr_v24/coverage.csv')
    retained = pd.read_csv(ROOT/'reports_v3/asr_v35/retained_associations.csv')
    pd.testing.assert_frame_equal(original, retained, check_exact=True)
    assert len(retained) == 2038
    assert len(retained[['symbol', 'ex_date']].drop_duplicates()) == 662
    before = pd.read_csv(ROOT/'reports_v3/asr_v35/event_readiness.csv')
    after = pd.read_csv(PUB/'event_readiness.csv')
    changed = after.record_date_primary_verified.eq(True)
    assert len(after) == len(before) == 30414 and changed.sum() == 3
    for col in before.columns:
        if col == 'record_date':
            pd.testing.assert_series_equal(before.loc[~changed, col], after.loc[~changed, col])
        else:
            pd.testing.assert_series_equal(before[col], after[col], check_exact=True)
    review = saved('reports_v3/asr_v36/source_review.json')
    docs = {d['announcement_id']: d for d in saved('reports_v3/asr_v36/documents.json')}
    refs = 0
    for e in review['events']:
        assert e['fields']['bonus_per_share']['value'] is None and not e['cash_adapter_ready']
        all_refs = [r for f in e['fields'].values() for r in f['evidence']]
        all_refs += e['tax_terms']['evidence']+e.get('allocation_evidence', [])
        for r in all_refs:
            assert digest(ROOT/r['source_file']) == r['source_sha256']
            text = docs[r['announcement_id']]['pages'][r['page']-1]['text']
            assert text[r['start']:r['end']] == r['quote']
            refs += 1
    from pypdf import PdfReader
    page_count = 0
    for d in docs.values():
        assert digest(ROOT/d['source_file']) == d['source_sha256']
        extracted = [p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]
        assert extracted == [p['text'] for p in d['pages']]
        page_count += len(extracted)
    assert page_count == 10
    for r in saved('reports_v3/asr_v36/visual_manifest.json'):
        assert digest(ROOT/r['file']) == r['sha256']
    # The transport's receipts must prove complete directories and fixed issuer
    # windows, not merely produce enough matching PDF titles.
    spec = saved('research/asr_v36_first_interruptions.json')
    for directory, event in zip(saved('reports_v3/asr_v36/directories.json'), spec['events']):
        assert directory['complete'] and directory['symbol'] == event['symbol']
        raw_rows = []
        total = directory['total_raw_rows']
        seen = set()
        for receipt in directory['receipts']:
            assert digest(ROOT/receipt['file']) == receipt['sha256']
            response = json.loads((ROOT/receipt['file']).read_text())
            assert response['totalAnnouncement'] == total
            rows = response.get('announcements') or []
            assert len(rows) == min(30, total-(receipt['page']-1)*30)
            ids = {str(r['announcementId']) for r in rows}
            assert ids-seen
            seen.update(ids); raw_rows.extend(rows)
        assert len(raw_rows) == total
        assert {str(r['announcementId']) for r in raw_rows} == {r['announcement_id'] for r in directory['announcements']}
        for r in directory['announcements']:
            assert r['raw']['secCode'] == event['symbol'][2:]
            assert event['query_start'] <= r['published_date'] <= event['query_end']
    benchmark = pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv')
    dates = benchmark.date[benchmark.date.between('2013-01-04', '2026-10-23')].tolist()
    assert len(dates) == 3350
    score = pd.read_parquet(ROOT/'data_research/asr_v35/scores.parquet')
    manifest = saved('data_research/asr_v8/manifest.json')
    source = {r['symbol']: r['bars'] for r in manifest['results'] if r['ok']}
    cache = {}

    def bars(symbol):
        if symbol not in cache:
            item = source[symbol]
            p = ROOT/'data_research/asr_v8'/item['file']
            assert digest(p) == item['sha256']
            cache[symbol] = pd.read_parquet(p).set_index('date')
        return cache[symbol]

    def raw_mark(symbol, date, side):
        b = bars(symbol)
        day = pd.Timestamp(date)
        before = b.loc[:day]
        assert len(before)
        r = before.iloc[-1]
        return numeric(r['raw_'+side] if before.index[-1] == day else r['raw_close'])

    accounts, total_days, total_fills, total_candidates = [], 0, 0, 0
    for result in summary['accounts']:
        name, strategy = result['account'], result['strategy']
        equity = pd.read_csv(DATA/f'{name}__equity.csv', dtype=str).fillna('')
        orders = pd.read_csv(DATA/f'{name}__orders.csv', dtype=str).fillna('')
        batches = pd.read_csv(DATA/f'{name}__batches.csv', dtype=str).fillna('')
        candidates = pd.read_csv(DATA/f'{name}__candidates.csv', dtype=str).fillna('')
        ledger = saved(f'data_research/asr_v36/{name}__ledger.json')
        assert equity.date.tolist() == dates
        assert not candidates.duplicated(['signal_date', 'symbol']).any()
        wanted = score[score.date.isin(pd.to_datetime(dates[::5])) & score[strategy].notna()]
        wanted = wanted.sort_values(['date', strategy, 'symbol'], ascending=[True, False, True]).groupby('date').head(20)
        actual = candidates.sort_values(['signal_date', 'rank'], key=lambda x: pd.to_numeric(x) if x.name == 'rank' else x)
        assert list(zip(actual.signal_date, actual.symbol)) == [(str(r.date.date()), r.symbol) for r in wanted.itertuples()]
        assert len(candidates) == result['candidate_rows'] == result['candidate_rows_preserved']
        interrupted = result['first_interruption']
        suffix = equity[equity.date.ge(interrupted['date'])]
        assert suffix.state.eq('UNRESOLVED').all()
        for column in ['cash', 'available_cash', 'nav_cny', 'stock_value', 'dividend_receivable',
                       'dividend_tax_reserve', 'physical_shares', 'tax_shares']:
            assert suffix[column].eq('').all(), (name, column)
        assert not orders.date.gt(interrupted['date']).any()
        if interrupted['clock'] == 'PRE_OPEN':
            assert not orders.date.eq(interrupted['date']).any()
        assert not ledger['claims'], 'This run has no primary-supported cash event before interruption; do not claim historical tax validation'
        # Cash-only journals in the observed prefixes: independently reconstruct
        # physical FIFO, fees and prices from orders, then compare every close.
        cash = D(200000)
        holdings = defaultdict(int)
        lots = defaultdict(list)
        receipts = ledger['journal']
        by_day = defaultdict(list)
        for r in orders.to_dict('records'):
            by_day[r['date']].append(r)
        journal_by_day = defaultdict(list)
        for r in receipts:
            journal_by_day[r['date']].append(r)
            assert 'receipt_id' not in r
        batch_cost, batch_proceeds = defaultdict(lambda: D(0)), defaultdict(lambda: D(0))
        fill_count = 0
        for row in equity.to_dict('records'):
            known_close = row['state'] == 'KNOWN_DIAGNOSTIC'
            if not known_close and not (row['date'] == interrupted['date'] and interrupted['clock'] == 'RECORD_CLOSE'):
                continue
            date = row['date']
            start_cash = cash
            used = defaultdict(lambda: D(0))
            target = None
            for r in by_day[date]:
                qty = int(r['filled_qty'])
                if not qty:
                    continue
                symbol, side = r['symbol'], r['side']
                price, fee = numeric(r['price']), numeric(r['fees'])
                raw = raw_mark(symbol, date, 'open')
                expected_price = raw*(1+(1 if side == 'buy' else -1)*D(result['slippage_bps'])/10000)
                assert price == expected_price
                gross = price*qty
                assert numeric(r['notional']) == cents(gross)
                assert fee == independent_fee(date, side, gross)
                previous = dates[dates.index(date)-1]
                frame = bars(symbol)
                assert pd.Timestamp(date) in frame.index and pd.Timestamp(previous) in frame.index
                capacity = numeric(frame.at[pd.Timestamp(previous), 'amount'])*D('.01')
                used[symbol] += raw*qty
                assert used[symbol] <= capacity
                assert not bool(frame.at[pd.Timestamp(date), 'is_suspended'])
                if side == 'buy':
                    if target is None:
                        opening_stock = sum((raw_mark(s, date, 'open')*q for s, q in holdings.items() if q), D(0))
                        target = cents((cash+opening_stock)*D('.05'))
                    assert qty % 100 == 0 and cents(gross+fee) <= target
                    assert len([q for q in holdings.values() if q]) < 20
                    assert holdings[symbol] == 0
                    cash -= cents(gross+fee)
                    batch_cost[r['batch_id']] += cents(gross+fee)
                    lots[symbol].append([date, qty])
                    holdings[symbol] += qty
                else:
                    assert qty <= holdings[symbol]
                    assert qty % 100 == 0 or qty == holdings[symbol]
                    left = qty
                    for lot in lots[symbol]:
                        if lot[0] >= date:
                            continue
                        n = min(left, lot[1]); lot[1] -= n; left -= n
                    assert left == 0, 'T+1/FIFO'
                    cash += cents(gross-fee)
                    batch_proceeds[r['batch_id']] += cents(gross-fee)
                    holdings[symbol] -= qty
                assert cash >= 0 and cash == numeric(r['cash_after'])
                fill_count += 1
            assert cash == start_cash+sum((numeric(r['cash_delta']) for r in journal_by_day[date]), D(0))
            if not known_close:
                # Record-close interruption retains actual opening instructions,
                # but publishes no invented day-end account or tax state.
                continue
            physical = {s:q for s, q in ast.literal_eval(row['physical_shares']).items() if q}
            tax = {s:q for s, q in ast.literal_eval(row['tax_shares']).items() if q}
            assert physical == tax == {s:q for s, q in holdings.items() if q}
            stock = cents(sum((raw_mark(s, date, 'close')*q for s, q in holdings.items() if q), D(0)))
            assert numeric(row['cash']) == cash
            assert numeric(row['available_cash']) == cash
            assert numeric(row['stock_value']) == stock
            assert numeric(row['dividend_receivable']) == numeric(row['dividend_tax_reserve']) == 0
            assert numeric(row['nav_cny']) == cash+stock
            assert numeric(row['zero_stock_recovery_stress_cny']) == cash
            total_days += 1
        resolved = []
        for b in batches.to_dict('records'):
            assert batch_cost[b['batch_id']] == numeric(b['entry_cost'])
            assert batch_proceeds[b['batch_id']] == numeric(b['sale_proceeds'])
            if b['state'] == 'RESOLVED_CLOSED_PREFIX':
                pnl = batch_proceeds[b['batch_id']]-batch_cost[b['batch_id']]
                assert numeric(b['net_pnl_cny']) == pnl and b['net_win'] == str(pnl > 0)
                resolved.append(pnl)
            else:
                assert b['net_pnl_cny'] == '' and b['net_win'] == ''
        assert len(resolved) == result['financially_resolved_closed_prefix_batches']
        assert sum(p > 0 for p in resolved) == result['prefix_net_wins']
        assert cash == numeric(ledger['last_cash'])
        assert result['whole_history_win_rate'] is None and result['qualified_win_rate'] is None
        assert fill_count == result['actual_fills']
        total_fills += fill_count; total_candidates += len(candidates)
        accounts.append(dict(account=name, status='PASS', fills=fill_count, known_days=result['known_calendar_rows'],
                             full_calendar_rows=len(equity), candidates=len(candidates)))
    result = dict(status='PASS', generated_at=datetime.now(timezone.utc).isoformat(),
        auditor='Same agent, separate CSV/Decimal path; not external review',
        checks='Input hashes, all original outputs and weights, all candidate ordering, physical FIFO/T+1, dated fees, capacity, every known cash/NAV row, unresolved suffix and batch arithmetic',
        accounts=accounts, known_daily_cash_and_nav_rows=total_days, order_fills=total_fills,
        full_calendar_rows=12*3350, full_candidate_rows=total_candidates,
        primary_pdf_pages_reextracted=page_count, exact_quote_references_verified=refs,
        source_review_scope='Same-agent independent extraction; rendered file hashes checked, not a second visual review',
        primary_record_dates_added=3, unsupported_magnitude_fields_preserved=True,
        historical_dividend_claims_before_interruptions=0,
        tax_ledger_validation_scope='Synthetic cases only; no actual historical dividend settled in these known prefixes',
        old_outputs_unchanged=len(old), historical_weights_unchanged=len(weights),
        bundle_unchanged=True, source_only_no_broker_certification=True,
        qualified_win_rate=None, elapsed_seconds=time.monotonic()-started)
    with (PUB/'verification.json').open('x') as f:
        json.dump(result, f, ensure_ascii=False, indent=2); f.write('\n')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    try:
        verify()
    except Exception as exc:
        with (PUB/f'audit_failure_{time.time_ns()}.json').open('x') as f:
            json.dump(dict(error=repr(exc)), f)
        raise
