"""Record narrowly scoped historical issuer statements, never account settlement."""
from datetime import datetime, timezone
import copy
from decimal import Decimal
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def load(path):
    return json.loads((ROOT/path).read_text())


def run():
    spec=load('research/asr_v74_local_rights_context.json')
    manifest=load(spec['manifest'])
    contract=load('research/asr_v74_context_audit.json')
    for path,digest in contract['input_sha256'].items():
        assert sha(path)==digest,path
    documents={d['announcement_id']:d for d in manifest['documents']}
    claims=[]

    def claim(identifier,aid,page,start,end):
        document=documents[aid];p=document['pages_manifest'][page-1]
        assert p['selected_for_visual_review'] is True
        text=(ROOT/p['text_file']).read_text()
        left=text.index(start);right=text.index(end,left)+len(end)
        claims.append(dict(claim_id=identifier,announcement_id=aid,page=page,start=left,end=right,
            quote=text[left:right],source_file=document['file'],source_sha256=document['sha256'],
            text_file=p['text_file'],text_sha256=p['text_sha256'],image_file=p['image_file'],image_sha256=p['image_sha256']))

    claim('issuer_report_identity','1202445721',1,'证券代码：','（修订稿）')
    claim('dividend_retrospective_p8','1202445721',8,'公司于 2016 年 4 月 5 日','22.05元/股。')
    claim('dividend_retrospective_p40','1202445721',40,'公司于 2016年 4月 5日','22.05元/股。')
    claim('dividend_retrospective_p120','1202445721',120,'公司于 2016 年 4 月 5 日','22.05元/股。')
    claim('formal_suspension_statement','1202344086',1,'为保证公平信息披露','敬请广大投资者注意投资风险。')
    claim('formal_resume_statement','1202355273',1,'根据《上市公司重大资产重组管理办法》','公司股票自2016年6月6日开市起复牌。')
    claim('merger_issue_price_adjustment','1202445721',221,'（一）发行价格和发行数量的调整','原发行数量：')
    claim('historical_original_contract_price','1202445721',206,'本次发行股份购买资产的定价基准日','股份购买资产的定价不作调整。')
    visual=[]
    for document in manifest['documents']:
        for page in document['pages_manifest']:
            if page['selected_for_visual_review']:
                visual.append(dict(announcement_id=document['announcement_id'],page=page['page'],
                    image_file=page['image_file'],image_sha256=page['image_sha256'],
                    text_file=page['text_file'],text_sha256=page['text_sha256'],
                    visual_reviewed=True,full_selected_page_read=True))
    previous=load('reports_v3/asr_v72/source_review.json')
    events=copy.deepcopy(previous['events'])
    assert len(events)==17
    for event in events:
        event['v74_context_review_state']='NO_NEW_CONTEXT_SOURCE_FOR_CANDIDATE'
        event['v74_exact_candidate_event_newly_verified']=False
    context=dict(symbol='sh600200',original_candidate_target_index=13,
        candidate_catalog_ex_date='2016-06-06',candidate_catalog_record_date=None,
        exact_candidate_match_verified=False,actual_record_date=None,actual_ex_date=None,
        original_implementation_notice_locally_available=False,
        retrospective_cash_per_share=str(Decimal('0.23')/Decimal(10)),
        cash_per_ten_shares='0.23',cash_amount_basis='GROSS_TAX_INCLUDED',
        cash_proofs=['dividend_retrospective_p8','dividend_retrospective_p40','dividend_retrospective_p120'],
        issuer_report_implementation_completed_date='2016-05-27',
        implementation_completed_date_role='RETROSPECTIVE_ISSUER_STATEMENT_NOT_EX_OR_CREDIT_DATE',
        formal_resume_date='2016-06-06',resume_proof='formal_resume_statement',
        date_role_observation='Catalog candidate date is also the formally announced resumption date;actual ex_date remains unknown. Do not resolve catalog event identity from this coincidence.',
        bonus_per_share=None,transfer_per_share=None,cash_pay_date=None,
        share_credit_date=None,new_share_listing_date=None,
        merger_issue_price_before='22.07',merger_issue_price_after='22.05',
        merger_issue_price_proof='merger_issue_price_adjustment',
        merger_prices_are_daily_limit_reference=False,
        signal_date='2016-05-23',quote_date='2016-06-06',
        retrospective_announcement_date='2016-07-02',original_signal_pit_recertified=False,
        statement_can_explain_history_only=True,identity_continuity_verified=False,
        complete_period_rights_verified=False,actual_entitlement_verified=False,
        actual_cash_credit_verified=False,actual_share_credit_verified=False,
        account_replay_eligible=False)
    events[13]['v74_context_review_state']='RETROSPECTIVE_CASH_CONTEXT_WITH_UNRESOLVED_EX_DATE'
    events[13]['v74_context_reference']='historical_context'
    review=dict(phase=spec['phase'],reviewed_at=datetime.now(timezone.utc).isoformat(),
        protocol_sha256=sha('research/asr_v74_local_rights_context.json'),page_manifest_sha256=sha(spec['manifest']),
        previous_source_review_sha256=sha('reports_v3/asr_v72/source_review.json'),
        reviewer='Same Codex agent;all39 selected page images and their complete text inspected',
        extracted_documents=5,text_extraction_pages=392,selected_pages_text_and_visually_reviewed=len(visual),
        unselected_pages_semantically_reviewed=False,visual_pages=visual,claims=claims,events=events,
        historical_context=context,
        source_limitations=[dict(announcement_id='1202326782',pages=31,
            state='EXTRACTED_TEXT_GARBLED_NO_NEGATIVE_CONTENT_INFERENCE',
            cover_visually_reviewed=True,full_document_visually_reviewed=False,
            description='The cover renders legibly but pypdf output is garbled. Zero keyword hits do not establish absence of rights terms. No claims are derived from this document.'),
            dict(state='CONTEXT_SELECTION_ONLY_NOT_FULL_DOCUMENT_SEMANTIC_REVIEW',
            description='All392 pages were extracted,but only39 predetermined pages were visually and semantically reviewed. Full-period rights and exact ex_date remain unresolved.')],
        new_exact_candidate_events_verified=0,new_http_requests=0,new_market_requests=0,
        new_fills=0,new_account_replays=0,qualified_win_rate=None,whole_history_net_metrics=None,status='PAPER_ONLY_BLOCKED')
    with (ROOT/'reports_v3/asr_v74/source_context_review.json').open('x') as handle:
        json.dump(review,handle,ensure_ascii=False,indent=2,allow_nan=False);handle.write('\n')
    print('Recorded8 source quotations;all17 original candidates preserved;no new exact candidate event or settlement')


if __name__=='__main__':
    run()
