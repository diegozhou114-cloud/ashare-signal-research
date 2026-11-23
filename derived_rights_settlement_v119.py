"""Four source-audited derived-zero events in the unchanged v37 SHORT domain."""
import json
from pathlib import Path

import pandas as pd

from asr_eastmoney_pairs_v78 import sha
from transfer_settlement_v45 import TransferSimulationLedger as PriorLedger
from derived_rights_settlement_v113 import audited_events as earlier_events

ROOT = Path(__file__).resolve().parent
SOURCE_AUDIT = ROOT / 'reports_v3/asr_v118a/complete_rights_sources_20261118/source_verification.json'
SOURCE_AUDIT_SHA256 = 'ceb9931b38d69e87936e545e1b1081ff3678dc558d58de01d5da589d91dd17c8'


def audited_events():
    if sha(SOURCE_AUDIT) != SOURCE_AUDIT_SHA256:
        raise ValueError('Changed derived-rights source audit')
    audit = json.loads(SOURCE_AUDIT.read_text())
    if audit['status'] != 'PASS_V118A_ALL26_REVIEWED_TWO_COMPLETE_DERIVED_ZERO_EVENTS':
        raise ValueError('Unqualified issuer source terms')
    return earlier_events() + audit['accepted_events']


def validate_derived(event):
    # Exact source-audited payload required; never manufacture a literal zero proof.
    matches = [e for e in audited_events() if e == event]
    if len(matches) != 1:
        raise ValueError('Event differs from the four independently audited issuer terms')
    if sha(ROOT / event['source_file']) != event['primary_sha256']:
        raise ValueError('Changed original issuer PDF')
    return dict(event)


class DerivedRightsLedger(PriorLedger):
    def __init__(self, capital, sessions, cash_events, mixed_events=()):
        mixed_events = list(mixed_events)
        new = [e for e in mixed_events if e.get('derived_zero_component') is not None]
        old = [e for e in mixed_events if e.get('derived_zero_component') is None]
        validated = [validate_derived(e) for e in new]
        super().__init__(capital, sessions, cash_events, old)
        self.events.extend(validated)
        if (len({e['event_id'] for e in self.events}) != len(self.events) or
                len({(e['symbol'], e['record_date'], e['ex_date']) for e in self.events}) != len(self.events)):
            raise ValueError('Duplicate action')
        for event in validated:
            for key in ('record_date', 'ex_date'):
                day = pd.Timestamp(event[key])
                if day < self.calendar[0] or (day <= self.calendar[-1] and day not in self.calendar):
                    raise ValueError('Missing derived-rights calendar')
