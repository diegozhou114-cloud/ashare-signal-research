"""One source-audited approval chain on the existing natural-period cash path."""
import json
from pathlib import Path

import pandas as pd

from asr_eastmoney_pairs_v78 import sha
from derived_rights_settlement_v139 import DerivedRightsLedger as PriorLedger
from derived_rights_settlement_v139 import audited_events as earlier_events

ROOT = Path(__file__).resolve().parent
SOURCE_AUDIT = 'reports_v3/asr_v142a/approved_cash_sources_20261119/source_verification.json'
SOURCE_AUDIT_SHA256 = '862aa51a156e810149210cb7a3f41fa95e9c49345eea5e46a1842347ad759929'


def new_events():
    if sha(ROOT / SOURCE_AUDIT) != SOURCE_AUDIT_SHA256:
        raise ValueError('Changed approved cash source audit')
    audit = json.loads((ROOT / SOURCE_AUDIT).read_bytes())
    if audit['status'] != 'PASS_V142_PRIMARY_APPROVAL_CHAIN_EXPLICIT_ZERO_CASH':
        raise ValueError('Unqualified approved cash source')
    spec = json.loads((ROOT / 'research/asr_v142_approved_cash_audit.json').read_bytes())
    if sha(ROOT / 'research/asr_v142_approved_cash_audit.json') != audit['protocol_sha256']:
        raise ValueError('Changed approved cash audit protocol')
    for name, digest in spec['frozen_sha256'].items():
        if sha(ROOT / name) != digest:
            raise ValueError('Changed approval-chain evidence: ' + name)
    return audit['accepted_events']


def audited_events(): return earlier_events() + new_events()


class DerivedRightsLedger(PriorLedger):
    def __init__(self, capital, sessions, cash_events, mixed_events=()):
        cash_events, mixed_events = list(cash_events), list(mixed_events)
        if any(e['event_id'].startswith('v142_') for e in mixed_events):
            raise ValueError('Approved pure cash must not enter share-credit accounting')
        accepted = new_events()
        for event in cash_events:
            if event['event_id'].startswith('v142_') and accepted.count(event) != 1:
                raise ValueError('Event differs from audited approved cash payload')
        super().__init__(capital, sessions, cash_events, mixed_events)
        for event in cash_events:
            if event['event_id'].startswith('v142_'):
                day = pd.Timestamp(event['ex_date'])
                if day < self.calendar[0] or (day <= self.calendar[-1] and day not in self.calendar):
                    raise ValueError('Missing approved cash ex-date calendar')
