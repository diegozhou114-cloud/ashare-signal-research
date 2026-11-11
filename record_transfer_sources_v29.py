"""Encode the actual eight-page visual review; no account certification."""
from datetime import datetime, timezone
import json
import re

from asr_reference_ingest import ROOT


def record():
    pack = json.loads((ROOT/'data_research/asr_v29/visual_pack_prepared.json').read_text())
    for item in pack:
        item['all_pages_visually_reviewed'] = True
        item['visual_reviewed_pages'] = [p['page'] for p in item['pages']]

    def proof(symbol, page, literal):
        item = next(x for x in pack if x['source']['source_id'] == symbol)
        raw = item['pages'][page-1]['text']
        positions = [i for i, c in enumerate(raw) if not c.isspace()]
        normalized = ''.join(raw[i] for i in positions)
        quote = re.sub(r'\s+', '', literal)
        assert normalized.count(quote) == 1, (symbol, page, literal, normalized.count(quote))
        a = normalized.index(quote)
        start, end = positions[a], positions[a+len(quote)-1]+1
        return dict(source_file=item['source']['file'], source_sha256=item['source']['sha256'],
                    page=page, start=start, end=end, quote=raw[start:end])

    review = dict(phase='v29-reviewed-transfer-research-contracts', reviewed_at=datetime.now(timezone.utc).isoformat(),
        preregistration_commit='f83b202', all8_pages_visually_reviewed=True, event_contracts=[
        dict(symbol='sz002385', ex_date='2013-05-28', capital_transfer_tax_exempt=None,
            capital_transfer_tax_status='SOURCE_SPECIFIC_CAPITAL_ORIGIN_NOT_VERIFIED', proofs=[
            proof('sz002385', 1, '同时，以资本公积金向全体股东每10股转增9.989711股'),
            proof('sz002385', 1, '每10股派1.708241元'), proof('sz002385', 1, '每10股补缴税款0.269721元'),
            proof('sz002385', 2, '本次所转股于2013年5月28日直接记入股东证券账户'),
            proof('sz002385', 2, '按小数点后尾数由大到小排序依次向股东派发1股'),
            proof('sz002385', 2, '本次所送（转）的无限售流通股的起始交易日为2013年5月28日')],
            notes='旧公告税额精度冲突不变，碎股按全市场尾数排序；未认证当期资本公积具体来源，不默认转增免税，不产生PnL。'),
        dict(symbol='sh601599', ex_date='2016-06-08', capital_transfer_tax_exempt=True,
            capital_transfer_tax_status='EXPLICIT_ISSUER_PREMIUM_SOURCE_AND_NO_TAX', proofs=[
            proof('sh601599', 1, '每股派发现金红利：人民币0.1元（含税），每股转增股本：1股'),
            proof('sh601599', 2, '实际税负为20%'),
            proof('sh601599', 2, '持股期限在1个月以上至1年（含1年）的，暂减按50%计入应纳税所得额，实际税负为10%'),
            proof('sh601599', 2, '实际每股派发现金红利人民币0.1元'),
            proof('sh601599', 3, '本次转增的资本公积金的来源为公司历次股本溢价发行收入所形成的资本公积金。公司本次资本公积金转增股本不扣税'),
            proof('sh601599', 3, '新增无限售条件流通股份上市日：2016年6月13日'),
            proof('sh601599', 4, '将所分派股份直接计入股东账户')],
            exact_credit_date_verified=False, new_share_tax_age_certified=False,
            notes='仅将06-13收盘作为研究可用时点，精确到账仍未知；不倒填税龄。第4页表内境内自然人持股940,050,057与有限售合计95,656,348不相容，保留原印数字，不用该行推账户分配。')],
        real_brokerage_reconciliation=False, issuer_terms_complete_new=0, qualified_win_rate=None, network_requests=0)
    for name, value in [('source_review.json', review), ('visual_pack.json', pack)]:
        with (ROOT/'reports_v3/asr_v29'/name).open('x') as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write('\n')
    print('Recorded exact quotes and all8 full-page visual reviews.')


if __name__ == '__main__':
    record()
