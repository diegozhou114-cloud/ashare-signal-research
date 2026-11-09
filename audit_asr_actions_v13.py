"""Independent byte receipts, source dates and frozen account interval reconciliation."""
from datetime import datetime, timezone
from decimal import Decimal
import gzip
import json
import re
import subprocess

import pandas as pd
import pymupdf

from asr_collect_actions_v13 import DATA, PUB, SPEC
from asr_reference_ingest import ROOT, dump, sha
from settlement_bridge_v9 import require_model_qualification


def frozen_assets(spec):
    frozen = dict(spec['inputs_sha256']);frozen.update(spec['frozen_sha256'])
    for version in ['v12']:
        old_spec = json.loads((ROOT/f'research/asr_{version}_evidence.json').read_text())
        for key in ['inputs_sha256','frozen_sha256']:frozen.update(old_spec[key])
        old_audit = json.loads((ROOT/f'reports_v3/asr_{version}/evidence_audit.json').read_text())
        for key in ['source_sha256','evidence_sha256']:frozen.update(old_audit[key])
        action = json.loads((ROOT/f'reports_v3/asr_{version}/action_supplement.json').read_text())
        frozen.update(action['output_sha256'])
    counts = {}
    for version,base in [('v8','data_research/asr_v8/results'),('v11','data_research/asr_v11')]:
        summary = json.loads((ROOT/f'reports_v3/asr_{version}/summary.json').read_text())
        counts[version] = len(summary['all_output_sha256'])
        frozen.update({base+'/'+n:d for n,d in summary['all_output_sha256'].items()})
    old = json.loads((ROOT/'reports_v3/asr_v8/summary.json').read_text())
    frozen['models_v3/bundle.joblib'] = old['frozen_model_sha256']
    frozen.update({f['file']:f['sha256'] for f in old['model_folds']})
    frozen.update(json.loads((ROOT/'reports_v3/asr_v10/summary.json').read_text())['evidence_sha256'])
    for name,digest in frozen.items():
        if sha(ROOT/name) != digest:raise ValueError('Changed frozen asset: '+name)
    return frozen,counts


def audit_sources(spec, review):
    own = json.loads((DATA/'http/manifest.json').read_text())
    old = json.loads((ROOT/'data_research/asr_v12/http/manifest.json').read_text())
    receipts = [(DATA/'http',r) for r in own]+[(ROOT/'data_research/asr_v12/http',r) for r in old]
    if len(own) > spec['collection']['maximum_requests'] or len(list((DATA/'http').glob('*.pdf'))) > spec['collection']['max_documents']:
        raise ValueError('Collection budget exceeded')
    for base,r in receipts:
        if 'file' in r and sha(base/r['file']) != r['sha256']:raise ValueError('Changed HTTP bytes')
    rows = [];pages_checked = 0
    for file,keyword in [('discovery.json','实施'),('rights_discovery.json','配股')]:
        searches = json.loads((DATA/file).read_text())
        expected = [(e['symbol'],e['original_factor_event_date']) for e in spec['missing_events']]
        if [(s['symbol'],s['original_factor_event_date']) for s in searches] != expected:
            raise ValueError('Discovery scope differs')
        for search in searches:
            if not search['ok']:raise ValueError('Unresolved discovery failure')
            start = str((pd.Timestamp(search['end'])-pd.Timedelta(days=spec['collection']['discovery_lookback_calendar_days'])).date())
            if search['start'] != start or search['end'] != search['original_factor_event_date']:
                raise ValueError('Changed discovery clock')
            requests = {}
            for base,r in receipts:
                q = r['query'].get('data',{})
                if (r['ok'] and r['method']=='POST' and r['url']=='https://www.cninfo.com.cn/new/hisAnnouncement/query' and
                        q.get('searchkey')==keyword and q.get('seDate')==search['start']+'~'+search['end'] and
                        q.get('stock','').startswith(search['symbol'][2:]+',')):
                    page = int(q['pageNum']);requests[page] = (base,r)
            found = [];total = None
            for page,(base,r) in sorted(requests.items()):
                value = json.loads((base/r['file']).read_text());pages_checked += 1
                if total is not None and total != value['totalAnnouncement']:raise ValueError('Pagination count conflict')
                total = value['totalAnnouncement'];found += value.get('announcements') or []
            if total is None or set(requests) != set(range(1,max(1,(total+29)//30)+1)) or len(found)!=total:
                raise ValueError('Incomplete discovery pagination')
            observed = {(r['announcement_id'],r['url'],r['published_date']) for r in search['rows']}
            rebuilt = {(str(r['announcementId']),'https://static.cninfo.com.cn/'+r['adjunctUrl'].lstrip('/'),
                pd.Timestamp(r['announcementTime'],unit='ms',tz='UTC').tz_convert('Asia/Shanghai').strftime('%Y-%m-%d')) for r in found}
            if observed != rebuilt or len(observed)!=len(found) or any(r['secCode']!=search['symbol'][2:] for r in found):
                raise ValueError('Discovery issuer/rows differ from receipts')
            rows.extend(search['rows'])
    prior = json.loads((ROOT/'research/asr_v12_reviewed_record_dates.json').read_text())['events']
    directory = {(r['announcement_id'],r['url'],r['published_date'],r['symbol']) for r in rows}
    directory |= {(r['announcement_id'],r['url'],r['announcement_date'],r['symbol']) for r in prior}
    docs = json.loads((DATA/'documents.json').read_text())
    if len({d['announcement_id'] for d in docs}) != len(docs):raise ValueError('Duplicate document id')
    for d in docs:
        if (d['announcement_id'],d['url'],d['published_date'],d['symbol']) not in directory:
            raise ValueError('Document absent from complete issuer directory')
        if d['download_ok'] and (sha(ROOT/d['file']) != d['sha256'] or sha(ROOT/d['text_file']) != d['text_sha256'] or
                not any(r['ok'] and r['url']==d['url'] and r.get('sha256')==d['sha256'] for _,r in receipts)):
            raise ValueError('Document receipt missing/changed')
    sources = {s['announcement_id']:s for s in review['sources']};text = {}
    visuals = {(v['announcement_id'],v['page']):v for v in review['visual_review']}
    for ident,s in sources.items():
        if not any(d['download_ok'] and d['announcement_id']==ident and d['sha256']==s['sha256'] for d in docs):
            raise ValueError('Reviewed source outside collected PDFs')
        with pymupdf.open(ROOT/s['file']) as pdf:text[ident]=[re.sub(r'\s+','',p.get_text()) for p in pdf]
        if s['symbol'][2:] not in ''.join(text[ident]):raise ValueError('Wrong PDF issuer')
        for page in s['reviewed_pages']:
            if sha(ROOT/visuals[(ident,page)]['file']) != visuals[(ident,page)]['sha256']:raise ValueError('Changed visual source')
    quotations = 0
    for e in review['identities']+review['terms']+review['rights_contracts']+[review['correction']]:
        for p in e['proofs']:
            if not p['quote'] or p['quote'] not in ''.join(text[p['announcement_id']][i-1] for i in p['pages']):
                raise ValueError('Quotation not in primary bytes')
            if any((p['announcement_id'],i) not in visuals for i in p['pages']):raise ValueError('Unreviewed quote page')
            quotations += 1
    return dict(http_attempts=len(own),http_failures=sum(not r['ok'] for r in own),
        new_pdf_versions=len(list((DATA/'http').glob('*.pdf'))),discovery_queries=38,query_pages=pages_checked,
        directory_rows=len(rows),documents=len(docs),successful_documents=sum(d['download_ok'] for d in docs),
        nonpdf_documents=sum(not d['download_ok'] and d.get('error')=='Not a PDF' for d in docs),
        reviewed_documents=len(sources),visual_pages=len(visuals),quotations=quotations)


def audit():
    spec = json.loads(SPEC.read_text())
    if subprocess.check_output(['git','show','bddfa1d:research/asr_v13_action_identity.json'],cwd=ROOT)!=SPEC.read_bytes():
        raise ValueError('Changed preregistration')
    preserved,counts = frozen_assets(spec)
    review_path = ROOT/'research/asr_v13_reviewed_actions.json';review = json.loads(review_path.read_text())
    result = json.loads((PUB/'action_identity.json').read_text())
    if result['spec_sha256']!=sha(SPEC) or result['review_sha256']!=sha(review_path):raise ValueError('Changed result evidence')
    for name,digest in result['output_sha256'].items():
        if sha(ROOT/name)!=digest:raise ValueError('Changed v13 output: '+name)
    sources = audit_sources(spec,review)
    raw = json.loads((PUB/'raw_identity_inputs.json').read_text())
    for name,digest in raw.items():
        if sha(ROOT/name)!=digest:raise ValueError('Changed status/factor/calendar input')
    clock = pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date
    manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text())
    checks = pd.read_csv(PUB/'suspension_factor_checks.csv')
    aliases = {};identity_keys = set()
    for e in review['identities']:
        symbol,observed,ex = e['symbol'],e['factor_observed_date'],e['ex_date']
        if (symbol,observed) in aliases:raise ValueError('Repeated original identity')
        aliases[(symbol,observed)] = (symbol,ex);identity_keys.add((symbol,ex))
        r = next(v for v in manifest['results'] if v['symbol']==symbol)
        b = pd.read_parquet(ROOT/'data_research/asr_v8'/r['bars']['file']).sort_values('date')
        b['day'] = b.date.dt.strftime('%Y-%m-%d');idx = b.day.tolist().index(observed)
        previous = b.iloc[idx-1].day
        if not previous < ex <= observed or abs(b.iloc[idx].adjust_factor/b.iloc[idx-1].adjust_factor-1)<=1e-5:
            raise ValueError('Audit: factor interval mismatch')
        values = {}
        for kind in ['status','factors']:
            receipt = next(v for v in r['receipts'] if v['file'].endswith('/'+kind+'.json.gz'))
            value = json.loads(gzip.decompress((ROOT/'data_research/asr_v8'/receipt['file']).read_bytes()))
            values[kind] = pd.DataFrame(value['rows'],columns=value['fields'])
        required = clock[clock.between(previous,observed)].tolist()
        states = values['status'].set_index('date')
        if any(day not in states.index for day in required) or any(states.loc[d,'tradestatus']!='0' for d in required[1:-1]):
            raise ValueError('Audit: missing/traded interior day')
        if any(states.loc[d,'tradestatus']!='1' for d in [previous,observed]):raise ValueError('Audit: status endpoint')
        fs = values['factors'];matches = fs[fs.dividOperateDate.gt(previous)&fs.dividOperateDate.le(observed)]
        if matches.dividOperateDate.tolist()!=[ex]:raise ValueError('Audit: effective factor date mismatch')
        if not e['sources'][0]['published_date']<=e['record_date']<ex:raise ValueError('Audit: primary clock')
        row = checks[checks.symbol.eq(symbol)&checks.factor_observed_date.eq(observed)]
        if len(row)!=1 or row.actual_ex_date.iloc[0]!=ex or row.suspended_sessions.iloc[0]!=len(required)-2:
            raise ValueError('Audit: persisted suspension evidence differs')
    if set(aliases)!={(e['symbol'],e['original_factor_event_date']) for e in spec['missing_events']}:
        raise ValueError('Audit: identity scope differs')
    old = pd.read_csv(ROOT/'data_research/asr_v12/supplemented_event_catalog.csv')
    cat = pd.read_csv(DATA/'canonical_event_catalog.csv')
    expected_keys = {aliases.get(k,k) for k in zip(old.symbol,old.ex_date)}
    if cat.duplicated(['symbol','ex_date']).any() or set(zip(cat.symbol,cat.ex_date))!=expected_keys:
        raise ValueError('Audit: canonical identities differ')
    old_index = old.set_index(['symbol','ex_date']);new_index = cat.set_index(['symbol','ex_date'])
    for key in expected_keys-identity_keys:
        if not old_index.loc[key].equals(new_index.loc[key,old_index.columns]):
            # CSV reread changes only dtype, not frozen values.
            a=old_index.loc[[key]].reset_index();b=new_index.loc[[key],old_index.columns].reset_index()
            pd.testing.assert_frame_equal(a,b,check_dtype=False)
    for e in review['identities']:
        row = new_index.loc[(e['symbol'],e['ex_date'])]
        if row.record_date!=e['record_date'] or not row.identity_primary_verified_v13 or row.action_type_v13!=e['action_type']:
            raise ValueError('Audit: canonical primary identity differs')
        destination=(e['symbol'],e['ex_date'])
        if destination in old_index.index and row.primary_event_verified!=old_index.loc[destination].primary_event_verified:
            raise ValueError('Audit: prior primary flag lost')
    correction=review['correction'];symbol=correction['symbol']
    if ((symbol,correction['superseded_ex_date']) in expected_keys or
            (symbol,correction['effective_ex_date']) not in expected_keys):raise ValueError('Superseded event retained')
    # Independently enumerate per-symbol event windows for every frozen account.
    groups = {s:list(g.itertuples()) for s,g in cat.groupby('symbol')}
    summary = json.loads((ROOT/'reports_v3/asr_v11/summary.json').read_text());expected=set()
    for run in summary['runs']:
        batches=pd.read_csv(ROOT/'data_research/asr_v11'/(run['id']+'__batches.csv'))
        for b in batches.itertuples():
            for e in groups.get(b.symbol,[]):
                if pd.notna(e.record_date):
                    held=b.entry_date<=e.record_date<=spec['evidence_cutoff'] and (pd.isna(b.exit_date) or b.exit_date>e.record_date)
                else:
                    held=b.entry_date<e.ex_date<=spec['evidence_cutoff'] and (pd.isna(b.exit_date) or b.exit_date>=e.ex_date)
                if held:expected.add((run['id'],int(b.batch_id),b.symbol,e.ex_date))
    actual = pd.read_csv(DATA/'holding_event_exposures.csv')
    got=set(actual[['account','batch_id','symbol','ex_date']].itertuples(index=False,name=None))
    if len(actual)!=len(got) or got!=expected:raise ValueError('Independent account entitlement mismatch')
    unique=pd.read_csv(PUB/'event_priority.csv')
    if set(zip(unique.symbol,unique.ex_date))!={(r[2],r[3]) for r in expected} or unique.record_date.isna().any():
        raise ValueError('Observed event priority mismatch')
    for e in review['terms']:
        if any(Decimal(e[k+'_per10'])/10!=Decimal(e[k+'_per_share']) for k in ['cash','bonus','transfer']):
            raise ValueError('Independent per10 conversion mismatch')
        if e['full_action_verified'] or e['account_payment_receipt_verified']:raise ValueError('Terms promoted to settlement')
        if e['symbol']=='sz000861' and (e['cash_per_share'],e['reference_cash_per_share'])!=('0.0165881','0.016574'):
            raise ValueError('Actual and reference cash conflated')
        if e['symbol']=='sz000016' and e['pay_date']!='2020-07-09':raise ValueError('B date used for A share')
        if e['source']['announcement_id']=='62583382' and not e['tax_conflict']:raise ValueError('Unresolved source tax difference hidden')
    if len(review['rights_contracts'])!=3 or any(e['automatic_free_share_creation'] or e['account_subscription_receipt_verified'] or
            e['new_share_listing_date'] is not None for e in review['rights_contracts']):raise ValueError('Unproven rights accounting')
    qualification=dict(complete_event_coverage=False,strict_pit=False,exit_risk_coverage=False,all_action_types_supported=False,historical_fees_verified=False)
    try:require_model_qualification(qualification)
    except ValueError as exc:block=str(exc)
    else:raise AssertionError('Incomplete evidence promoted')
    tests=json.loads((PUB/'test_results.json').read_text())
    if not tests['passed'] or not tests['model_unchanged']:raise ValueError('Regression not passed')
    for name in ['discovery.json','rights_discovery.json','documents.json']:(PUB/name).write_bytes((DATA/name).read_bytes())
    dump(PUB/'http_manifest.json',json.loads((DATA/'http/manifest.json').read_text()))
    value=dict(name='asr',status='PASS_IDENTITY_AND_TERMS_FULL_SETTLEMENT_BLOCKED',audited_at=datetime.now(timezone.utc).isoformat(),
        preregistration_commit='bddfa1d',frozen_assets_preserved=len(preserved),old_account_output_counts=counts,
        frozen_historical_weights=56,production_bundle_unchanged=True,collection=sources,
        independently_reconciled_accounts=len(summary['runs']),audited_exposure_rows=len(got),observed_events=len(unique),
        known_record_dates_in_observed_lower_bound=len(unique),complete_action_coverage=False,
        original_overdue_batches_closed=0,regression_tests=tests['tests_run'],new_market_backtest=False,
        model_retrained=False,qualified_win_rate=None,win_rate_improvement_proven=False,live_trading_approved=False,
        full_model_block_reason=block,jev_review='UNAVAILABLE_NO_MCP_TOOL',
        source_sha256={p:sha(ROOT/p) for p in ['asr_collect_actions_v13.py','asr_actions_v13.py','audit_asr_actions_v13.py','test_actions_v13.py','test_actions_release_v13.py']},
        evidence_sha256={str(p.relative_to(ROOT)):sha(p) for p in [SPEC,review_path,PUB/'action_identity.json',PUB/'test_results.json',
            PUB/'http_manifest.json',PUB/'discovery.json',PUB/'rights_discovery.json',PUB/'documents.json']})
    dump(PUB/'evidence_audit.json',value);print(json.dumps(value,ensure_ascii=False,indent=2));return value


if __name__=='__main__':audit()
