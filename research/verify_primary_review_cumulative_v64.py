"""Require append-only cumulative reviews before running the frozen source audit."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from research.verify_primary_review_v64 import ROOT, audit, digest, read, require, sealed


def preserve_previous(previous, current):
    dates, images = previous['reviewed_dates'], previous['visual_reviews']
    require(current['reviewed_dates'][:len(dates)] == dates, 'Prior review rows changed or removed')
    require(current['visual_reviews'][:len(images)] == images, 'Prior visual reviews changed or removed')


def audit_cumulative(contract_path):
    sealed(contract_path)
    contract = read(contract_path)
    current = read(contract['review'])
    previous_path = current['previous_review_file']
    previous_commit = sealed(previous_path)
    require(contract['sha256'].get(previous_path) == current['previous_review_sha256'] == digest(ROOT/previous_path),
            'Previous review seal mismatch')
    previous = read(previous_path)
    preserve_previous(previous, current)
    require(digest(ROOT/previous['candidate_packet_file']) == previous['candidate_packet_sha256'], 'Previous packet changed')
    audit(contract_path)
    path = ROOT/contract['output']/'verification.json'
    receipt = json.loads(path.read_text())
    receipt.update(previous_review_commit=previous_commit, previous_review_rows_preserved=len(previous['reviewed_dates']),
                   previous_visual_pages_preserved=len(previous['visual_reviews']))
    path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2)+'\n')


if __name__ == '__main__':
    audit_cumulative(sys.argv[1])
