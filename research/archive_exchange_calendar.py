"""Archive the Shanghai exchange's published annual closure schedule."""
import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import unicodedata

from bs4 import BeautifulSoup
import requests

URL = 'https://www.sse.com.cn/disclosure/dealinstruc/closed/'
HOLIDAYS = {'元旦', '春节', '清明节', '劳动节', '端午节', '中秋节', '国庆节'}
DATE = r'(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日\(星期([一二三四五六日天])\)'
CLOSURE = re.compile(rf'^{DATE}(?:至{DATE})?休市(?=[,。]|$)')


def parse(body, year):
    page = BeautifulSoup(body, 'html.parser')
    heading = next((tag for tag in page.select('.sse_colContent strong')
                    if tag.get_text(strip=True) == f'{year}年休市安排'), None)
    if heading is None:
        raise ValueError(f'Shanghai Stock Exchange has no {year} annual schedule on this page')
    table = heading.find_next_sibling('div')
    if table is None:
        raise ValueError('Annual closure table missing')
    seen, weekdays, intervals = set(), set(), []
    for row in table.select('tr'):
        cells = row.find_all('td', recursive=False)
        if len(cells) != 2:
            raise ValueError('Unexpected annual closure row')
        names = set(re.split(r'[、和及]', cells[0].get_text(strip=True).rstrip('：:')))
        if not names or names - HOLIDAYS or names.intersection(seen):
            raise ValueError(f'Unexpected or repeated holiday: {sorted(names)}')
        clause = cells[1].get_text(' ', strip=True)
        compact = ''.join(unicodedata.normalize('NFKC', clause).split())
        match = CLOSURE.match(compact)
        if match is None:
            raise ValueError(f'Unrecognized closure dates: {clause}')

        def parse_date(parts, default_year):
            stated_year, month, day, weekday = parts
            value = date(int(stated_year or default_year), int(month), int(day))
            if '一二三四五六日'[value.weekday()] != weekday.replace('天', '日'):
                raise ValueError(f'Calendar weekday and exchange notice disagree: {clause}')
            return value

        first = parse_date(match.groups()[:4], year)
        last = parse_date(match.groups()[4:], first.year) if match[6] else first
        if not 0 <= (last-first).days <= 31 or not first.year <= year <= last.year:
            raise ValueError(f'Unsupported annual closure interval: {clause}')
        for offset in range((last-first).days + 1):
            day = first + timedelta(days=offset)
            if day.year == year and day.weekday() < 5:
                weekdays.add(day.isoformat())
        seen.update(names)
        intervals.append(dict(holidays=sorted(names), start=first.isoformat(), end=last.isoformat(),
                              notice_text=clause))
    if seen != HOLIDAYS:
        raise ValueError(f'Annual schedule is incomplete: {sorted(HOLIDAYS-seen)}')
    return dict(year=year, closed_weekdays=sorted(weekdays), intervals=intervals)


def collect(year, output):
    response = requests.get(URL, timeout=(6, 12), allow_redirects=False)
    if response.status_code != 200 or response.url != URL:
        raise ValueError(f'Unexpected response from the Shanghai Stock Exchange: {response.status_code}')
    body = response.content
    schedule = parse(body, year)
    output.mkdir(parents=True)
    (output/'notice.html').write_bytes(body)
    receipt = dict(schedule, source_url=URL, retrieved_at=datetime.now(timezone.utc).isoformat(),
                   notice_sha256=hashlib.sha256(body).hexdigest(), http_date=response.headers.get('Date'))
    with (output/'schedule.json').open('x', encoding='utf-8') as file:
        json.dump(receipt, file, ensure_ascii=False, indent=2)
        file.write('\n')
    return receipt


def closed_days(year, archive):
    """Rebuild the closure dates from the archived notice before operational use."""
    try:
        body = (archive/'notice.html').read_bytes()
        receipt = json.loads((archive/'schedule.json').read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise ValueError(f'No readable verified exchange calendar for {year}') from error
    if (not isinstance(receipt, dict) or receipt.get('source_url') != URL
            or receipt.get('notice_sha256') != hashlib.sha256(body).hexdigest()):
        raise ValueError(f'Exchange calendar receipt does not match the archived notice for {year}')
    schedule = parse(body, year)
    if any(receipt.get(key) != value for key, value in schedule.items()):
        raise ValueError(f'Exchange calendar dates differ from the archived notice for {year}')
    return set(schedule['closed_weekdays'])


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('year', type=int)
    cli.add_argument('output', type=Path)
    args = cli.parse_args()
    collect(args.year, args.output)
