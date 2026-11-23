"""Record the completed, preregistered revised-annual source review only."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v52'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    plan = json.loads((ROOT/'research/asr_v52_source_review_plan.json').read_text())
    for name, digest in plan['input_sha256'].items():
        assert sha(ROOT/name) == digest, name
    docs = {d['announcement_id']: d for d in json.loads((PUB/'documents.json').read_text())}
    prior_path = ROOT/'reports_v3/asr_v51/source_review.json'
    prior = json.loads(prior_path.read_text())['events'][0]

    def ref(ident, page, begin=None, finish=None):
        d = docs[ident]
        raw = d['pages'][page-1]['text']
        start = raw.index(begin) if begin else 0
        end = raw.index(finish, start)+len(finish) if finish else len(raw)
        return dict(announcement_id=ident, page=page, start=start, end=end, quote=raw[start:end],
                    source_file=d['source_file'], source_sha256=d['source_sha256'])

    contexts = []
    for selected in plan['unique_documents']:
        d = docs[selected['announcement_id']]
        contexts.append(dict(announcement_id=d['announcement_id'], title=d['title'],
            source_file=d['source_file'], source_sha256=d['source_sha256'], url=d['url'],
            published_date=d['published_date'], total_pages=len(d['pages']),
            reviewed_pages=selected['review_pages'],
            selected_page_context=[ref(d['announcement_id'], p) for p in selected['review_pages']]))
    annual = [ref('63778960', 24, '公司于 2013 年 5 月 15 日'), ref('63778961', 23)]
    result = dict(phase='v52-revised-annual-source-review-only',
        reviewer='Same agent; selected-page text and contact-image review, not external review',
        collection_plan_commit='12196ac', source_review_plan_commit='b1e0667',
        inherited_source_review=str(prior_path.relative_to(ROOT)), inherited_source_review_sha256=sha(prior_path),
        unique_documents=contexts, pdf_pages=147, selected_text_and_visual_pages=66,
        other_pages_machine_reextracted_not_human_reviewed=81,
        event=dict(symbol='sh600277', distribution_year=2012,
            carried_canonical_fields={k: v['value'] for k, v in prior['fields'].items()},
            literal_dates=deepcopy(prior['literal_dates']),
            annual_plan=dict(approval_date='2013-05-15', implemented_month='2013-06',
                cash_per_share='0.05', bonus_per_share='0', transfer_per_share='0', evidence=annual,
                scope='ANNUAL_PLAN_AND_MONTH_RECAP_ONLY', execution_qualified=False),
            share_change_context=dict(evidence=[ref('63778960', p) for p in [31, 59, 100, 106]],
                note='2013 issuance556300000 is not a dividend transfer; prior2012 transfer631354500 belongs to another event. Blank cells are not explicit event zero certification.'),
            accounting_context=dict(evidence=[ref('63778960', p) for p in [52, 53, 54, 57, 96, 101]],
                note='Annual dividends payable and dividend/interest cash-flow totals do not certify a particular brokerage-account receipt.'),
            signature_context=dict(evidence=[ref('63778960', 124), ref('63778961', 23)],
                annual_signature='2014-04-01', summary_signature='2014-04-02', directory_publication='2014-04-03'),
            exact_record_or_ex_dates_supplied=False, explicit_repair_of_62837657=False,
            primary_dates_verified=False, settlement_qualified=False, actual_broker_payment_proven=False,
            eligible_as_june2013_signal=False),
        all_current_two_selected_documents_available=True,
        prior_unretrieved_revisions_remaining=[d for d in prior_unavailable()
            if d['announcement_id'] not in docs],
        public_revised_annual_lead_closed=True,
        closure_reason='Both exact revisions reviewed in the frozen page scope; annual month recap and plan zeros supply no explicit date-conflict repair. No broader annual search without new exact evidence.',
        global_absence_of_correction_proven=False, date_overlays=[], new_settlement_candidates=[],
        new_replay_run=False, qualified_win_rate=None, whole_history_net_metrics=None)
    raw_path = PUB/'render_manifest.json'
    manifest = deepcopy(json.loads(raw_path.read_text()))
    for row in manifest['pages']+manifest['contacts']:
        assert sha(ROOT/row['file']) == row['sha256']
        row['visually_reviewed'] = True
    manifest.update(visually_reviewed=True, external_review=False,
        reviewer='Same agent; all17 contact sheets inspected; two dividend tables additionally viewed individually',
        source_render_manifest=str(raw_path.relative_to(ROOT)), source_render_manifest_sha256=sha(raw_path),
        selected_pages_reviewed=66, full_pdf_human_review=False)
    for name, value in [('source_review.json', result), ('visual_manifest.json', manifest)]:
        with (PUB/name).open('x') as f:
            json.dump(value, f, ensure_ascii=False, indent=2)
            f.write('\n')
    print('Recorded2 revised PDFs;147 machine-extracted pages;66 selected pages reviewed; no new execution terms')


def prior_unavailable():
    old = json.loads((ROOT/'reports_v3/asr_v51/source_review.json').read_text())
    return [d for d in old['unavailable_documents'] if '修订' in d['title']]


if __name__ == '__main__':
    run()
