"""Record five-page source review and independently rederive the small new fact set."""
import csv
from datetime import datetime
from decimal import Decimal
import json
from pathlib import Path
import re
import sys

from pypdf import PdfReader

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from asr_rights_discovery_v92 import ROOT, SPEC, cached_directory, checked_spec, now, parse_page, selected, sha, unique_rows, write


def main():
    spec = checked_spec("5919052")
    data = ROOT / spec["output_directory"]
    directory = json.loads((data / "missing_window_directory.json").read_text())
    summary = json.loads((data / "summary.json").read_text())
    rows, total = [], None
    for page, receipt in enumerate(directory["receipts"], 1):
        response = receipt["response"]
        source = ROOT / receipt["folder"] / response["file"]
        assert sha(source) == response["sha256"] and receipt["successful"]
        total, items = parse_page(json.loads(source.read_bytes()), spec["live_query"], page, total)
        rows.extend(items)
    normalized, duplicates = unique_rows(rows)
    assert directory["complete"] and len(rows) == total == 55
    assert normalized == directory["unique_rows"] and duplicates == directory["duplicate_ids"]
    chosen = [r["announcement_id"] for r in normalized if selected(r["title"]) and r["url"].lower().endswith(".pdf")][:8]
    assert chosen == directory["selected_pdf_ids"] == [r["document"]["announcement_id"] for r in summary["pdf_results"]]
    cached = cached_directory(spec)
    assert cached == json.loads((data / "gongda_cached_directory_verified.json").read_text())
    pack = json.loads((ROOT / "reports_v3/asr_v92/source_pages.json").read_text())
    assert pack["source_summary_sha256"] == sha(data / "summary.json")
    texts, docs = {}, {}
    for doc in pack["documents"]:
        ident = doc["document"]["announcement_id"]
        assert doc["download_ok"] and sha(ROOT / doc["source_file"]) == doc["source_sha256"]
        pages = [p.extract_text() or "" for p in PdfReader(ROOT / doc["source_file"]).pages]
        assert len(pages) == len(doc["pages"])
        for page, text in zip(doc["pages"], pages):
            assert (ROOT / page["text_file"]).read_text() == text
            assert sha(ROOT / page["text_file"]) == page["text_sha256"]
            assert sha(ROOT / page["image_file"]) == page["image_sha256"]
            texts[ident, page["page"]] = text
        docs[ident] = doc
    assert len(texts) == pack["total_pages"] == 5
    proofs = {}

    def proof(key, ident, page, quote):
        text = texts[ident, page]
        positions = [n for n, char in enumerate(text) if not char.isspace()]
        compact = "".join(text[n] for n in positions)
        needle = re.sub(r"\s", "", quote)
        start = compact.index(needle)
        a, b = positions[start], positions[start + len(needle) - 1] + 1
        original_page = docs[ident]["pages"][page - 1]
        proofs[key] = dict(announcement_id=ident, page=page, start=a, end=b, quote=text[a:b],
                           source_sha256=docs[ident]["source_sha256"], text_file=original_page["text_file"],
                           text_sha256=original_page["text_sha256"])
        return key

    dates = proof("dates", "1200058443", 1, "股权登记日2014年7月23日●除权（除息）日：2014年7月24日●现金红利发放日现金红利发放日2014年7月24日")
    proof("repeated_dates", "1200058443", 3, "股权登记日2014年7月23日(二)除权（除息）日：2014年7月24日(三)现金红利发放日现金红利发放日2014年7月24日")
    terms = proof("terms", "1200058443", 2, "向全体股东每10股派发现金红利0.4元（含税），送0股,转增0股,扣税后每10股派发现金红利0.38元")
    proof("cash_table", "1200058443", 1, "每股现金红利（扣税前）0.04每股现金红利（扣税后）0.038")
    proof("holding_tax", "1200058443", 2, "持股期限在1个月以内（含1个月）的，其股息红利所得全额计入应纳税所得额，实际税负为20%")
    proof("qfii_placeholder", "1200058443", 2, "税后每股实际派发现金股息XX元人民币")
    proof("payment_method", "1200058443", 3, "未办理指定交易的股东红利暂由中国证券登记结算公司上海分公司保管，待办理指定交易后再进行派发。")
    proof("unrelated_correction", "1200144548", 1, "广告收入毛利率比上年增减情况”更正为“减少9.16个百分点”")

    # Re-extract normalized dates and amounts from the reviewed proof spans.
    date_text = re.sub(r"\s", "", proofs[dates]["quote"])
    actual_dates = [datetime(*map(int, m)).date().isoformat() for m in
                    re.findall(r"(\d{4})年(\d{1,2})月(\d{1,2})日", date_text)]
    assert actual_dates == ["2014-07-23", "2014-07-24", "2014-07-24"]
    term_text = re.sub(r"\s", "", proofs[terms]["quote"])
    values = re.search(r"每(\d+)股派发现金红利([\d.]+)元（含税），送(\d+)股,转增(\d+)股,扣税后每(\d+)股派发现金红利([\d.]+)元", term_text).groups()
    gross = str(Decimal(values[1]) / Decimal(values[0]))
    bonus, transfer = str(Decimal(values[2]) / Decimal(values[0])), str(Decimal(values[3]) / Decimal(values[0]))
    net_table = str(Decimal(values[5]) / Decimal(values[4]))
    assert (gross, bonus, transfer, net_table) == ("0.04", "0", "0", "0.038")
    table = re.sub(r"\s", "", proofs["cash_table"]["quote"])
    assert re.search(r"（扣税前）([\d.]+)", table).group(1) == gross
    assert re.search(r"（扣税后）([\d.]+)", table).group(1) == net_table
    repeated = re.sub(r"\s", "", proofs["repeated_dates"]["quote"])
    assert [datetime(*map(int, m)).date().isoformat() for m in re.findall(r"(\d{4})年(\d{1,2})月(\d{1,2})日", repeated)] == actual_dates
    with (ROOT / "reports_v3/asr_v70/local_archive_capability/candidate_event_overlaps.csv").open() as stream:
        candidates = list(csv.DictReader(stream))
    links = []
    for index in [0, 1]:
        row = candidates[index]
        matched = row["ex_date"] == actual_dates[1] and (not row["record_date"] or row["record_date"] == actual_dates[0])
        links.append(dict(target_index=index, symbol=row["symbol"], candidate_record_date=row["record_date"],
                          candidate_ex_date=row["ex_date"], announced_record_date=actual_dates[0], announced_ex_date=actual_dates[1],
                          dates_match=matched, status="DATES_MATCH_WITH_COMPLETE_EXPLICIT_COMPONENTS" if matched else "DIFFERENT_DATE_SAME_ISSUER_IMPLEMENTATION"))
    assert [r["target_index"] for r in links if r["dates_match"]] == [0]
    review = dict(phase="v92-source-review-and-directory-replay", reviewed_at=now(),
                  source_pages_sha256=sha(ROOT / "reports_v3/asr_v92/source_pages.json"),
                  source_directory_sha256=sha(data / "missing_window_directory.json"),
                  documents_text_and_visually_reviewed=list(docs), full_pages_reviewed=5, proofs=proofs,
                  primary_event=dict(symbol="sh600637", announced_name="百视通", document_id="1200058443",
                     record_date=actual_dates[0], ex_date=actual_dates[1], cash_pay_date_announced=actual_dates[2],
                     gross_cash_per_share=gross, bonus_per_share=bonus, transfer_per_share=transfer,
                     net_cash_table_per_share=net_table, qfii_net_cash_per_share=None,
                     new_share_credit_date=None, new_share_listing_date=None,
                     full_component_vector_verified=True, actual_cash_credit_verified=False,
                     original_signal_pit_recertified=False, identity_continuity_verified=False, net_simulation_ready=False),
                  links=links, unrelated_correction_document_id="1200144548",
                  gongda_cached_directory_rows=45, gongda_corrected_entitlement_notice_certified=False,
                  gongda_internal_record_conflict_resolved=False,
                  anomalies=["Implementationp2QFIIcashamountisXX;notfilledusingotherinvestorclasses", "Posttax table is an announced amount, not proof of a specific investor's final tax or payment"],
                  discovery_limit="Complete55-row missing window has one implementation title and one unrelated correction title; unread other documents and dates outside this window are not certified absent",
                  new_http_requests=4, new_training_runs=0, new_account_replays=0,
                  qualified_win_rate=None, whole_history_net_metrics=None, model_promoted=False)
    write(ROOT / "reports_v3/asr_v92/source_review.json", review)
    verification = dict(status="PASS_V92_DIRECTORY_BYTES_AND_FIVE_PAGE_FIELD_DERIVATIONS",
                         source_review_sha256=sha(ROOT / "reports_v3/asr_v92/source_review.json"),
                         directory_complete=True, new_directory_rows=55, cached_gongda_rows_reverified=45,
                         source_pdf_documents_verified=2, source_pages_verified=5, literal_proofs_verified=len(proofs),
                         new_unconflicted_candidate_date_matches=[0], preserved_candidate_mismatch=[1],
                         gongda_conflict_resolved=False, model_promoted=False, qualified_win_rate=None)
    write(ROOT / "reports_v3/asr_v92/verification.json", verification)
    print(json.dumps(verification, ensure_ascii=False))


if __name__ == "__main__":
    main()
