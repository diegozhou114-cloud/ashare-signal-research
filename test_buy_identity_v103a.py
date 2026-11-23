"""The single legal-name exception must not bypass security or document identity."""
from copy import deepcopy
import unittest

from research.rebind_inherited_buy_sources_v103a import linked_identity_proof, read


class IdentityChainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = read('research/asr_v103a_source_binding.json')
        plan = read(cls.spec['plan'])
        cls.row = next(r for r in plan['source_plan'] if r['claim_id'] == cls.spec['identity_supplement']['claim_id'])

    def check(self, supplement, symbol=None):
        return linked_identity_proof(self.row['proofs']['start_evidence'], symbol or self.row['symbol'],
                                     self.row['proofs']['issuer_evidence'], supplement)

    def test_exact_registered_chain(self):
        result = self.check(self.spec['identity_supplement'])
        self.assertIn('2017年4月13日开市起停牌', result['quote'])
        self.assertEqual(result['identity_reference']['announcement_id'], '1203301532')

    def test_wrong_security_rejected(self):
        with self.assertRaises(AssertionError):
            self.check(self.spec['identity_supplement'], 'sz000857')

    def test_different_company_rejected(self):
        changed = deepcopy(self.spec['identity_supplement'])
        changed['exact_legal_company_name'] = '其他股份有限公司'
        with self.assertRaises(AssertionError):
            self.check(changed)

    def test_different_coded_document_rejected(self):
        changed = deepcopy(self.spec['identity_supplement'])
        changed['coded_announcement_id'] = '1203301533'
        with self.assertRaises(AssertionError):
            self.check(changed)


if __name__ == '__main__':
    unittest.main()
