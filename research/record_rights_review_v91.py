"""Record the completed full-page review; never rewrite supplier candidates."""
from datetime import datetime, timezone
from decimal import Decimal
import json
import re

from collect_rights_documents_v91 import ROOT, sha, write


pack = json.loads((ROOT / "reports_v3/asr_v91/source_pages.json").read_text())
documents = {d["document"]["announcement_id"]: d for d in pack["documents"]}
proofs = {}


def proof(key, ident, page, excerpt):
    source = documents[ident]["pages"][page - 1]
    text = (ROOT / source["text_file"]).read_text()
    positions = [n for n, char in enumerate(text) if not char.isspace()]
    compact = "".join(text[n] for n in positions)
    needle = re.sub(r"\s", "", excerpt)
    start = compact.index(needle)
    a, b = positions[start], positions[start + len(needle) - 1] + 1
    proofs[key] = dict(announcement_id=ident, page=page, text_file=source["text_file"],
                       text_sha256=source["text_sha256"], start=a, end=b, quote=text[a:b],
                       source_sha256=documents[ident]["source_sha256"])
    return key


def fact(value, method, refs, literal=None, unit_shares=None):
    return dict(value=value, method=method, proofs=refs, source_literal=literal, unit_shares=unit_shares)


def date(value, ref, literal):
    return fact(value, "ANNOUNCED_DATE", [ref], literal)


def number(literal, units, ref):
    return fact(str(Decimal(literal) / Decimal(units)), "PER_SHARE_DIVISION", [ref], literal, units)


def zero(ref, phrase):
    return fact("0", "EXPLICIT_NEGATIVE", [ref], phrase)


def event(ident, fields, notes, tax_refs=(), conflict_refs=()):
    keys = ["record_date", "ex_date", "cash_per_share", "bonus_per_share", "transfer_per_share",
            "cash_pay_date_announced", "share_credit_date_announced", "first_trading_date_announced"]
    defaults = {key: fact(None, "UNKNOWN_NOT_INFERRED", []) for key in keys}
    defaults.update(fields)
    doc = documents[ident]
    return dict(primary_document_id=ident, symbol=doc["document"]["symbol"],
                linked_target_indices=doc["document"]["target_indices"], fields=defaults,
                tax_text_proofs=list(tax_refs), internal_conflict_proofs=list(conflict_refs), notes=notes,
                full_component_vector_verified=all(defaults[k]["value"] is not None for k in
                                                   ("cash_per_share", "bonus_per_share", "transfer_per_share")),
                issuer_record_date_unconflicted=not conflict_refs,
                original_signal_pit_recertified=False, identity_continuity_verified=False,
                actual_cash_credit_verified=False, actual_share_credit_verified=False,
                new_share_tax_age_verified=False, net_simulation_ready=False,
                actual_broker_receipts_required_for_historical_simulation=False)


def record():
    events = []
    p = proof("huihuang_terms", "1200313308", 1, "以资本公积金向全体股东每10股转增7股")
    d = proof("huihuang_dates", "1200313308", 1, "1、本次权益分派股权登记日：2014年10月27日2、除权除息日：2014年10月28日3、新增股份上市日：2014年10月28日")
    r = proof("huihuang_rounding", "1200313308", 1, "本次所转增股份将于2014年10月28日直接记入股东证券账户。在转股过程中产生的不足1股的部分，按小数点后尾数由大到小排序依次向股东派发1股（若尾数相同时则在尾数相同者中由系统随机排序派发），直至实际转股总数与本次转股总数一致。")
    events.append(event("1200313308", dict(record_date=date("2014-10-27", d, "2014年10月27日"), ex_date=date("2014-10-28", d, "2014年10月28日"), transfer_per_share=number("7", "10", p), share_credit_date_announced=date("2014-10-28", r, "2014年10月28日"), first_trading_date_announced=date("2014-10-28", d, "2014年10月28日")), ["Supplier candidate2014-10-30 differs from announced ex-date2014-10-28; no automatic substitution.", "Cash and bonus zeros not certified from omission. Fractional allocation uses ordered residuals and random ties; exact account allocation unknown."]))

    p = proof("zhouji_terms", "1201213313", 1, "每10股转增3股，即每股转增0.3股")
    d = proof("zhouji_dates", "1201213313", 1, "股权登记日：2015年7月3日除权日：2015年7月6日新增无限售条件流通股份上市日：2015年7月7日")
    t = proof("zhouji_tax", "1201213313", 1, "本次方案系以股本溢价形成的资本公积金转增股本，不需要扣税。")
    proof("zhouji_undated_credit", "1201213313", 2, "按照每10股转增3股的转增比例自动记入股东账户。")
    events.append(event("1201213313", dict(record_date=date("2015-07-03", d, "2015年7月3日"), ex_date=date("2015-07-06", d, "2015年7月6日"), transfer_per_share=number("3", "10", p), first_trading_date_announced=date("2015-07-07", d, "2015年7月7日")), ["Listing day is not a dated share-credit statement; credit date and rounding are unknown.", "Cash and bonus zeros not inferred from the capital-transfer-only description."], [t]))

    p = proof("jiaoda_cash", "1201407160", 1, "即每股派发现金红利0.15元（含税）")
    z = proof("jiaoda_no_transfer", "1201407160", 1, "2014年度不进行资本公积转增股本。")
    d = proof("jiaoda_dates", "1201407160", 2, "1、股权登记日：2015年8月13日2、除权除息日、现金红利发放日：2015年8月14日")
    t = proof("jiaoda_tax", "1201407160", 2, "先按5％税率代扣个人所得税，税后每股派发现金红利0.1425元。")
    proof("jiaoda_tax_supplement", "1201407160", 2, "股东转让股票时，中登上海分公司根据其持股期限计算实际应纳税额，超过已扣缴税款的部分")
    proof("jiaoda_signature", "1201407160", 3, "二〇一五年八月十日")
    events.append(event("1201407160", dict(record_date=date("2015-08-13", d, "2015年8月13日"), ex_date=date("2015-08-14", d, "2015年8月14日"), cash_per_share=number("0.15", "1", p), transfer_per_share=zero(z, "不进行资本公积转增股本"), cash_pay_date_announced=date("2015-08-14", d, "2015年8月14日")), ["Candidate2016-01-21 is not this announced2015-08-14 ex-date.", "Directory published date2015-08-08 precedes PDF signature2015-08-10. Publication/PIT clock unresolved; preserve both.", "Bonus zero not inferred. Initial withholding is not final account tax."], [t, "jiaoda_tax_supplement"]))

    p = proof("gongda_cash", "1202299238", 1, "向全体股东每10股派0.110000元人民币现金")
    d = proof("gongda_dates", "1202299238", 1, "本次权益分派股权登记日为：2016年5月12日，除权除息日为：2016年5月13日。")
    pay = proof("gongda_pay", "1202299238", 1, "本公司此次委托中国结算深圳分公司代派的现金红利将于2016年5月13日通过股东托管证券公司（或其他托管机构）直接划入其资金账户。")
    c = proof("gongda_conflicting_record", "1202299238", 2, "申请日:2016年4月28日至登记日:2016年5月15日")
    t = proof("gongda_tax", "1202299238", 1, "根据先进先出的原则，以投资者证券账户为单位计算持股期限，持股1个月（含1个月）以内，每10股补缴税款0.022000元")
    events.append(event("1202299238", dict(record_date=date("2016-05-12", d, "2016年5月12日"), ex_date=date("2016-05-13", d, "2016年5月13日"), cash_per_share=number("0.110000", "10", p), cash_pay_date_announced=date("2016-05-13", pay, "2016年5月13日")), ["Page1 repeatedly states record2016-05-12; page2 application text also labels2016-05-15 as record day. Do not decide which is a typo.", "Target11 matches the main date section but remains internally conflicted. Target12 candidate2016-05-20 is a different date.", "Bonus and transfer zeros not inferred."], [t], [d, c]))

    p = proof("wuzhong_cash", "1202331089", 1, "每股分配比例：发放现金人民币0.023元(含税)")
    d = proof("wuzhong_dates", "1202331089", 1, "股权登记日：2016年5月26日；●除息日：2016年5月27日；●现金红利发放日：2016年5月27日。")
    t = proof("wuzhong_tax", "1202331089", 2, "持股期限超过1年的，股息红利所得暂免征收个人所得税。")
    proof("wuzhong_followup", "1202344085", 2, "公司本次利润分配的股权登记日为2016年5月26日，除息日为2016年5月27日，现金红利发放日为2016年5月27日，上述利润分配方案已于2016年5月27日实施完毕。")
    events.append(event("1202331089", dict(record_date=date("2016-05-26", d, "2016年5月26日"), ex_date=date("2016-05-27", d, "2016年5月27日"), cash_per_share=number("0.023", "1", p), cash_pay_date_announced=date("2016-05-27", d, "2016年5月27日")), ["Candidate2016-06-06 is not the announced2016-05-27 ex-date. Previously reviewed suspension context does not move the entitlement date.", "Followup1202344085p2 independently repeats these dates and issuer-level implementation completion, not account-specific credit.", "Bonus and transfer zeros not inferred."], [t]))

    p = proof("guangda_cash", "1202456323", 1, "每股派发现金红利人民币0.19元（税前）")
    d = proof("guangda_dates", "1202456323", 1, "股权登记日：2016年7月12日●除息日：2016年7月13日●现金红利发放日：2016年7月13日")
    t = proof("guangda_tax", "1202456323", 2, "持股期限在1年以内（含1年）的，本行在派发现金红利时，暂不扣缴所得税，每股实际派发现金红利人民币0.19元")
    events.append(event("1202456323", dict(record_date=date("2016-07-12", d, "2016年7月12日"), ex_date=date("2016-07-13", d, "2016年7月13日"), cash_per_share=number("0.19", "1", p), cash_pay_date_announced=date("2016-07-13", d, "2016年7月13日")), ["A-share event only; H-share notice not substituted. Bonus and transfer zeros not inferred."], [t]))

    p = proof("kelin_cash", "1203485638", 1, "向全体股东每10股派发现金红利0.08元（含税）")
    z = proof("kelin_no_shares", "1203485638", 1, "不送红股，不以资本公积金转增股本。")
    d = proof("kelin_dates", "1203485638", 2, "本次权益分派股权登记日为：2017年5月12日，除权除息日为：2017年5月15日。")
    pay = proof("kelin_pay", "1203485638", 2, "本公司此次委托中国结算深圳分公司代派的现金红利将于2017年5月15日通过股东托管证券公司（或其他托管机构）直接划入其资金账户。")
    t = proof("kelin_tax", "1203485638", 2, "持股1个月（含1个月）以内，每10股补缴税款0.016元")
    events.append(event("1203485638", dict(record_date=date("2017-05-12", d, "2017年5月12日"), ex_date=date("2017-05-15", d, "2017年5月15日"), cash_per_share=number("0.08", "10", p), bonus_per_share=zero(z, "不送红股"), transfer_per_share=zero(z, "不以资本公积金转增股本"), cash_pay_date_announced=date("2017-05-15", pay, "2017年5月15日")), ["Candidate2017-07-11 is not this2017-05-15 ex-date. Explicit zero bonus/transfer do not repair the date mismatch."], [t]))

    p = proof("cable_cash", "1203594910", 1, "A股每股现金红利0.10元（含税）")
    d = proof("cable_dates", "1203594910", 1, "股份类别股权登记日最后交易日除权（息）日现金红利发放日Ａ股2017/6/12－2017/6/132017/6/13")
    t = proof("cable_tax", "1203594910", 2, "持股期限是指个人从公开发行和转让市场取得上市公司股票之日至转让交割该股票之日前一日的持有时间")
    events.append(event("1203594910", dict(record_date=date("2017-06-12", d, "2017/6/12"), ex_date=date("2017-06-13", d, "2017/6/13"), cash_per_share=number("0.10", "1", p), cash_pay_date_announced=date("2017-06-13", d, "2017/6/13")), ["Date table columns visually checked. Bonus and transfer zeros not inferred."], [t]))

    review = dict(phase="v91-full-public-originals-source-review", reviewed_at=datetime.now(timezone.utc).isoformat(),
                  source_pages_sha256=sha(ROOT / "reports_v3/asr_v91/source_pages.json"),
                  reading_sheets_sha256=sha(ROOT / "reports_v3/asr_v91/reading_sheets.json"),
                  full_documents_visually_reviewed=list(documents), full_pages_reviewed=26,
                  proofs=proofs, events=events, document_not_separate_entitlement=["1202344085"],
                  unacquired_target_indices=[0, 1], new_http_requests=9, new_model_runs=0,
                  new_account_replays=0, qualified_win_rate=None, whole_history_net_metrics=None,
                  completeness_limit="Exact-date match only relates an announced event to a candidate; no historical identity/PIT, executable price or simulated account assumptions are certified here.")
    review["earlier_unverified_review_file"] = "reports_v3/asr_v91/source_review.json"
    review["earlier_unverified_review_sha256"] = sha(ROOT / review["earlier_unverified_review_file"])
    review["correction"] = "Extend wuzhong_cash quotation to include its per-share unit heading; event values unchanged. Earlier failed audit retained."
    write(ROOT / "reports_v3/asr_v91/source_review_corrected.json", review)
    print({"events": len(events), "proofs": len(proofs), "full_pages_reviewed": 26})


if __name__ == "__main__":
    record()
