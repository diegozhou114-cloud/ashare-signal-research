"""Complete sealed opening cohorts once the same-day closing archive is verified."""
import argparse
from datetime import datetime
from subprocess import CalledProcessError
from time import sleep

import requests

from asr_eastmoney_pairs_v78 import utcnow
from asr_forward_v53 import LOCAL, current_session
from asr_signal_audit_v87 import committed
from research.apply_verified_paper_cash import run as settle_cash
from research.audit_public_paper_ledger import run as audit_ledger
from research.continue_verified_paper_exits import run as carry_exit
from research.replay_audited_open_pair import run as replay
from research.run_public_close_session import commit
from run_cash_conservation_v139 import ROOT, read, sha, write


def collect_index(day, start):
    data = ROOT / f'data_research/asr_forward_afterclose/{day}/public_ex_date_index'
    data.mkdir(parents=True)
    url = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
    params = dict(sortColumns='EX_DIVIDEND_DATE',sortTypes='1',pageSize='100',pageNumber='1',
                  reportName='RPT_SHAREBONUS_DET',columns='ALL',source='WEB',client='WEB',
                  filter=f"(EX_DIVIDEND_DATE>='{start}')(EX_DIVIDEND_DATE<='{day}')")
    response = requests.get(url, params=params, timeout=(3,5), allow_redirects=False)
    assert response.status_code == 200
    result = response.json()
    page = result['result']
    assert result['success'] and page['count'] == len(page['data']) and page['pages'] == 1
    assert all(start <= row['EX_DIVIDEND_DATE'][:10] <= day for row in page['data'])
    wire = data / 'wire.json'
    with wire.open('xb') as file:
        file.write(response.content)
    receipt = data / 'receipt.json'
    write(receipt, dict(url=url,params=params,file=str(wire),sha256=sha(wire),rows=page['count'],
                        retrieved_at=utcnow(),http_date=response.headers.get('Date')))
    return str(wire.relative_to(ROOT)), str(receipt.relative_to(ROOT))


def save_spec(path, values, sources, message):
    values.update(registered_at=utcnow(), frozen_sha256={file:sha(file) for file in sources})
    write(ROOT/path, values)
    commit([ROOT/path],message)


def run(protocol, wait=False):
    committed(protocol)
    plan = read(protocol)
    for file, digest in plan['frozen_sha256'].items():
        assert sha(file) == digest, file
    day = plan['day']
    audit_file = ROOT / plan['exit_audit']
    if wait:
        print('Waiting for the independently verified closing archive', day, flush=True)
        while datetime.now(LOCAL).date().isoformat() == day:
            try:
                if audit_file.exists() and read(audit_file)['status'] == 'SEALED_FOUR_MODEL_BATCH_RANKINGS':
                    committed(plan['exit_audit'])
                    break
            except (ValueError, OSError, CalledProcessError):
                pass
            sleep(20)
    current_session(day,datetime.now(LOCAL))
    committed(plan['exit_audit'])
    exit_audit = read(plan['exit_audit'])
    assert exit_audit['day'] == day and exit_audit['status'] == 'SEALED_FOUR_MODEL_BATCH_RANKINGS'
    closing = read(plan['capture_audit_protocol'])
    current_manifest = closing['capture_directory']+'/manifest.json'
    wire, receipt = collect_index(day,plan['action_start'])
    day_root = f'reports_v3/asr_forward_afterclose/{day}'
    contract_root = f'research/asr_daily_contracts/{day}'
    replay_file = f'{contract_root}/forward_paper_open_pair.json'
    raw_report = f'{day_root}/public_open_pair_paper.json'
    fields = ('intraday_audit','intraday_protocol','prior_manifest','prior_audit','exit_audit','signals','entry_universes')
    paper = {key:plan[key] for key in fields}
    paper.update(exit_manifest=current_manifest,actions_wire=wire,actions_receipt=receipt,report=raw_report)
    new_files = [protocol,current_manifest,plan['exit_audit'],plan['capture_audit_protocol'],wire,receipt,
                 'research/replay_audited_open_pair.py']
    save_spec(replay_file,paper,[*plan['frozen_sha256'],*new_files],f'Register {day} dated paper opening replay')
    replay(replay_file)
    audit_protocol = f'{contract_root}/forward_paper_open_pair_accounting.json'
    audit_report = f'{day_root}/public_open_pair_accounting.json'
    save_spec(audit_protocol, dict(paper_ledger=raw_report,paper_protocol=replay_file,report=audit_report),
              [replay_file,raw_report,'research/audit_public_paper_ledger.py'],f'Register {day} independent cash and fee audit')
    audit_ledger(audit_protocol)
    cash_protocol = f'{contract_root}/forward_paper_open_pair_cash.json'
    cash_report = f'{day_root}/public_open_pair_cash_verified.json'
    save_spec(cash_protocol,dict(opening_ledger=raw_report,opening_protocol=replay_file,
              cash_reference=plan['cash_reference'],report=cash_report),
              [raw_report,replay_file,plan['cash_reference'],audit_report,'research/apply_verified_paper_cash.py'],
              f'Register {day} verified distribution settlement')
    settle_cash(cash_protocol)
    delayed_protocol = f'{contract_root}/delayed_h1_exit.json'
    delayed_report = f'{day_root}/2026-11-19_h1_delayed_exit.json'
    values = dict(original_protocol=plan['delayed_original_protocol'],base_replay=plan['delayed_previous_ledger'],
        exit_day=day,prior_session_manifest=plan['prior_manifest'],prior_session_audit=plan['prior_audit'],
        exit_session_manifest=current_manifest,exit_session_audit=plan['exit_audit'],
        public_actions_wire=wire,public_actions_receipt=receipt,report=delayed_report)
    save_spec(delayed_protocol,values,[*plan['frozen_sha256'],*new_files,'research/continue_verified_paper_exits.py'],
              f'Register {day} continuation of the scheduled H1 exit')
    carry_exit(delayed_protocol)
    commit([ROOT/raw_report,ROOT/audit_report,ROOT/cash_report,ROOT/delayed_report],
           f'Seal {day} independently audited opening paper outcomes locally')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('protocol')
    cli.add_argument('--wait', action='store_true')
    args = cli.parse_args()
    run(args.protocol,args.wait)
