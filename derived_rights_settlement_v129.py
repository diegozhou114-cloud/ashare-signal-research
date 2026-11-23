"""Add two independently audited issuer events to the unchanged ledger domains."""
import json
from pathlib import Path

import pandas as pd

from asr_eastmoney_pairs_v78 import sha
from derived_rights_settlement_v119 import DerivedRightsLedger as PriorLedger
from derived_rights_settlement_v119 import audited_events as earlier_events

ROOT = Path(__file__).resolve().parent
SOURCE_AUDIT = ROOT / 'reports_v3/asr_v128/complete_rights_sources_20261119/source_verification.json'
SOURCE_AUDIT_SHA256 = '8f252e3a31e8ed8dbdc5e4713ad5730e7e1a79752e2fccca50251308562da317'


def new_events():
    if sha(SOURCE_AUDIT) != SOURCE_AUDIT_SHA256:
        raise ValueError('Changed complete-rights source audit')
    audit = json.loads(SOURCE_AUDIT.read_text())
    if audit['status'] != 'PASS_V128_ALL44_TWO_COMPLETE_ISSUER_EVENTS':
        raise ValueError('Unqualified complete-rights issuer terms')
    return audit['accepted_events']


def audited_events(): return earlier_events() + new_events()


def validate_new(event):
    if sum(e == event for e in new_events()) != 1:
        raise ValueError('Event differs from independently audited issuer payload')
    if sha(ROOT / event['source_file']) != event['primary_sha256']:
        raise ValueError('Changed original issuer PDF')
    return dict(event)


class DerivedRightsLedger(PriorLedger):
    def __init__(self, capital, sessions, cash_events, mixed_events=()):
        cash_events, mixed_events = list(cash_events), list(mixed_events)
        # Pure cash goes through HoldingCashLedger. No invented share-credit or
        # listing clock is attached to the later same-event zero confirmation.
        for event in cash_events:
            if event['event_id'].startswith('v128_'): validate_new(event)
        new = [e for e in mixed_events if e['event_id'].startswith('v128_')]
        old = [e for e in mixed_events if not e['event_id'].startswith('v128_')]
        validated = [validate_new(e) for e in new]
        super().__init__(capital, sessions, cash_events, old)
        self.events.extend(validated)
        if (len({e['event_id'] for e in self.events}) != len(self.events) or
                len({(e['symbol'],e['record_date'],e['ex_date']) for e in self.events}) != len(self.events)):
            raise ValueError('Duplicate action')
        for event in validated:
            for key in ('record_date','ex_date'):
                day = pd.Timestamp(event[key])
                if day < self.calendar[0] or (day <= self.calendar[-1] and day not in self.calendar):
                    raise ValueError('Missing complete-rights calendar')
