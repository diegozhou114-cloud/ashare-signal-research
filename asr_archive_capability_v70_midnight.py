"""Accept explicitly serialized naive midnight daily dates in older archives."""
from datetime import datetime
import sys

import asr_archive_capability_v70 as archive

_plain_day = archive.day


def canonical_daily_date(value):
    if isinstance(value, str) and len(value) > 10:
        if len(value) < 19 or value[10] not in ('T', ' '):
            raise ValueError('Unsupported serialized daily date')
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None or parsed.time().isoformat() != '00:00:00':
            raise ValueError('Only naive midnight daily dates are accepted')
        return _plain_day(parsed)
    return _plain_day(value)


if __name__ == '__main__':
    archive.day = canonical_daily_date
    archive.run(sys.argv[1])
