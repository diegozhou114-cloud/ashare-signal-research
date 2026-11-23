import unittest
import asr_raw_status_v63 as s


class RawStatusTests(unittest.TestCase):
    def fixture(self):
        return dict(source='baostock_historical_status',symbol='sh600803',error_code='0',
                    fields=['date','code','tradestatus','isST'],rows=[['2013-01-28','sh.600803','0','0']])

    def test_explicit_nontrading_row(self):
        r=s.exact_status(self.fixture(),'sh600803','2013-01-28')
        self.assertEqual(r['evidence_state'],'PROVIDER_REPORTED_NO_TRADE')

    def test_missing_date_cannot_be_inferred_from_nearest_status(self):
        r=s.exact_status(self.fixture(),'sh600803','2013-01-29')
        self.assertEqual(r['evidence_state'],'EXACT_PROVIDER_STATUS_ROW_ABSENT')

    def test_explicit_trading_does_not_create_a_price(self):
        p=self.fixture();p['rows'][0][2]='1'
        r=s.exact_status(p,'sh600803','2013-01-28')
        self.assertEqual(r['evidence_state'],'PROVIDER_REPORTED_TRADING_PRICE_STILL_MISSING')

    def test_duplicate_wrong_security_and_unknown_flags_rejected(self):
        p=self.fixture();p['rows']*=2
        with self.assertRaisesRegex(ValueError,'Duplicate'):s.exact_status(p,'sh600803','2013-01-28')
        p=self.fixture();p['rows'][0][1]='sh.600804'
        with self.assertRaisesRegex(ValueError,'code'):s.exact_status(p,'sh600803','2013-01-28')
        p=self.fixture();p['rows'][0][2]=''
        with self.assertRaisesRegex(ValueError,'Unknown'):s.exact_status(p,'sh600803','2013-01-28')


if __name__ == '__main__':unittest.main()
