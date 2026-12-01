"""Replay frozen main-board rankings through one physical share and cash ledger per scenario."""
import argparse
from collections import Counter
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from fcntl import LOCK_EX, LOCK_NB, flock
from itertools import product
from pathlib import Path
import re
import socket
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd
from pypdf import PdfReader

import physical_replay_v139 as physical
import physical_replay_v45 as continuous
from asr_four_model_forward_v86 import MODELS
from asr_inherited_pauses_v96 import pause_on
from asr_net_cohorts_v94 import BoundedFrames, COSTS, cash_event
from asr_signal_audit_v87 import committed
from cash_settlement import ZERO, money, number
from fractional_settlement_v48 import ASSUMPTION, TARGET, FractionalScenarioLedger
from holding_tax_v20 import validate_event as validate_holding_cash
from legacy_cash_v15 import validate_legacy_event
from research.classify_exchange_full_day_pauses import verify_source as verify_exchange_halts
import research.replay_china_medicine_bonus_v246 as stock
from research.replay_verified_modern_cash import offline, verified_events
from run_cash_conservation_v139 import ROOT, read, sha, write
from run_huatai_transfer_v186 import verified_event
from run_shanghai_cash_batch_v183 import audited_events

CAPITAL = Decimal(200000)
HORIZONS = (1, 3, 5)
ACCOUNT_FILES = ('equity.parquet', 'orders.parquet', 'batches.parquet', 'candidates.parquet', 'journal.json')


class ContinuousReplay(physical.PhysicalReplay):
    def __init__(self, *args, horizon, ledger_type, **kwargs):
        self.horizon = horizon
        with patch.object(physical, 'SimulationLedger', ledger_type):
            super().__init__(*args, **kwargs)
        self.ledger.active_batch_id = lambda symbol: self.active[symbol]['batch_id']

    def instruction(self, day, symbol, side, quantity, reason='', **extra):
        if side == 'buy' and quantity:
            batch = self.active[symbol]
            assert batch['batch_id'] == extra['batch_id']
            batch['due_index'] = self.sessions.get_loc(day) + self.horizon
        super().instruction(day, symbol, side, quantity, reason, **extra)

    def run(self):
        guard = continuous.opening_guard

        def check(frame, day, previous, side):
            reason = guard(frame, day, previous, side)
            if reason or side != 'sell':
                return reason
            # Credit can be valued on ex-date while it is still unavailable for sale.
            unsettled_symbols = {
                lot['symbol'] for lot in self.ledger.physical_lots
                if lot['quantity'] and not self.ledger.sellable(lot, day)
            }
            for symbol in unsettled_symbols:
                if symbol in self.active and self.ledger.mixed_position(symbol) and frame is self.frames[symbol]:
                    return 'WHOLE_POSITION_AWAITS_SHARE_AVAILABILITY'
            return reason

        with patch.object(continuous, 'opening_guard', check):
            return continuous.PhysicalReplay.run(self)


def reconcile_cash(replay, equity, orders, batches):
    """Independently check the cash journal, trade order and close balances."""
    cash, closed_cash = CAPITAL, {}
    receipts = []
    for row in replay.ledger.receipts:
        cash += number(row['cash_delta'])
        if cash < ZERO:
            raise ValueError('Negative intraday cash')
        closed_cash[row['date']] = cash
        if row['kind'] in ('buy', 'sell'):
            receipts.append((row['date'], row['symbol'], row['kind'], row['quantity'], cash))
    if cash != replay.ledger.cash:
        raise ValueError('Terminal journal cash mismatch')
    filled = orders.loc[orders.filled_qty.gt(0)] if not orders.empty else orders
    trades = [(r.date, r.symbol, r.side, r.filled_qty, number(r.cash_after))
              for r in filled.itertuples()]
    if trades != receipts or any(r.filled_qty % 100 for r in filled.itertuples() if r.side == 'buy'):
        raise ValueError('Trade receipts or buy lots mismatch')
    prior = CAPITAL
    known = equity[equity.state.eq('KNOWN_DIAGNOSTIC')]
    for row in known.itertuples():
        prior = closed_cash.get(row.date, prior)
        if number(row.cash) != prior or not ZERO <= number(row.available_cash) <= prior:
            raise ValueError('End-of-day cash mismatch')
    indices = {day.date().isoformat(): i for i, day in enumerate(replay.sessions)}
    for row in batches.itertuples():
        if row.due_index != indices[row.entry_date] + replay.horizon:
            raise ValueError('Wrong due session')
        if row.exit_date is not None and indices[row.exit_date] < row.due_index:
            raise ValueError('Exit before scheduled horizon')
    return dict(journal_rows=len(replay.ledger.receipts), verified_fills=len(trades),
                verified_closes=len(known), min_cash_cny=str(min(map(number, known.cash), default=CAPITAL)))


def opening_gaps(replay, orders, facts):
    gaps = []
    for row in orders.itertuples():
        day = pd.Timestamp(row.date)
        if row.reason == 'MISSING_PREVIOUS_SESSION':
            check_day = replay.sessions[replay.sessions.get_loc(day) - 1].date().isoformat()
        elif row.reason in ('MISSING_CURRENT_BAR', 'MISSING_RAW_OPEN', 'MISSING_ADJUSTED_GAP'):
            check_day = row.date
        elif row.reason in ('SUSPENDED_OR_UNKNOWN', 'ENTRY_INELIGIBLE'):
            frame = replay.frames[row.symbol]
            field = 'is_suspended' if row.reason == 'SUSPENDED_OR_UNKNOWN' else 'is_st'
            if not pd.isna(frame.loc[day].get(field)):
                continue
            check_day = row.date
        else:
            continue
        if row.reason != 'MISSING_ADJUSTED_GAP' and pause_on(facts, row.symbol, check_day):
            continue
        gaps.append(dict(date=row.date, check_date=check_day, symbol=row.symbol, side=row.side, reason=row.reason))
    return gaps


def metrics(equity, end):
    nav = equity.loc[equity.date.le(end), 'nav_cny'].astype(float).tolist()
    if not nav:
        return None
    nav = pd.Series([float(CAPITAL), *nav])
    return dict(last_nav_cny=float(nav.iloc[-1]), marked_return=float(nav.iloc[-1] / float(CAPITAL) - 1),
                max_drawdown=float((nav / nav.cummax() - 1).min()))


def save_account(folder, protocol_digest, summary, tables, journal):
    with TemporaryDirectory(dir=folder.parent, prefix='.account-') as staging:
        staged = Path(staging) / folder.name
        staged.mkdir()
        for name, table in tables.items():
            table.to_parquet(staged / (name + '.parquet'), index=False)
        write(staged / 'journal.json', journal)
        summary['output_sha256'] = {str((folder / name).relative_to(ROOT)): sha(staged / name)
                                    for name in ACCOUNT_FILES}
        write(staged / 'checkpoint.json', dict(protocol_sha256=protocol_digest, summary=summary))
        staged.rename(folder)


def load_account(folder, protocol_digest, dates, model, horizon, bps):
    checkpoint = folder / 'checkpoint.json'
    if not checkpoint.is_file():
        raise ValueError(f'Account has no completed checkpoint: {folder}')
    receipt = read(checkpoint)
    summary = receipt['summary']
    identity = summary['model'], summary['horizon'], summary['slippage_bps']
    expected = {str((folder / name).relative_to(ROOT)) for name in ACCOUNT_FILES}
    digests = summary['output_sha256']
    if (receipt['protocol_sha256'] != protocol_digest or identity != (model, horizon, bps)
            or set(digests) != expected):
        raise ValueError(f'Checkpoint does not match this replay: {folder}')
    for path, digest in digests.items():
        if sha(ROOT / path) != digest:
            raise ValueError(f'Changed account artifact: {path}')
    equity = pd.read_parquet(folder / 'equity.parquet', columns=['date', 'nav_cny'])
    if equity.date.tolist() != dates:
        raise ValueError(f'Account checkpoint lost calendar sessions: {folder}')
    last = summary['last_complete_session']
    known = equity[equity.date.le(last)] if last else equity.iloc[:0]
    if (len(known) != summary['complete_sessions'] or
            (len(known) and known.date.iloc[-1] != last)):
        raise ValueError(f'Checkpoint has an invalid verified prefix: {folder}')
    return summary, known


def load_actions(spec, source, sessions, additional_cash=(), additional_shares=(),
                 legacy_whole_transfers=()):
    verified = spec['frozen_sha256']
    extras, legacy = spec['inherited_transfer_proof'], spec['preserved_legacy_cash_proof']
    inputs = [
        *read(source['added_events']), *audited_events(), verified_event(),
        *stock.prior.proof_events(spec['inherited_mixed_source']), *stock.events(spec['source_terms']),
    ]
    for path in dict.fromkeys([*spec['inherited_cash_sources'], spec['new_cash_proof'], legacy]):
        if sha(path) != verified[path]:
            raise ValueError('Changed settlement input: ' + path)
        if path in (extras, spec['legacy_transfer_source'], legacy, spec['legacy_cash_source']):
            events = read(path)['accepted_events']
            for event in events:
                if sha(event['source_file']) != event['primary_sha256']:
                    raise ValueError('Changed original settlement announcement')
                if path == legacy:
                    validate_legacy_event(event)
            inputs.extend(events)
        else:
            inputs.extend(verified_events(path))
    cash = [*read(source['cash_events']), cash_event(read(source['new_cash_review']))]
    events = {}
    for event in [*cash, *inputs, *additional_cash, *additional_shares]:
        key = event['symbol'], event['ex_date']
        if key in events and events[key] != event:
            raise ValueError('Competing terms for ' + str(key))
        events[key] = event
    records = [e for e in events.values() if sessions[0] <= pd.Timestamp(e['record_date']) <= sessions[-1]]
    verified_transfer_ids = set()
    for event in legacy_whole_transfers:
        if event not in records:
            raise ValueError('Premium transfer proof does not match the existing ledger event')
        verified_transfer_ids.add(event['event_id'])
    approved = [e for e in records if e['event_id'].startswith(('v245_', 'v246_'))]
    added_shares = [e for e in read(extras)['accepted_events'] if e.get('literal_mixed_coefficients')]
    added_shares.extend(read(spec['legacy_transfer_source'])['accepted_events'])
    added_shares.extend(additional_shares)

    class Ledger(stock.StockDividendLedger):
        inherited_stock_events = tuple(e for e in approved if e['event_id'].startswith('v245_'))

        def __init__(self, capital, sessions, cash_events, mixed_events=()):
            added = [e for e in mixed_events if e in added_shares]
            old = [e for e in mixed_events if e not in added]
            with patch.object(self, 'approved', tuple(approved)):
                super().__init__(capital, sessions, cash_events, old)
            for event in added:
                days = [pd.Timestamp(event[k]) for k in ('record_date', 'ex_date', 'first_trading_date')]
                if any(d not in self.calendar for d in days) or self.calendar.get_loc(days[0]) + 1 != self.calendar.get_loc(days[1]) or days[2] < days[1]:
                    raise ValueError('Changed share availability dates')
                if any((e['symbol'], e['ex_date']) == (event['symbol'], event['ex_date']) for e in self.events):
                    raise ValueError('Share event collides with an existing event')
                self.events.append(event)
            self.events = [
                dict(event, verified_legacy_whole_transfer=True)
                if event['event_id'] in verified_transfer_ids else event
                for event in self.events
            ]

    return (Ledger, [e for e in records if not e.get('literal_mixed_coefficients')],
            [e for e in records if e.get('literal_mixed_coefficients')])




def verified_legacy_cash(path):
    report = read(path)
    if report['status'] != 'PASS_ADOPTED_LEGACY_CASH_TERMS':
        raise ValueError('Unverified legacy cash source')
    accepted = []
    for event in report['accepted_events']:
        if sha(event['source_file']) != event['primary_sha256']:
            raise ValueError('Changed legacy cash original')
        for ref in event['field_evidence'].values():
            if sha(ref['source_file']) != ref['source_sha256']:
                raise ValueError('Changed legacy cash evidence')
            text = PdfReader(ROOT / ref['source_file']).pages[ref['page'] - 1].extract_text()
            if text[ref['start']:ref['end']] != ref['quote']:
                raise ValueError('Changed legacy cash quote')
        if event.get('literal_cash_coefficients'):
            fields = {'cash', 'net', 'short_tax', 'medium_tax'}
            if event.get('tax_regime') != 'legacy' or not fields.issubset(event['field_evidence']):
                raise ValueError('Published legacy cash coefficients lack evidence')
            accepted.append(validate_holding_cash(event))
        else:
            accepted.append(validate_legacy_event(event))
    return accepted


def verified_legacy_bonus(path):
    report = read(path)
    with_transfer = report['status'] == 'PASS_LEGACY_A_SHARE_BONUS_CASH_AND_PREMIUM_TRANSFER'
    if not with_transfer and report['status'] != 'PASS_LEGACY_A_SHARE_BONUS_AND_CASH':
        raise ValueError('Unverified legacy bonus archive')
    for event in report['accepted_events']:
        transfer = number(event['transfer_per_share'])
        if (event['tax_regime'] != 'legacy' or not event['primary_verified'] or
                (not with_transfer and transfer != 0) or
                (with_transfer and (transfer <= 0 or not event.get('literal_mixed_coefficients') or
                 'premium_origin' not in event['field_evidence']))):
            raise ValueError('Unexpected legacy bonus type')
        if sha(event['source_file']) != event['primary_sha256']:
            raise ValueError('Changed legacy bonus original')
        readers = {event['source_file']: PdfReader(ROOT / event['source_file'])}
        for ref in event['field_evidence'].values():
            source = ref.get('source_file', event['source_file'])
            if source != event['source_file'] and sha(source) != ref['source_sha256']:
                raise ValueError('Changed legacy bonus evidence')
            if source not in readers:
                readers[source] = PdfReader(ROOT / source)
            page = readers[source].pages[ref['page'] - 1].extract_text()
            if page[ref['start']:ref['end']] != ref['quote']:
                raise ValueError('Changed legacy bonus quote')
        base = ((number(event['cash_per_share']) - number(event['announced_net_cash_per_share']))
                / Decimal('.05'))
        expected = number(event['cash_per_share']) + number(event['bonus_per_share']) * number(event['stock_dividend_face_cny'])
        if (base != expected or base * Decimal('.15') != number(event['announced_short_supplement_per_old_share'])
                or base * Decimal('.05') != number(event['announced_medium_supplement_per_old_share'])):
            raise ValueError('Legacy withholding coefficients do not reconcile')
    return report['accepted_events']


def verified_premium_transfer(path):
    report = read(path)
    if report['status'] != 'PASS_ISSUER_CASH_AND_PREMIUM_SHARE_TRANSFER':
        raise ValueError('Unverified premium-transfer archive')
    for event in report['accepted_events']:
        if (event['bonus_per_share'] != '0' or not event['primary_verified']
                or sha(event['source_file']) != event['primary_sha256']):
            raise ValueError('Unexpected premium-transfer terms or source')
        pages = [page.extract_text() for page in PdfReader(ROOT / event['source_file']).pages]
        for ref in event['field_evidence'].values():
            if pages[ref['page'] - 1][ref['start']:ref['end']] != ref['quote']:
                raise ValueError('Changed issuer transfer quote')
        cash = number(event['cash_per_share'])
        upfront = Decimal('.05') if event['tax_regime'] == 'legacy' else ZERO
        values = [number(event[name]) for name in ('announced_net_cash_per_share',
                  'announced_short_supplement_per_old_share', 'announced_medium_supplement_per_old_share')]
        if values != [cash * (1 - upfront), cash * (Decimal('.20') - upfront), cash * (Decimal('.10') - upfront)]:
            raise ValueError('Premium-transfer withholding does not reconcile')
    return report['accepted_events']


def verified_whole_legacy_transfer(path):
    report = read(path)
    if report['status'] != 'PASS_ADOPTED_LEGACY_CASH_AND_PREMIUM_TRANSFER':
        raise ValueError('Unverified legacy whole-share transfer proof')
    for event in report['accepted_events']:
        transfer = number(event['transfer_per_share'])
        pure = event.get('pure_premium_transfer') is True
        if (event['tax_regime'] != 'legacy' or not event['literal_mixed_coefficients']
                or number(event['bonus_per_share']) != ZERO
                or transfer <= ZERO):
            raise ValueError('Only verified legacy premium transfers are supported')
        if pure:
            if (event.get('primary_verified') is not True or event.get('tax_conflict') is not False
                    or any(number(event[k]) != ZERO for k in ('cash_per_share', 'announced_net_cash_per_share',
                        'announced_short_supplement_per_old_share', 'announced_medium_supplement_per_old_share'))):
                raise ValueError('Unverified or nonzero cash on a pure premium transfer')
            a, r, x, p, c, t = pd.to_datetime([event[k] for k in ('announcement_date', 'record_date',
                'ex_date', 'pay_date', 'credit_date', 'first_trading_date')])
            if not (a <= r < x == p == c <= t and pd.Timestamp('2013-01-01') <= x < pd.Timestamp('2015-09-08')):
                raise ValueError('Invalid pure premium transfer clocks')
        else:
            validate_legacy_event(dict(event, transfer_per_share='0'))
            if number(event['announced_medium_supplement_per_old_share']) != number(event['cash_per_share']) * Decimal('.05'):
                raise ValueError('Legacy medium withholding does not reconcile')
        if sha(event['source_file']) != event['primary_sha256']:
            raise ValueError('Changed legacy transfer original')
        refs = list(event['field_evidence'].values())
        if pure or transfer != 1:
            refs.append(report['capital_origin'][event['symbol']])
        for ref in refs:
            if sha(ref['source_file']) != ref['source_sha256']:
                raise ValueError('Changed legacy transfer original')
            page = PdfReader(ROOT / ref['source_file']).pages[ref['page'] - 1].extract_text()
            if page[ref['start']:ref['end']] != ref['quote']:
                raise ValueError('Changed legacy transfer quote')
        rule = event['transfer_premium_tax_rule']
        if sha(rule['source_file']) != rule['source_sha256']:
            raise ValueError('Changed premium transfer tax rule')
    return report['accepted_events']


def align_factor_date(item, sessions, frame):
    """Bind a first post-halt factor jump to the issuer's ex-date inside the halt."""
    halt = item['alignment_halt']
    resume, start, record, ex = map(pd.Timestamp, (item['factor_observed_date'], halt['start_date'],
                                                  item['record_date'], item['ex_date']))
    for source in [halt, *halt.get('additional_sources', [])]:
        text = ''.join((PdfReader(ROOT / source['file']).pages[0].extract_text() or '').split())
        if item['symbol'][2:] not in text[:80] or any(quote not in text for quote in source['quotes']):
            raise ValueError('Missing issuer suspension and resumption evidence')
    if not (record < ex and start <= ex < resume) or sessions[sessions.get_loc(record) + 1] != ex:
        raise ValueError('Ex-date must be a halted session immediately after the record date')
    halted = sessions[(sessions >= start) & (sessions < resume)]
    before_day = sessions[sessions.get_loc(start) - 1]
    if not frame.index.intersection(halted).empty or before_day not in frame.index or resume not in frame.index:
        raise ValueError('Frozen price dates conflict with the issuer pause')
    before, after = frame.loc[before_day], frame.loc[resume]
    factor_jump = (number(after.close) / number(after.raw_close)) / (number(before.close) / number(before.raw_close))
    transfer_per_share = number(item.get('transfer_per_share', '0'))
    bonus_per_share = number(item.get('bonus_per_share', '0'))
    if transfer_per_share < ZERO or bonus_per_share < ZERO:
        raise ValueError('Negative share-distribution ratio')
    previous_close = number(before.raw_close)
    observed_reference = previous_close / factor_jump
    issuer_reference = (previous_close - number(item['cash_per_share'])) / (1 + transfer_per_share + bonus_per_share)
    # Compare the ex-rights reference prices at the quote tick. The issuer's
    # cash amount can have greater precision than the quoted reference price.
    if money(observed_reference) != money(issuer_reference):
        raise ValueError('Frozen factor jump does not match the announced dividend at the quote tick')


def apply_source_evidence(catalog, overlay, sessions, frames):
    catalog = catalog.copy()
    facts = []
    for item in overlay['announcements']:
        path = ROOT / item['file']
        pages = [''.join((page.extract_text() or '').split()) for page in PdfReader(path).pages]
        heading = pages[0][:250].replace('：', ':')
        code = re.escape(item['symbol'][2:])
        if not re.search(rf'(?:证券代码|股票代码):?{code}(?![0-9])', heading):
            raise ValueError('Unexpected issuer in ' + str(path))
        for quote in item['quotes']:
            if not any(quote in page for page in pages):
                raise ValueError('Missing literal evidence in ' + str(path))
        if 'record_date' in item:
            if 'vendor_date_table' in item:
                table = pd.read_html(ROOT / item['vendor_date_table'], encoding='gb18030')[12].astype(str)
                # Verify the publication, announced implementation and both dates on the same record.
                columns = ['announced', 'bonus', 'transfer', 'cash', 'status', 'ex', 'record', 'listing', 'detail']
                table.columns = columns
                known = table.loc[table['ex'].eq(item['ex_date']) & table['record'].eq(item['record_date'])
                                  & table.status.eq('实施') & table.announced.eq(item['published'])]
                if len(known) != 1:
                    raise ValueError('Vendor archive did not corroborate the literal record-date announcement')
            observed = item.get('factor_observed_date', item['ex_date'])
            mask = catalog.symbol.eq(item['symbol']) & catalog.ex_date.eq(observed)
            if mask.sum() != 1:
                raise ValueError('No unique catalog event for verified record date')
            old = catalog.loc[mask, 'record_date'].iloc[0]
            if pd.notna(old) and old != item['record_date']:
                raise ValueError('Conflicting catalog record date')
            if observed != item['ex_date']:
                original = catalog.loc[mask].iloc[0]
                if (not original.factor_change_observed or original.factor_observed_dates != observed
                        or original.candidate_rows != 0 or original.supplemental_candidate_rows != 0
                        or (catalog.symbol.eq(item['symbol']) & catalog.ex_date.eq(item['ex_date'])).any()):
                    raise ValueError('Observed-date event has independent terms or an existing true ex-date')
                align_factor_date(item, sessions, frames[item['symbol']])
                catalog.loc[mask, 'ex_date'] = item['ex_date']
            catalog.loc[mask, 'record_date'] = item['record_date']
            catalog.loc[mask, 'record_date_primary_verified'] = True
        else:
            if 'baostock_status' in item:
                source = read(item['baostock_status'])
                code = item['symbol'][:2] + '.' + item['symbol'][2:]
                day = pd.Timestamp(item['day'])
                index = sessions.get_loc(day)
                neighbors = [str(sessions[i].date()) for i in (index - 1, index, index + 1)]
                rows = source['rows']
                if (source['provider'] != 'BaoStock' or source['query']['code'] != code
                        or source['query']['frequency'] != 'd' or source['query']['adjustflag'] != '3'
                        or [row['code'] for row in rows] != [code] * 3
                        or [row['date'] for row in rows] != neighbors
                        or [row['tradestatus'] for row in rows] != ['1', '0', '1']):
                    raise ValueError('Exact nontrading session could not be confirmed')
            facts.append(dict(fact_id=item['url'], symbol=item['symbol'],
                start_date=item['day'], start_precision='OPEN',
                end_date=item['day'], end_kind='CONFIRMED_THROUGH_INCLUSIVE'))
    packets = ([overlay['exchange']] if 'exchange' in overlay else []) + overlay.get('additional_exchange', [])
    for packet in packets:
        exchange, _ = verify_exchange_halts(packet)
        facts.extend(exchange)
    return catalog, facts



def bind_archived_record_dates(catalog, archives, sessions, symbols):
    """Bind only primary record-date evidence for frozen eligible symbols."""
    admitted, withheld = {}, Counter()
    relevant = catalog[catalog.symbol.isin(symbols)].copy()
    repeated = relevant.duplicated(['symbol', 'ex_date'], keep=False)
    unique = relevant.loc[~repeated].set_index(['symbol', 'ex_date'])
    next_session = dict(zip(sessions[:-1], sessions[1:], strict=True))
    for file in archives:
        receipt = read(file)
        if receipt['status'] != 'PASS_A_SHARE_PRIMARY_RECORD_DATES':
            raise ValueError('Unverified record-date archive: ' + file)
        for item in receipt['accepted_events']:
            record, ex = item['record_date'], item['ex_date']
            key = item['symbol'], ex
            if key not in unique.index or next_session.get(pd.Timestamp(record)) != pd.Timestamp(ex):
                continue
            old = unique.at[key, 'record_date']
            if pd.notna(old) and old != record:
                withheld['record_date_conflict'] += 1
                continue
            if admitted.get(key) == record:
                continue
            path = item['primary']
            if sha(path) != item['source_sha256']:
                raise ValueError('Changed archived issuer original: ' + path)
            pages = list(PdfReader(ROOT / path).pages)
            for ref in [item['identity'], *item['date_spans']]:
                raw = pages[ref['page'] - 1].extract_text()
                if raw[ref['start']:ref['end']] != ref['quote']:
                    raise ValueError('Changed archived issuer quote: ' + path)
            admitted[key] = record
    catalog = catalog.copy()
    keys = pd.MultiIndex.from_frame(catalog[['symbol', 'ex_date']])
    matches = keys.isin(admitted)
    catalog.loc[matches, 'record_date'] = [admitted[key] for key in keys[matches]]
    catalog.loc[matches, 'record_date_primary_verified'] = True
    return catalog, dict(applied=len(admitted), withheld=dict(withheld),
                         archive_sha256={file: sha(file) for file in archives})



def conditional_fractional_ledger(ledger_type, direction, protocol_digest):
    """Reuse the registered two possible integer credits for the 2013 Shenzhen notice."""
    rounding = {'floor': ROUND_FLOOR, 'ceiling': ROUND_CEILING}[direction]

    class ConditionalLedger(ledger_type, FractionalScenarioLedger):
        def scope_guard(self, day, clock):
            result = super().scope_guard(day, clock)
            if (clock != 'RECORD_CLOSE' or result is None
                    or result['reason'] != 'MIXED_FRACTIONAL_ALLOCATION_UNKNOWN'):
                return result
            candidates = [event for event in self.events if event['event_id'] == TARGET
                          and event['symbol'] == result['symbol']
                          and pd.Timestamp(event['record_date']) == day]
            if not candidates:
                return result
            event, = candidates
            if (event['symbol'], event['record_date'], event['bonus_per_share'],
                    event['transfer_per_share']) != ('sz002385', '2013-05-27', '0', '0.9989711'):
                raise ValueError('Different issuer terms for conditional allocation')
            quantity = self.quantities(self.physical_lots)[event['symbol']]
            shares = number(event['transfer_per_share']) * quantity
            self.allocation_case = dict(event_id=TARGET, original_qty=quantity,
                transfer_qty=int(shares.to_integral_value(rounding=rounding)),
                primary_sha256=event['primary_sha256'], source_review_sha256=event['source_review_sha256'],
                protocol_sha256=protocol_digest, assumption_kind=ASSUMPTION, actual_allocation_verified=False)
            return super().scope_guard(day, clock)

    return ConditionalLedger



def daily_net_reentry_ledger(ledger_type):
    """Permit a full sale and new physical lot while tax lots settle on daily net shares."""

    class DailyNetReentryLedger(ledger_type):
        def sell(self, symbol, quantity, price, fees=0):
            super().sell(symbol, quantity, price, fees)
            if symbol in self.mixed_sold_today:
                if self.quantities(self.physical_lots).get(symbol, 0):
                    raise ValueError('Mixed sale must empty the physical position before a new purchase')
                # Physical T+1 still applies to the new lot. Keep the old tax
                # lots and claims for the inherited end-of-day net FIFO.
                self.mixed_sold_today.remove(symbol)
                self._record('MIXED_SALE_DAILY_NET_SCOPE', symbol=symbol, sold_quantity=quantity)

    return DailyNetReentryLedger


def run(protocol):
    committed(protocol)
    settings = read(protocol)
    for path, digest in settings['frozen_sha256'].items():
        if sha(path) != digest:
            raise ValueError('Changed replay input: ' + path)
    output = ROOT / settings['report']
    details = ROOT / settings['ledgers']
    details.mkdir(parents=True, exist_ok=True)
    with (details / '.replay.lock').open('a') as lock:
        flock(lock, LOCK_EX | LOCK_NB)
        if output.exists():
            raise FileExistsError(output)
        replay_accounts(protocol, settings, output, details)


def replay_accounts(protocol, settings, output, details):
    spec = read(settings['parent'])
    source = read(spec['v94_protocol'])
    score_source = read(spec['rolling_scores'])
    if sha(score_source['scores']) != score_source['scores_sha256']:
        raise ValueError('Changed ranking input')
    calendar = pd.read_csv(ROOT / source['calendar'], usecols=['date'], parse_dates=['date']).date
    full_calendar = pd.DatetimeIndex(calendar[calendar.between(source['start'], source['end'])])
    requested_start = pd.Timestamp(settings.get('start', source['start']))
    anchors = full_calendar[::5]
    anchors = anchors[anchors >= requested_start]
    if anchors.empty:
        raise ValueError('No frozen signal in the requested period')
    sessions = full_calendar[full_calendar >= anchors[0]]
    scores = pd.read_parquet(ROOT / score_source['scores'])
    scores = scores[scores.date.isin(anchors)]
    if not pd.DatetimeIndex(scores.date.unique()).sort_values().equals(anchors):
        raise ValueError('Missing scheduled ranking')
    if scores.duplicated(['date', 'symbol']).any():
        raise ValueError('Duplicate ranked security')
    catalog = pd.read_csv(ROOT / spec['catalog'])
    factors = pd.read_csv(ROOT / source['factor_observations'])
    facts = [*read(spec['pause_bindings'])['facts'], *read(settings['halt_audit'])['facts']]
    frames = BoundedFrames()
    if 'source_evidence' in settings:
        catalog, additional_facts = apply_source_evidence(catalog, settings['source_evidence'], sessions, frames)
        facts.extend(additional_facts)
    record_audit = None
    if settings.get('record_date_archives'):
        selected = set().union(*(set(physical.rank_signals(scores, model, sessions).symbol) for model in MODELS))
        catalog, record_audit = bind_archived_record_dates(catalog, settings['record_date_archives'], sessions, selected)
    extra_cash = [event for path in settings.get('additional_cash_proofs', []) for event in verified_events(path)]
    for path in settings.get('legacy_cash_proofs', []):
        extra_cash.extend(verified_legacy_cash(path))
    extra_shares = [event for path in settings.get('legacy_bonus_proofs', []) for event in verified_legacy_bonus(path)]
    for path in settings.get('premium_transfer_proofs', []):
        extra_shares.extend(verified_premium_transfer(path))
    legacy_whole = [event for path in settings.get('legacy_whole_transfer_proofs', [])
                    for event in verified_whole_legacy_transfer(path)]
    ledger, cash, mixed = load_actions(spec, source, sessions, extra_cash, extra_shares, legacy_whole)
    direction = settings.get('fractional_allocation')
    protocol_digest = sha(protocol)
    if direction:
        ledger = conditional_fractional_ledger(ledger, direction, protocol_digest)
    if settings.get('same_day_mixed_reentry'):
        ledger = daily_net_reentry_ledger(ledger)
    output.parent.mkdir(parents=True, exist_ok=True)
    dates = sessions.strftime('%Y-%m-%d').tolist()
    summaries, equity_by_account = {}, {}
    for horizon, bps, model in product(HORIZONS, COSTS, MODELS):
        account = f'h{horizon}__{bps}bps__{model}'
        folder = details / account
        if folder.exists():
            summaries[account], equity_by_account[account] = load_account(
                folder, protocol_digest, dates, model, horizon, bps)
            print(account, 'reused verified checkpoint', flush=True)
            continue
        picks = physical.rank_signals(scores, model, sessions)
        symbols = set(picks.symbol)
        replay = ContinuousReplay(sessions, scores, model, bps, frames, catalog[catalog.symbol.isin(symbols)],
                                  [e for e in cash if e['symbol'] in symbols],
                                  factor_observations=factors[factors.symbol.isin(symbols)].to_dict('records'),
                                  mixed_events=[e for e in mixed if e['symbol'] in symbols],
                                  horizon=horizon, ledger_type=ledger)
        result, equity, orders, batches, candidates = replay.run()
        if equity.date.tolist() != dates:
            raise ValueError('Continuous account lost calendar sessions')
        if result['candidate_rows_preserved'] != len(picks):
            raise ValueError('Continuous account lost submitted rankings')
        cash_audit = reconcile_cash(replay, equity, orders, batches)
        gaps = opening_gaps(replay, orders, facts)
        missing = [gaps[0]['date']] if gaps else []
        if result['first_interruption']:
            missing.append(result['first_interruption']['date'])
        known_prefix = equity if not missing else equity[equity.date.lt(min(missing))]
        equity_by_account[account] = known_prefix
        last = known_prefix.date.iloc[-1] if len(known_prefix) else None
        summaries[account] = dict(model=model, horizon=horizon, slippage_bps=bps,
            last_complete_session=last, complete_sessions=len(known_prefix), first_account_interruption=result['first_interruption'],
            first_unverified_opening=gaps[0] if gaps else None, unverified_opening_count=len(gaps),
            cash_audit=cash_audit, prefix_metrics=metrics(known_prefix, last) if last else None,
            conditional_share_credit=getattr(replay.ledger, 'allocation_case', None),
            mixed_sales_under_daily_net=sum(row['kind'] == 'MIXED_SALE_DAILY_NET_SCOPE'
                                            for row in replay.ledger.receipts),
            blocked_reasons=dict(Counter(orders.loc[orders.filled_qty.eq(0), 'reason'])) if not orders.empty else {})
        save_account(folder, protocol_digest, summaries[account],
                     dict(equity=equity, orders=orders, batches=batches, candidates=candidates),
                     replay.ledger.receipts)
        print(account, last, result['first_interruption'], gaps[0] if gaps else None, flush=True)
    ends = [item['last_complete_session'] for item in summaries.values()]
    common_end = min(ends) if all(ends) else None
    for account, summary in summaries.items():
        summary['matched_prefix_metrics'] = metrics(equity_by_account[account], common_end) if common_end else None
    report = dict(status='CONTINUOUS_ACCOUNT_HISTORICAL_DIAGNOSTIC', protocol_sha256=protocol_digest,
        principal_cny=int(CAPITAL), exposure_cap=1, scheduled_sessions=len(sessions), signal_days=len(sessions[::5]),
        requested_start=requested_start.date().isoformat(),
        historical_start=sessions[0].date().isoformat(), historical_end=sessions[-1].date().isoformat(),
        latest_common_complete_session=common_end, accounts=summaries,
        source_evidence=settings.get('source_evidence'), record_date_archives=record_audit,
        fractional_allocation=direction, historical_pit_complete=False,
        broker_reconciled=False, qualified_win_rate=None)
    with TemporaryDirectory(dir=output.parent, prefix='.report-') as staging:
        staged = Path(staging) / output.name
        write(staged, report)
        output.hardlink_to(staged)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('protocol', type=Path)
    args = parser.parse_args()
    with (patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline),
          patch.object(socket, 'getaddrinfo', offline)):
        run(str(args.protocol))
