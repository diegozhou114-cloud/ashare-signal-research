"""Two audited joint-zero cash distributions in the existing natural-period ledger."""
import json
from pathlib import Path

import pandas as pd

from asr_eastmoney_pairs_v78 import sha
from derived_rights_settlement_v137 import DerivedRightsLedger as PriorLedger
from derived_rights_settlement_v137 import audited_events as earlier_events

ROOT = Path(__file__).resolve().parent
SOURCE_AUDIT = ROOT / 'reports_v3/asr_v138/cash_conservation_sources_20261119/source_verification.json'
SOURCE_AUDIT_SHA256 = '309977f3da5cb12a0935508da4d0729bb4360eb6c9f735845697ce330dd3ddd4'


def new_events():
    if sha(SOURCE_AUDIT) != SOURCE_AUDIT_SHA256:
        raise ValueError('Changed joint-zero cash source audit')
    audit = json.loads(SOURCE_AUDIT.read_bytes())
    if audit['status'] != 'PASS_V138_ALL80_CENSUS_TWO_DERIVED_JOINT_ZERO_CASH_EVENTS':
        raise ValueError('Unqualified joint-zero cash issuer terms')
    return audit['accepted_events']


def audited_events(): return earlier_events() + new_events()


def validate_new(event):
    if sum(e == event for e in new_events()) != 1:
        raise ValueError('Event differs from independently audited joint-zero cash payload')
    if sha(ROOT / event['source_file']) != event['primary_sha256']:
        raise ValueError('Changed joint-zero cash issuer PDF')
    return dict(event)


class DerivedRightsLedger(PriorLedger):
    def __init__(self, capital, sessions, cash_events, mixed_events=()):
        cash_events, mixed_events = list(cash_events), list(mixed_events)
        if any(e['event_id'].startswith('v138_') for e in mixed_events):
            raise ValueError('Joint-zero cash event must not use the share-credit path')
        new = [validate_new(e) for e in cash_events if e['event_id'].startswith('v138_')]
        # The inherited pure-cash path already handles both tax regimes and
        # natural holding periods. Do not insert share clocks or mixed flags.
        super().__init__(capital, sessions, cash_events, mixed_events)
        for event in new:
            day = pd.Timestamp(event['ex_date'])
            if day < self.calendar[0] or (day <= self.calendar[-1] and day not in self.calendar):
                raise ValueError('Missing joint-zero cash ex-date calendar')
