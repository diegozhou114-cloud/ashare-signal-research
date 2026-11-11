"""Record the completed issuer review and explicitly scoped statutory tax evidence."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal as D
import json

from bs4 import BeautifulSoup

from collect_primary_repair_v34 import ROOT, PUB, REGISTRATION, AMENDMENT_COMMIT, checked_spec, sha
from prepare_source_repair_v33 import write_new
from record_source_repair_v33 import BANDS, SCOPE
from record_term_review_v26 import evidence

LAW_NAMES = ('mof85', 'mof101', 'sh85', 'sh101')
RATES = dict(zip(BANDS, ['0.2', '0.1', '0']))
BASIS = 'STATUTORY_2015_101_AND_2012_85_NOT_INFERRED_FROM_ROUNDED_SUPPLEMENT'
OTHER_PERIOD = {'1202005502', '1202319352', '1205050868', '1222166229'}
PROPOSALS = {'1202453581', '1202511668', '1216526472', '1216526475', '1223241637'}
NOTES = {
    21: '预案明确不送红股、不现金分红，但尚需股东大会批准；实施仅明示转增。预案零值保留为候选，未作为实施零值认证。回购视同现金分红不是账户分红；预案内部2022/2023会议年份冲突保留。',
    80: '同一附件1200008448本轮重试仍非PDF，不宣称全关联已读。',
    114: '本轮依财税101/85核适用法定税率；v33未知率记录保留在前版。补税公告字面值和精度不改，未推断账户舍入。',
    124: '新发现2017年度现金分红属于2018-06事件，不能填入2018-10转增事件；目标现金仍未知。',
    134: '2025-01的2024三季度实施属于其他事件；2024年度原计划0.56不是实施0.559889/0.55988冲突的更正，目标现金仍未知。',
    188: '本轮依财税101/85核适用法定税率；v33未知率记录保留在前版。补税公告字面值和精度不改，未推断账户舍入。',
    202: '2015年度现金分配属于其他事件。2016半年度预案明确零送股零现金；实施载有批准及方案一致性说明，但本轮未独立核股东大会批准原文。先保留证据链候选，不认证实施零值。预案独董现金分红模板及后续调价公告年份冲突均保留。',
}


def law_body(path):
    soup = BeautifulSoup(path.read_bytes(), 'html.parser')
    body = soup.select_one('.TRS_Editor')
    if body is None:
        raise ValueError('Missing official normative body')
    return body.get_text(' ', strip=True)


def law_records():
    rules = json.loads((ROOT/'research/asr_v20_reviewed_tax.json').read_text())['rules']
    records = []
    for name in LAW_NAMES:
        old = next(r for r in rules if r['name'] == name)
        source = old['source']; assert sha(ROOT/source['file']) == source['sha256']
        text = law_body(ROOT/source['file'])
        # Entire normative body retained: 85's old 5% band must not replace 101's exemption.
        records.append(dict(name=name, source=source, extraction='BeautifulSoup html.parser .TRS_Editor get_text(space,strip=True)',
            text=text, evidence=[dict(start=0,end=len(text),quote=text)], text_reviewed=True))
    return records


def statutory_rates(event, laws):
    """Apply the preregistered rule only to the two pure-cash unrestricted A events."""
    assert event['index'] in [114,188]
    assert event['record_date'] > '2015-09-08'
    fields, tax = event['fields'], event['tax_terms']
    assert tax['investor_scope'] == SCOPE and tax['initial_withholding_rate'] == '0'
    assert D(fields['gross_cash_per_share']['value']) > 0
    assert all(fields[k]['value'] == '0' and fields[k]['method'] == 'EXPLICIT_NEGATIVE'
               for k in ['bonus_per_share','transfer_per_share'])
    assert not event['unresolved_gross_amount_conflict'] and event['all_associated_documents_reviewed']
    issuer = ''.join(q['quote'] for q in tax['evidence'])
    issuer = ''.join(issuer.split())
    assert '无限售流通股的个人' in issuer
    assert ('暂不扣缴个人所得税' in issuer or event['index'] == 114 and '先按每10股派4.084341元' in issuer)
    by_name = {r['name']:r for r in laws}
    assert set(by_name) == set(LAW_NAMES)
    for name in LAW_NAMES:
        law = by_name[name]; assert law['text_reviewed']
        assert sha(ROOT/law['source']['file']) == law['source']['sha256']
        assert law_body(ROOT/law['source']['file']) == law['text']
        assert law['evidence'] == [dict(start=0,end=len(law['text']),quote=law['text'])]
        text = ''.join(law['text'].split())
        if name.endswith('101'):
            for clause in ['个人从公开发行和转让市场取得的上市公司股票','持股期限超过1年的，股息红利所得暂免征收个人所得税',
                           '持股期限在1个月以内（含1个月）的，其股息红利所得全额计入应纳税所得额',
                           '持股期限在1个月以上至1年（含1年）的，暂减按50%计入应纳税所得额',
                           '上述所得统一适用20%的税率计征个人所得税','上市公司暂不扣缴个人所得税',
                           '股权登记日在2015年9月8日之后的','财税〔2012〕85号']:
                assert clause in text, (name,clause)
        else:
            assert '按照先进先出的原则计算持股期限' in text and '每日日终结算后' in text
            assert '上海证券交易所、深圳证券交易所挂牌交易' in text
    return deepcopy(RATES)


def record():
    spec = checked_spec()
    prior = json.loads((ROOT/'reports_v3/asr_v33/source_review.json').read_text())
    docs = json.loads((PUB/'documents.json').read_text())
    laws = law_records(); events = []
    for target in spec['events']:
        e = deepcopy(next(e for e in prior['events'] if e['index'] == target['index']))
        e['prior_source_review'] = target['source_review']
        e['prior_source_review_sha256'] = sha(ROOT/target['source_review'])
        e['v34_review_notes'] = NOTES[e['index']]
        discovered = []
        for d in docs:
            if d['event_index'] != e['index']: continue
            ident = d['announcement_id']
            role = ('UNREADABLE_ASSOCIATED_SOURCE' if not d['source_available'] else
                    'OTHER_PERIOD_NOT_TARGET_ENTITLEMENT' if ident in OTHER_PERIOD else
                    'PROPOSAL_OR_OPINION_NOT_IMPLEMENTATION_CERTIFICATION' if ident in PROPOSALS else
                    'CURRENT_IMPLEMENTATION_REUSED' if ident == e['source_id'] else 'ASSOCIATED_SUPPLEMENT_REUSED')
            discovered.append(dict(announcement_id=ident, role=role, source_available=d['source_available'],
                visual_text_reviewed=True if d['source_available'] else False,
                reused_prior_review=d.get('reused_frozen_pdf',False),
                evidence=[evidence(d,p['page'],p['text']) for p in d.get('pages',[]) ]))
        e['new_discovery_review'] = discovered
        if e['index'] in [114,188]:
            t = e['tax_terms']; t['final_rates'] = statutory_rates(e,laws); t['final_rates_basis'] = BASIS
            t['statutory_law_refs'] = list(LAW_NAMES)
            t['actual_tax_rounding_rule'] = 'UNKNOWN_NOT_INFERRED_FROM_ISSUER_COEFFICIENT_PRECISION'
            unit = t['supplement_announced_units']['unit_shares']
            exact = {b:str(D(e['fields']['gross_cash_per_share']['value'])*unit*D(RATES[b])) for b in BANDS}
            t['statutory_coefficients'] = dict(unit_shares=unit, exact_gross_times_rate=exact,
                announced_minus_statutory={b:str(D(t['supplement_announced_units']['literal_amounts'][b])-D(exact[b]))
                    if t['supplement_announced_units']['literal_amounts'][b] is not None else None for b in BANDS},
                calculation_role='THEORETICAL_COEFFICIENT_NOT_ACTUAL_ACCOUNT_DEBIT')
            e['issuer_terms_complete'] = e['primary_terms_reviewed'] = True
        events.append(e)
    write_new(PUB/'source_review.json',dict(phase=spec['phase'],registration_commit=REGISTRATION,
        pagination_amendment_commit=AMENDMENT_COMMIT,reviewed_at=datetime.now(timezone.utc).isoformat(),
        reviewer='Codex full-page text and visual review; not external review',events=events,laws=laws,
        new_visual_pack_sha256=sha(PUB/'new_visual_pack.json'),new_reading_sheets_sha256=sha(PUB/'new_reading_sheets.json'),
        new_readable_pdfs_reviewed=9,new_readable_pages_reviewed=29,new_reading_sheets_reviewed=11,
        reused_issuer_pdfs=8,all_available_source_documents_reviewed=True,all_associated_sources_available=False,
        proposals_certify_actual_zero=False,new_market_backtest=False,new_pnl_computed=False,qualified_win_rate=None))
    print(dict(events=len(events),new_statutory_band_sets=2,new_ratio_certifications=0))


if __name__ == '__main__':
    record()
