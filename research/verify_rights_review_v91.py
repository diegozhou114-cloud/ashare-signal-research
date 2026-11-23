"""Check source bytes and field derivations; classify links without repairing them."""
import csv
from datetime import datetime
from decimal import Decimal
import json
import re

from pypdf import PdfReader

from collect_rights_documents_v91 import ROOT, SPEC, checked_spec, sha, write


def compact(text):
    return re.sub(r"\s", "", text)


def verify(review):
    spec = checked_spec("af393c8")
    pack = json.loads((ROOT / "reports_v3/asr_v91/source_pages.json").read_text())
    assert review["source_pages_sha256"] == sha(ROOT / "reports_v3/asr_v91/source_pages.json")
    assert review["reading_sheets_sha256"] == sha(ROOT / "reports_v3/asr_v91/reading_sheets.json")
    docs = {d["document"]["announcement_id"]: d for d in pack["documents"]}
    assert set(review["full_documents_visually_reviewed"]) == set(docs)
    page_text = {}
    for ident, doc in docs.items():
        assert doc["download_ok"] and sha(ROOT / doc["source_file"]) == doc["source_sha256"]
        texts = [p.extract_text() or "" for p in PdfReader(ROOT / doc["source_file"]).pages]
        assert len(texts) == len(doc["pages"])
        for page, text in zip(doc["pages"], texts):
            assert text == (ROOT / page["text_file"]).read_text()
            assert sha(ROOT / page["text_file"]) == page["text_sha256"]
            assert sha(ROOT / page["image_file"]) == page["image_sha256"]
            page_text[ident, page["page"]] = text
    assert len(page_text) == review["full_pages_reviewed"] == 26
    sheets = json.loads((ROOT / "reports_v3/asr_v91/reading_sheets.json").read_text())
    assert sorted((s["announcement_id"], p) for s in sheets for p in s["pages"]) == sorted(page_text)
    for sheet in sheets:
        assert sha(ROOT / sheet["image_file"]) == sheet["image_sha256"]
    for ref in review["proofs"].values():
        doc = docs[ref["announcement_id"]]
        page = doc["pages"][ref["page"] - 1]
        assert ref["source_sha256"] == doc["source_sha256"]
        assert ref["text_file"] == page["text_file"] and ref["text_sha256"] == page["text_sha256"]
        assert page_text[ref["announcement_id"], ref["page"]][ref["start"]:ref["end"]] == ref["quote"]
        assert ref["quote"]
    expected = {d["announcement_id"]: d for d in spec["documents"]}
    negative = {"bonus_per_share": {"不送红股"},
                "transfer_per_share": {"不进行资本公积转增股本", "不以资本公积金转增股本"}}
    targets = {}
    for event in review["events"]:
        ident = event["primary_document_id"]
        assert event["symbol"] == expected[ident]["symbol"]
        assert event["linked_target_indices"] == expected[ident]["target_indices"]
        assert expected[ident]["symbol"][2:] in page_text[ident, 1]
        # Keep the already reviewed within-document contradiction explicit.
        conflicts = ["gongda_dates", "gongda_conflicting_record"] if ident == "1202299238" else []
        assert event["internal_conflict_proofs"] == conflicts
        assert event["issuer_record_date_unconflicted"] == (not conflicts)
        for key, field in event["fields"].items():
            value, method = field["value"], field["method"]
            refs = [review["proofs"][p] for p in field["proofs"]]
            assert all(r["announcement_id"] == ident for r in refs)
            if value is None:
                assert method == "UNKNOWN_NOT_INFERRED" and not refs
                continue
            assert refs and method != "UNKNOWN_NOT_INFERRED"
            literal = field["source_literal"]
            quotes = [compact(r["quote"]) for r in refs]
            assert any(compact(literal) in q for q in quotes)
            if method == "ANNOUNCED_DATE":
                match = re.fullmatch(r"(\d{4})[年/](\d{1,2})[月/](\d{1,2})日?", literal)
                assert match and key.endswith(("date", "date_announced"))
                assert datetime(*map(int, match.groups())).date().isoformat() == value
            elif method == "PER_SHARE_DIVISION":
                assert key in ("cash_per_share", "bonus_per_share", "transfer_per_share")
                units = field["unit_shares"]
                assert units in ("1", "10")
                prefix = "每股" if units == "1" else "每10股"
                assert any(re.search(prefix + r"[^。；;]*?" + re.escape(literal), q) for q in quotes), (ident, key, "Unit missing from proof")
                assert Decimal(value) == Decimal(literal) / Decimal(units)
            else:
                assert method == "EXPLICIT_NEGATIVE" and key in negative
                assert literal in negative[key] and value == "0"
        components = (event["fields"][k]["value"] for k in
                      ("cash_per_share", "bonus_per_share", "transfer_per_share"))
        assert event["full_component_vector_verified"] == all(v is not None for v in components)
        for flag in ("original_signal_pit_recertified", "identity_continuity_verified", "actual_cash_credit_verified",
                     "actual_share_credit_verified", "new_share_tax_age_verified", "net_simulation_ready",
                     "actual_broker_receipts_required_for_historical_simulation"):
            assert event[flag] is False
        for target in event["linked_target_indices"]:
            assert target not in targets
            targets[target] = event
    assert set(targets) == {4, 7, 8, 11, 12, 13, 14, 15, 16}
    with (ROOT / "reports_v3/asr_v70/local_archive_capability/candidate_event_overlaps.csv").open() as stream:
        candidates = list(csv.DictReader(stream))
    links = []
    for index in [0, 1, 4, 7, 8, 11, 12, 13, 14, 15, 16]:
        candidate = candidates[index]
        row = dict(target_index=index, symbol=candidate["symbol"], candidate_record_date=candidate["record_date"],
                   candidate_ex_date=candidate["ex_date"], primary_document_id=None,
                   announced_record_date=None, announced_ex_date=None, match=False,
                   internal_record_date_conflict=False, state="NO_IMPLEMENTATION_ORIGINAL_IN_THIS_SCOPE")
        if index in targets:
            event = targets[index]
            record, ex = [event["fields"][k]["value"] for k in ("record_date", "ex_date")]
            matched = ex == candidate["ex_date"] and (not candidate["record_date"] or record == candidate["record_date"])
            conflict = bool(event["internal_conflict_proofs"])
            state = ("MAIN_DATES_MATCH_WITH_INTERNAL_RECORD_CONFLICT" if conflict else "DATES_MATCH_NO_RECORDED_INTERNAL_CONFLICT") if matched else "DIFFERENT_DATE_SAME_ISSUER_IMPLEMENTATION"
            row.update(primary_document_id=event["primary_document_id"], announced_record_date=record,
                       announced_ex_date=ex, match=matched, internal_record_date_conflict=conflict, state=state)
        links.append(row)
    return links


if __name__ == "__main__":
    review = json.loads((ROOT / "reports_v3/asr_v91/source_review_corrected.json").read_text())
    links = verify(review)
    with (ROOT / "reports_v3/asr_v91/candidate_links.csv").open("x") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(links[0]))
        writer.writeheader()
        writer.writerows(links)
    summary = dict(status="PASS_V91_SOURCE_BYTES_AND_DERIVATIONS_ONLY",
                   source_review_sha256=sha(ROOT / "reports_v3/asr_v91/source_review_corrected.json"),
                   protocol_sha256=sha(ROOT / SPEC), downloaded_documents=9, reviewed_pages=26,
                   proofs_verified=len(review["proofs"]), main_date_matches=sum(r["match"] for r in links),
                   unconflicted_date_matches=sum(r["match"] and not r["internal_record_date_conflict"] for r in links),
                   same_issuer_different_date=sum(r["state"] == "DIFFERENT_DATE_SAME_ISSUER_IMPLEMENTATION" for r in links),
                   still_without_original=[r["target_index"] for r in links if r["primary_document_id"] is None],
                   new_account_replays=0, new_training_runs=0, qualified_win_rate=None,
                   whole_history_net_metrics=None, model_promoted=False)
    write(ROOT / "reports_v3/asr_v91/verification.json", summary)
    print(json.dumps(summary, ensure_ascii=False))
