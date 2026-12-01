"""Exercise the cash and maturity rules with a position halted across rebalances."""
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pandas as pd

from research.replay_continuous_accounts import ContinuousReplay, align_factor_date, physical, reconcile_cash
from research.replay_continuous_accounts import apply_source_evidence, load_account, save_account, verified_legacy_bonus


class ContinuousAccountTests(unittest.TestCase):
    def test_issuer_heading_allows_a_missing_colon_without_accepting_another_code(self):
        catalog = pd.DataFrame([dict(symbol='sh600730', ex_date='2014-07-04', record_date=None)])
        item = dict(symbol='sh600730', file='distribution.pdf', record_date='2014-07-03',
                    ex_date='2014-07-04', quotes=['除息日：2014年7月4日'])
        with patch('research.replay_continuous_accounts.PdfReader') as pdf:
            for heading in ('证券代码600730证券简称中国高科', '股票代码：600730'):
                pdf.return_value.pages = [
                    SimpleNamespace(extract_text=lambda: heading + '除息日：2014年7月4日')
                ]
                result, _ = apply_source_evidence(catalog, {'announcements': [item]}, None, {})
                self.assertEqual(result.loc[0, 'record_date'], item['record_date'])
            pdf.return_value.pages = [
                SimpleNamespace(extract_text=lambda: '证券代码6007301除息日：2014年7月4日')
            ]
            with self.assertRaisesRegex(ValueError, 'Unexpected issuer'):
                apply_source_evidence(catalog, {'announcements': [item]}, None, {})

    def test_legacy_bonus_and_premium_transfer_require_matching_independent_evidence(self):
        notice = 'issuance.pdf'
        statement = 'statement.pdf'
        capital_quote = 'Verified capital premium'
        event = dict(
            tax_regime='legacy', primary_verified=True, literal_mixed_coefficients=True,
            source_file=notice, primary_sha256='notice-hash',
            cash_per_share='0.035', bonus_per_share='0.10', transfer_per_share='1',
            stock_dividend_face_cny='1', announced_net_cash_per_share='0.02825',
            announced_short_supplement_per_old_share='0.02025',
            announced_medium_supplement_per_old_share='0.00675',
            field_evidence=dict(premium_origin=dict(source_file=statement,
                source_sha256='statement-hash', page=1, start=0, end=len(capital_quote), quote=capital_quote)),
        )
        report = dict(status='PASS_LEGACY_A_SHARE_BONUS_CASH_AND_PREMIUM_TRANSFER',
                      accepted_events=[event])
        hashes = {notice: 'notice-hash', statement: 'statement-hash'}
        with (patch('research.replay_continuous_accounts.read', return_value=report),
              patch('research.replay_continuous_accounts.sha', side_effect=hashes.__getitem__),
              patch('research.replay_continuous_accounts.PdfReader',
                    return_value=SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: capital_quote)]))):
            self.assertEqual(verified_legacy_bonus('receipt.json'), [event])
            event['announced_short_supplement_per_old_share'] = '0.03'
            with self.assertRaisesRegex(ValueError, 'coefficients do not reconcile'):
                verified_legacy_bonus('receipt.json')
            hashes[statement] = 'different-hash'
            with self.assertRaisesRegex(ValueError, 'Changed legacy bonus evidence'):
                verified_legacy_bonus('receipt.json')

    def test_account_checkpoint_recovers_only_the_verified_prefix(self):
        dates = ['2026-09-01', '2026-09-02', '2026-09-03']
        equity = pd.DataFrame(dict(date=dates, nav_cny=[200000., 201000., None]))
        tables = dict(equity=equity, orders=pd.DataFrame(), batches=pd.DataFrame(),
                      candidates=pd.DataFrame())
        summary = dict(model='asr', horizon=1, slippage_bps=10,
                       last_complete_session=dates[1], complete_sessions=2)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / 'h1__10bps__asr'
            with patch('research.replay_continuous_accounts.ROOT', root):
                save_account(folder, 'protocol-v1', summary, tables, [])
                restored, known = load_account(folder, 'protocol-v1', dates, 'asr', 1, 10)
                self.assertEqual(restored, summary)
                pd.testing.assert_frame_equal(known, equity.iloc[:2])
                with self.assertRaisesRegex(ValueError, 'does not match this replay'):
                    load_account(folder, 'protocol-v2', dates, 'asr', 1, 10)
                (folder / 'journal.json').write_text('{"tampered": true}\n')
                with self.assertRaisesRegex(ValueError, 'Changed account artifact'):
                    load_account(folder, 'protocol-v1', dates, 'asr', 1, 10)

    def test_account_is_unpublished_when_writing_an_artifact_fails(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / 'h1__10bps__asr'
            frame = pd.DataFrame()
            with patch.object(frame, 'to_parquet', side_effect=OSError('disk write failed')):
                with self.assertRaisesRegex(OSError, 'disk write failed'):
                    save_account(folder, 'protocol-v1', {}, dict(equity=frame), [])
            self.assertFalse(folder.exists())

    def test_first_post_halt_factor_matches_transfer_and_cash_on_earlier_ex_date(self):
        sessions = pd.bdate_range('2026-06-22', '2026-06-29')
        quotes = {'pause.pdf': '001331 June 23 halt', 'resume.pdf': '001331 June 29 resume'}
        before, after = Decimal('69.78'), Decimal('51.25')
        factor_jump = before * Decimal('1.45') / (before - Decimal('.06'))
        prices = pd.DataFrame({'raw_close': [before, after], 'close': [before, after * factor_jump]},
                              index=sessions[[0, -1]])
        action = dict(
            symbol='sz001331', record_date='2026-06-25', ex_date='2026-06-26',
            factor_observed_date='2026-06-29', cash_per_share='.06', transfer_per_share='.45',
            alignment_halt=dict(start_date='2026-06-23', file='pause.pdf', quotes=['June23halt'],
                                additional_sources=[dict(file='resume.pdf', quotes=['June29resume'])]),
        )
        with patch('research.replay_continuous_accounts.PdfReader',
                   side_effect=lambda path: SimpleNamespace(pages=[
                       SimpleNamespace(extract_text=lambda: quotes[path.name])
                   ])):
            align_factor_date(action, sessions, prices)
            align_factor_date(dict(action, bonus_per_share='.20', transfer_per_share='.25'), sessions, prices)
            with self.assertRaisesRegex(ValueError, 'Negative'):
                align_factor_date(dict(action, bonus_per_share='-.05', transfer_per_share='.50'), sessions, prices)
            with self.assertRaisesRegex(ValueError, 'does not match the announced dividend'):
                align_factor_date(dict(action, transfer_per_share='0'), sessions, prices)

    def test_post_halt_factor_uses_quote_tick_for_fractional_cent_dividend(self):
        sessions = pd.bdate_range('2014-05-02', '2014-05-13')
        previous_close, resumed_close = Decimal('26.81'), Decimal('24.10')
        factor_jump = previous_close / Decimal('26.78')
        prices = pd.DataFrame(
            {'raw_close': [previous_close, resumed_close],
             'close': [previous_close, resumed_close * factor_jump]},
            index=sessions[[0, -1]],
        )
        action = dict(
            symbol='sz002642', record_date='2014-05-05', ex_date='2014-05-06',
            factor_observed_date='2014-05-13', cash_per_share='0.035',
            alignment_halt=dict(start_date='2014-05-05', file='pause.pdf', quotes=['halt', 'resume']),
        )
        issuer = SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: '002642 halt resume')])
        with patch('research.replay_continuous_accounts.PdfReader', return_value=issuer):
            align_factor_date(action, sessions, prices)
            with self.assertRaisesRegex(ValueError, 'does not match the announced dividend'):
                align_factor_date(dict(action, cash_per_share='0.06'), sessions, prices)

    def test_post_halt_factor_on_the_first_nontrading_session(self):
        sessions = pd.bdate_range('2014-06-18', '2014-06-23')
        previous_close, resumed_close = Decimal('9.16'), Decimal('8.25')
        factor_jump = previous_close / Decimal('9.14')
        prices = pd.DataFrame(
            {'raw_close': [previous_close, resumed_close],
             'close': [previous_close, resumed_close * factor_jump]},
            index=sessions[[0, -1]],
        )
        action = dict(symbol='sh600171', record_date='2014-06-18', ex_date='2014-06-19',
                      factor_observed_date='2014-06-23', cash_per_share='0.02',
                      alignment_halt=dict(start_date='2014-06-19', file='pause.pdf', quotes=['halt', 'resume']))
        issuer = SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: '600171 halt resume')])
        with patch('research.replay_continuous_accounts.PdfReader', return_value=issuer):
            align_factor_date(action, sessions, prices)
            with self.assertRaises(ValueError):
                align_factor_date(dict(action, ex_date='2014-06-20'), sessions, prices)

    def test_one_account_carries_halted_shares_to_next_rebalance(self):
        sessions = pd.bdate_range('2024-01-02', periods=14)
        first = [f'sh600{i:03}' for i in range(1, 21)]
        second = [f'sh600{i:03}' for i in range(21, 41)]
        halted = first[0]
        scores = pd.DataFrame([
            {'date': sessions[i], 'symbol': symbol, 'asr': 1.0}
            for i, symbols in [(0, first), (5, second)] for symbol in symbols
        ])
        normal = pd.DataFrame(dict(raw_open=10., raw_close=10., open=10., close=10.,
            amount=1e8, is_suspended=False, is_st=False, candidate_interval=True,
            pit_eligible=True), index=sessions)
        frames = dict.fromkeys(first + second, normal)
        frames[halted] = normal.copy()
        frames[halted].loc[sessions[6:8], 'is_suspended'] = True
        for horizon in (1, 3, 5):
            with self.subTest(horizon=horizon):
                replay = ContinuousReplay(sessions, scores, 'asr', 10, frames, pd.DataFrame(),
                    [], [], horizon=horizon, ledger_type=physical.SimulationLedger)
                _, equity, orders, batches, candidates = replay.run()
                self.assertEqual(reconcile_cash(replay, equity, orders, batches)['verified_closes'], 14)
                self.assertEqual(len(candidates), 40)
                early = batches[batches.symbol.eq(halted)].iloc[0]
                expected = sessions[8 if horizon == 5 else 1 + horizon].date().isoformat()
                self.assertEqual(early.exit_date, expected)
                if horizon == 5:
                    self.assertGreater(equity.iloc[6].physical_shares[halted], 0)
                    late = orders[orders.date.eq(sessions[6].date().isoformat()) & orders.side.eq('buy')]
                    self.assertEqual(int(late.filled_qty.gt(0).sum()), 19)
                    self.assertIn('MAX20_HOLDINGS', late.reason.tolist())
