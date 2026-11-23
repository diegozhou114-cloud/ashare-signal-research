"""Classify recorded suspension intervals without inventing historical status.

The free upstream can return future starts despite its requested date. Preserve
intraday timestamps and never use a predicted resumption date as an observed end.
This source diagnostic does not authorize trades or alter the signal universe.
"""
from datetime import date, datetime, time

from asr_forward_v53 import main_board


def classify_snapshot(payload, day, symbols):
    session = date.fromisoformat(day)
    if session.isoformat() != day or session.weekday() >= 5:
        raise ValueError('Expected an explicit weekday session from the caller calendar')
    if not isinstance(symbols, list) or len(set(symbols)) != len(symbols) or not all(main_board(s) for s in symbols):
        raise ValueError('Expected unique main-board identities')
    result = payload.get('result') or {}
    rows = result.get('data')
    if (payload.get('success') is not True or type(result.get('pages')) is not int or result['pages'] != 1
        or not isinstance(rows, list) or type(result.get('count')) is not int or result['count'] != len(rows)):
        raise ValueError('Incomplete or invalid suspension response')
    identities = {}
    for row in rows:
        code = row['SECURITY_CODE']
        expected_venue = '.SH' if main_board('sh' + str(code)) else '.SZ' if main_board('sz' + str(code)) else None
        if (not isinstance(code, str) or len(code) != 6 or not code.isdigit()
            or code in identities or row['SECUCODE'] not in {code + '.SH', code + '.SZ', code + '.BJ'}
            or (expected_venue is not None and row['SECUCODE'] != code + expected_venue)):
            raise ValueError('Duplicate or inconsistent suspension identity')
        identities[code] = row
    opening, closing = (datetime.combine(session, time(9, 30)), datetime.combine(session, time(15)))
    classified = []
    for symbol in symbols:
        raw = identities.get(symbol[2:])
        state, start, end = 'NOT_LISTED_NOT_PROOF_OF_TRADING', None, None
        if raw is not None:
            values = [raw.get('SUSPEND_START_TIME'), raw.get('SUSPEND_END_TIME')]
            parsed = []
            for value in values:
                if value is None:
                    parsed.append(None)
                elif not isinstance(value, str) or not value.strip():
                    raise ValueError('Invalid suspension timestamp')
                else:
                    timestamp = datetime.strptime(value, '%Y-%m-%d %H:%M:%S')
                    if timestamp.strftime('%Y-%m-%d %H:%M:%S') != value:
                        raise ValueError('Expected exact local exchange timestamps')
                    parsed.append(timestamp)
            start, end = parsed
            if end is not None and start is not None and end < start:
                raise ValueError('Reversed suspension interval')
            if start is None:
                state = 'UNKNOWN_START'
            elif start > closing:
                state = 'FUTURE_START_IGNORED'
            elif end is None:
                state = 'UNKNOWN_END_NOT_ASSUMED_ACTIVE'
            elif start <= opening and end >= closing:
                state = 'RECORDED_FULL_DAY_INTERVAL'
            elif start <= closing and end >= opening:
                state = 'PARTIAL_DAY_INTERVAL_NOT_FULL_DAY'
            else:
                state = 'OUTSIDE_DAY_NOT_PROOF_OF_TRADING'
        classified.append(dict(symbol=symbol, day=day, state=state,
            recorded_start=start.isoformat(sep=' ') if start else None,
            recorded_end=end.isoformat(sep=' ') if end else None,
            predicted_resumption_used=False, historical_pit_certified=False,
            query_date_is_not_pit_certificate=True, absence_proves_trading=False,
            raw_record=raw))
    return classified
