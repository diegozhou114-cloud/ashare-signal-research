"""Explicit implementation-table zero evidence within the unchanged v44 scope.

Issuer coefficients govern simulated cash and supplementary withholding. New
shares retain unknown tax age; all v37 guards and settlement methods apply.
"""
import re

import pandas as pd

from cash_settlement import number
from holding_tax_v20 import regime_for
from mixed_settlement_v37 import MixedSimulationLedger


TABLE_METHOD = 'IMPLEMENTATION_TABLE_EXPLICIT_ZERO_WITH_HEADER_AND_TOTAL_ROW'


def validate_table_proof(e):
    proof = e.get('zero_bonus_certification') or {}
    if (proof.get('source_review_sha256') != e.get('source_review_sha256') or
            proof.get('symbol') != e.get('symbol') or proof.get('literal_bonus_cell') != '0' or
            proof.get('bonus_column') != '送股' or proof.get('total_row_label') != '三、股份总数' or
            proof.get('blank_is_zero') is not False or proof.get('dash_is_zero') is not False or
            not re.fullmatch('[0-9a-f]{64}', proof.get('supplement_review_sha256',''))):
        raise ValueError('Missing explicit table-zero certification')
    ident = proof.get('implementation_source_id')
    header, total = proof.get('header_evidence',{}), proof.get('total_row_evidence',{})
    for ref in [header,total]:
        if (not ident or ref.get('announcement_id') != ident or
                ref.get('source_sha256') != e.get('primary_sha256') or
                not ref.get('source_file') or not isinstance(ref.get('page'),int) or ref['page'] < 1 or
                not isinstance(ref.get('start'),int) or not isinstance(ref.get('end'),int) or
                ref['start'] < 0 or ref['end'] <= ref['start'] or
                not isinstance(ref.get('quote'),str) or ref['end']-ref['start'] != len(ref['quote'])):
            raise ValueError('Mismatched table source reference')
    if header['source_file'] != total['source_file'] or total['page'] not in [header['page'],header['page']+1]:
        raise ValueError('Unlinked table header and total')
    h, r = ''.join(header['quote'].split()), total['quote'].split()
    if ('发行新股送股公积金转股其他小计' not in h or len(r) != 10 or
            r[0] != '三、股份总数' or r[3] != '0' or r[4] != '0'):
        raise ValueError('Bonus cell is not literal zero under complete header')


def validate_transfer(event):
    e = dict(event)
    required = ['event_id', 'symbol', 'announcement_date', 'record_date', 'ex_date', 'pay_date',
        'credit_date', 'first_trading_date', 'cash_per_share', 'bonus_per_share', 'transfer_per_share',
        'announced_net_cash_per_share', 'announced_short_supplement_per_old_share',
        'announced_medium_supplement_per_old_share', 'primary_sha256', 'source_review_sha256']
    if any(e.get(k) in (None, '') for k in required) or e.get('primary_verified') is not True:
        raise ValueError('Unverified transfer terms')
    if any(not re.fullmatch('[0-9a-f]{64}', e[k]) for k in ['primary_sha256', 'source_review_sha256']):
        raise ValueError('Missing source fingerprint')
    proof = e.get('zero_bonus_certification', {})
    if proof.get('method') == TABLE_METHOD:
        validate_table_proof(e)
    elif (proof.get('method') != 'EXPLICIT_PLAN_ZERO_WITH_UNAMENDED_ADOPTION_AND_MATCHING_IMPLEMENTATION' or
            any(not proof.get(k) for k in ['annual_source_id', 'adoption_source_id', 'implementation_source_id']) or
            proof.get('source_review_sha256') != e['source_review_sha256']):
        raise ValueError('Missing explicit zero-bonus approval chain')
    clocks = pd.to_datetime([e[k] for k in ['announcement_date', 'record_date', 'ex_date',
        'pay_date', 'credit_date', 'first_trading_date']], errors='coerce').normalize()
    a, r, x, p, c, t = clocks
    if any(pd.isna(d) for d in clocks) or not a <= r < x == p == c == t or regime_for(r) != 'legacy':
        raise ValueError('Outside transfer clock scope')
    cash, net = number(e['cash_per_share']), number(e['announced_net_cash_per_share'])
    short = number(e['announced_short_supplement_per_old_share'])
    medium = number(e['announced_medium_supplement_per_old_share'])
    if not (cash > net > 0 and short > medium > 0 and
            number(e['bonus_per_share']) == 0 and number(e['transfer_per_share']) > 0):
        raise ValueError('Outside zero-bonus transfer amount scope')
    e['literal_mixed_coefficients'] = True
    return e


class TransferSimulationLedger(MixedSimulationLedger):
    def __init__(self, capital, sessions, cash_events, mixed_events=()):
        mixed_events = list(mixed_events)
        transfers = [e for e in mixed_events if e.get('zero_bonus_certification') is not None]
        old = [e for e in mixed_events if e.get('zero_bonus_certification') is None]
        super().__init__(capital, sessions, cash_events, old)
        self.events.extend(validate_transfer(e) for e in transfers)
        if (len({e['event_id'] for e in self.events}) != len(self.events) or
                len({(e['symbol'], e['record_date'], e['ex_date']) for e in self.events}) != len(self.events)):
            raise ValueError('Duplicate action')
        for e in transfers:
            for key in ['record_date', 'ex_date']:
                day = pd.Timestamp(e[key])
                if day < self.calendar[0] or (day <= self.calendar[-1] and day not in self.calendar):
                    raise ValueError('Missing transfer calendar')
