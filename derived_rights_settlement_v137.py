"""Two source-audited modern zero-bonus transfers; retain all SHORT guards."""
import json
from pathlib import Path

import pandas as pd

from asr_eastmoney_pairs_v78 import sha
from derived_rights_settlement_v129 import DerivedRightsLedger as PriorLedger
from derived_rights_settlement_v129 import audited_events as earlier_events

ROOT = Path(__file__).resolve().parent
SOURCE_AUDIT = ROOT / 'reports_v3/asr_v136a/complete_rights_sources_20261119/source_verification.json'
SOURCE_AUDIT_SHA256 = '8fdc5a289b4ed01bb3370de7eee9b2c5c9343f864180821f117ec5c3332bc77b'


def new_events():
    if sha(SOURCE_AUDIT) != SOURCE_AUDIT_SHA256:
        raise ValueError('Changed modern issuer source audit')
    audit = json.loads(SOURCE_AUDIT.read_bytes())
    if audit['status'] != 'PASS_V136_ALL82_CENSUS_TWO_MODERN_ISSUER_EVENTS':
        raise ValueError('Unqualified modern issuer sources')
    return audit['accepted_events']


def audited_events(): return earlier_events() + new_events()


def validate_new(event):
    if sum(e == event for e in new_events()) != 1:
        raise ValueError('Event differs from independently audited modern issuer payload')
    if sha(ROOT / event['source_file']) != event['primary_sha256']:
        raise ValueError('Changed modern issuer PDF')
    return dict(event)


class DerivedRightsLedger(PriorLedger):
    def __init__(self, capital, sessions, cash_events, mixed_events=()):
        cash_events, mixed_events = list(cash_events), list(mixed_events)
        if any(e['event_id'].startswith('v136_') for e in cash_events):
            raise ValueError('Modern transfer must not enter the pure-cash path')
        new = [e for e in mixed_events if e['event_id'].startswith('v136_')]
        old = [e for e in mixed_events if not e['event_id'].startswith('v136_')]
        validated = [validate_new(e) for e in new]
        super().__init__(capital, sessions, cash_events, old)
        # The inherited mixed ledger already uses the issuer's initial net and
        # SHORT supplement coefficients. The two exact modern source payloads
        # have initial net=gross and SHORT supplement=.20*gross; do not alter
        # generic legacy validation or invent the tax age of credited shares.
        self.events.extend(validated)
        if (len({e['event_id'] for e in self.events}) != len(self.events) or
                len({(e['symbol'], e['record_date'], e['ex_date']) for e in self.events}) != len(self.events)):
            raise ValueError('Duplicate modern action')
        for event in validated:
            for key in ('record_date', 'ex_date'):
                day = pd.Timestamp(event[key])
                if day < self.calendar[0] or (day <= self.calendar[-1] and day not in self.calendar):
                    raise ValueError('Missing modern transfer calendar')
