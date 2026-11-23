"""Retain the failed v124 fixtures; rerun with corrected exchange-local dates."""
import json
from unittest.mock import patch

import test_suspension_adapter_v124 as base
import asr_four_model_forward_v125 as capture
import asr_four_model_gate_v125 as gate
import asr_signal_audit_v125 as auditor
import asr_suspension_policy_v125 as policy


class SuspensionAdapterTests(base.SuspensionAdapterTests):
    def setUp(self):
        for name, value in [('capture', capture), ('gate', gate), ('auditor', auditor), ('policy', policy)]:
            binding = patch.object(base, name, value); binding.start(); self.addCleanup(binding.stop)
        super().setUp()

    def test_midnight_local_publication_cannot_be_relabelled_as_previous_utc_day(self):
        self.assertEqual(self.required(), {'sh600185':['2026-11-11']})
        self.row['published_date'] = '2026-11-18'
        with self.assertRaisesRegex(ValueError, 'original HTTP bytes'): self.required()

    def test_catalog_original_cannot_be_omitted_from_both_bound_maps(self):
        self.save()
        name = 'catalog/catalog.json'
        del self.receipt['output_sha256'][name]
        self.review['input_sha256']['catalog_collection.json'] = self.write('catalog_collection.json', self.receipt)
        del self.review['input_sha256'][name]
        self.write('review.json', self.review)
        with patch.object(self, 'save'), self.assertRaisesRegex(ValueError, 'Unbound primary catalog'):
            self.required()
