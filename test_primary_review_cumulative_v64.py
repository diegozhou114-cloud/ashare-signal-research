import copy
import unittest

from research.verify_primary_review_cumulative_v64 import preserve_previous


class AppendOnlyTests(unittest.TestCase):
    def setUp(self):
        self.previous = dict(reviewed_dates=[dict(symbol='sz000661', claims=[dict(quote='exact evidence')])],
                             visual_reviews=[dict(page=1, visual_sha256='original')])
        self.current = copy.deepcopy(self.previous)
        self.current['reviewed_dates'].append(dict(symbol='sz002517', claims=[]))
        self.current['visual_reviews'].append(dict(page=2, visual_sha256='next'))

    def test_append_preserves_sealed_prefix(self):
        preserve_previous(self.previous, self.current)

    def test_cannot_drop_old_claim_to_publish_new_results(self):
        self.current['reviewed_dates'][0]['claims'] = []
        with self.assertRaisesRegex(ValueError, 'Prior review rows'):
            preserve_previous(self.previous, self.current)

    def test_cannot_rewrite_prior_quote(self):
        self.current['reviewed_dates'][0]['claims'][0]['quote'] = 'rewritten evidence'
        with self.assertRaisesRegex(ValueError, 'Prior review rows'):
            preserve_previous(self.previous, self.current)

    def test_cannot_remove_old_reviewed_page(self):
        self.current['visual_reviews'].pop(0)
        with self.assertRaisesRegex(ValueError, 'Prior visual reviews'):
            preserve_previous(self.previous, self.current)


if __name__ == '__main__':
    unittest.main()
