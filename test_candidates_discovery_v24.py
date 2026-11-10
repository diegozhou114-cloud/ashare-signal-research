"""Amendment guards use temporary caches and mocked HTTP only."""
import json
from unittest.mock import patch

from asr_candidates_v24 import AmendedCollector
import test_candidates_collection_v24 as base
import asr_collect_candidates_v24 as batch
import asr_candidates_v24 as amended


class AmendedDiscovery(base.CandidateCollection):
    # Inherited tests retain their original, strict collector semantics.
    def setUp(self):
        super().setUp()
        p=patch.object(amended,'ROOT',self.root);p.start();self.patches.append(p)

    def test_identical_raw_rows_have_traceable_alias(self):
        c=AmendedCollector(self.spec);raw=self.row(1,extra={'keep':['all','fields']})
        value=dict(totalAnnouncement=2,announcements=[raw,dict(raw)])
        with patch.object(batch.SESSION,'request',return_value=self.response(body=json.dumps(value).encode())):
            rows,receipts,aliases=c.announcements(self.event(),'org')
        self.assertEqual(len(rows),1);self.assertEqual(len(aliases),1)
        self.assertEqual(aliases[0]['first']['row'],0);self.assertEqual(aliases[0]['alias']['row'],1)
        self.assertEqual(receipts[0]['raw_rows'],2)

    def test_conflicting_unused_raw_field_is_rejected(self):
        c=AmendedCollector(self.spec)
        value=dict(totalAnnouncement=2,announcements=[self.row(1,extra='a'),self.row(1,extra='b')])
        with patch.object(batch.SESSION,'request',return_value=self.response(body=json.dumps(value).encode())),self.assertRaises(ValueError):
            c.announcements(self.event(),'org')

    def test_alias_cannot_hide_missing_page(self):
        self.spec['collection'].update(page_size=2,max_pages_per_query=1);c=AmendedCollector(self.spec)
        value=dict(totalAnnouncement=3,announcements=[self.row(1),self.row(1)])
        with patch.object(batch.SESSION,'request',return_value=self.response(body=json.dumps(value).encode())),self.assertRaises(ValueError):
            c.announcements(self.event(),'org')

    def test_vocabulary_applies_to_both_missing_title_forms(self):
        budget=self.spec['collection'];budget['title_subjects']+=['利润分派','分配实施'];budget['title_actions']+=['进展']
        self.assertTrue(batch.relevant('中国移动：2024年末期利润分派A股实施公告',budget))
        self.assertTrue(batch.relevant('2012年度分配实施公告',budget))
        self.assertTrue(batch.relevant('年度利润分配方案的进展公告',budget))
        self.assertFalse(batch.relevant('关于实施投资计划的进展公告',budget))
