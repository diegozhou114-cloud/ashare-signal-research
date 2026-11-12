"""Freeze targeted supplementary evidence separately from initial issuer review."""
from datetime import datetime, timezone
import json

from pypdf import PdfReader

from asr_inputs_v35 import write_new
from asr_reference_ingest import ROOT, sha

PUB = ROOT/'reports_v3/asr_v37/supplement'


def record():
    docs = json.loads((PUB/'documents.json').read_text())
    docs.append(json.loads((PUB/'annual_extension.json').read_text()))
    lookup = {d['announcement_id']: d for d in docs}
    policy = ROOT/'data_research/asr_v20/http/csdc2012_other__6ed1598a2bf5.pdf'
    lookup['csdc2012'] = dict(source_file=str(policy.relative_to(ROOT)), source_sha256=sha(policy),
        pages=[dict(text=p.extract_text() or '') for p in PdfReader(policy).pages])

    def cite(ident, page, quote):
        d = lookup[ident]
        raw = d['pages'][page-1]['text']
        positions = [i for i, c in enumerate(raw) if not c.isspace()]
        normalized, needle = ''.join(raw[i] for i in positions), ''.join(quote.split())
        assert normalized.count(needle) == 1, (ident, page, needle)
        offset = normalized.index(needle)
        start, end = positions[offset], positions[offset+len(needle)-1]+1
        return dict(announcement_id=ident, source_file=d['source_file'], source_sha256=d['source_sha256'],
                    page=page, start=start, end=end, quote=raw[start:end])

    refs = dict(
        yongtai_explicit_plan_zeros=cite('62197114', 25, '2012年03.000530,267,859.00987,883,019.0653.68'),
        yongtai_approved_no_amendments=cite('62305294', 1, '本次会议无否决或修改提案的情况；'),
        yongtai_annual_adopted=cite('62305294', 2, '《2012年年度报告及摘要》'),
        yongtai_approved_transfer_zero=cite('62305294', 2, '2012年资本公积金不转增股本'),
        shenjian_nominal=cite('62163074', 28, '每股面值1.00元'),
        shenjian_capital_composition=cite('62163074', 102, '资本溢价（股本溢价）224,418,857.95224,418,857.95'),
        daily_net=cite('csdc2012', 2, '证券账户取得或转让的股份数为每日日终结算后的净增（减）股份数。'),
        fifo=cite('csdc2012', 1, '中国结算按照“先进先出”的原则计算投资者持股期限。'),
        effective=cite('csdc2012', 3, '本通知自2013年1月1日起施行。'))
    visual = json.loads((PUB/'visual_manifest.json').read_text())
    for r in visual:
        assert sha(ROOT/r['file']) == r['sha256'] and sha(ROOT/r['source_file']) == r['source_sha256']
    write_new(PUB/'source_review.json', dict(phase='v37-targeted-settlement-review',
        reviewed_at=datetime.now(timezone.utc).isoformat(), references=refs,
        yongtai=dict(symbol='sh600157', ex_date='2013-04-15', bonus_per_share='0', transfer_per_share='0',
            provenance='Same-year explicit annual plan row plus unamended shareholder adoption, then matching implementation62334960; proposal alone never suffices',
            initial_net_cash_per_share='0.285', final_rates=['0.20', '0.10', '0.05']),
        shenjian=dict(symbol='sz002361', ex_date='2013-04-16', nominal_value_cny='1.00',
            annual_capital_is_share_premium_only=True, specific_transfer_source_certified=False,
            new_share_tax_age_certified=False,
            supported_route='Literal issuer initial net and per-old-share supplements; no component tax-base inference',
            required_replay_scope='Whole-position liquidation while original lot is unequivocally SHORT. New shares get no assumed tax age; another record while held is unsupported.'),
        document_scope=[dict(announcement_id=d['announcement_id'], pages_extracted=len(d['pages']),
            visual_pages=[v['page'] for v in visual if v['id'] == d['announcement_id']],
            all_pages_visually_reviewed=False) for d in docs],
        supplementary_visual_pages_reviewed=len(visual), visual_manifest_sha256=sha(PUB/'visual_manifest.json'),
        rule_scope='2012 rule supplies general daily-net/FIFO, not a specific new-share-age certification',
        actual_broker_receipts_verified=False, qualified_win_rate=None, new_pnl_computed=False))


if __name__ == '__main__':
    record()
