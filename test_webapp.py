import json
import threading
import unittest
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.request import urlopen

import pandas as pd

from webapp.server import CN, MODEL_FILES, QuoteCache, ScreeningService, build_server, load_latest_snapshot


ROOT = Path(__file__).resolve().parent


class WebAppTests(unittest.TestCase):
    def test_latest_snapshot_is_complete_and_main_board_only(self):
        snapshot = load_latest_snapshot(ROOT)
        self.assertEqual(snapshot.asof, snapshot.verification["day"])
        self.assertEqual(set(snapshot.frames), {"asr", "ridge", "asr_ranker_v58", "asr_no_upfrac_v85"})
        self.assertEqual(len(snapshot.frames["asr"]), snapshot.verification["candidates"])
        self.assertTrue(snapshot.frames["asr"].symbol.str.match(r"(?:sh60[0135]\d{3}|sz00[0123]\d{3})$").all())

    def test_quote_changes_do_not_reorder_until_new_ranking_is_sealed(self):
        def save_rankings(root, day, scores):
            audit = root / "reports_v3" / "asr_batch_current" / day / "audit"
            audit.mkdir(parents=True)
            frame = pd.DataFrame({"date": day, "symbol": ["sh600000", "sz000001"],
                                  "turnover20": 40_000_000, "score": scores})
            rankings = {}
            for model, filename in MODEL_FILES.items():
                file = audit / filename
                frame.to_parquet(file, index=False)
                rankings[model] = {"sha256": sha256(file.read_bytes()).hexdigest()}
            report = {"day": day, "status": "SEALED_FOUR_MODEL_BATCH_RANKINGS",
                      "source_qualified": True, "candidates": 2, "rankings": rankings}
            return audit / "verification.json", report

        def quotes(symbols):
            return {symbol: {"price": price, "name": "测试股票", "source": "akshare"} for symbol in symbols}

        with TemporaryDirectory() as directory:
            root = Path(directory)
            first, report = save_rankings(root, "2026-12-04", [2, 1])
            first.write_text(json.dumps(report))
            price = 10
            service = ScreeningService(root, QuoteCache(providers=[("akshare", quotes)]))
            params = {"min_rank_pct": ["0"], "limit": ["1"], "force": ["1"]}
            initial = service.screen(params)
            self.assertEqual(initial["rows"][0]["symbol"], "sh600000")
            self.assertEqual(initial["matched_before_limit"], 2)

            newer, report = save_rankings(root, "2026-12-07", [1, 2])
            newer.write_text(json.dumps({**report, "source_qualified": False,
                                        "status": "INCOMPLETE_SOURCE_EVIDENCE", "unknown": ["sh600000"]}))
            price = 12
            refreshed = service.screen(params)["rows"][0]
            self.assertEqual((refreshed["symbol"], refreshed["price"]), ("sh600000", 12))
            self.assertEqual(refreshed["quote_state"], "UNVERIFIED_TIME")
            with patch("webapp.server._now", return_value=datetime(2026, 12, 8, 10, tzinfo=CN)):
                status = service.status()
            self.assertEqual(status["expected_ranking_date"], "2026-12-07")
            self.assertEqual(status["latest_ranking_attempt"]["unknown_count"], 1)

            newer.write_text(json.dumps(report))
            self.assertEqual(service.screen(params)["rows"][0]["symbol"], "sz000001")

    def test_screen_uses_fallback_quote_provider_and_filters(self):
        calls = []

        def failed(symbols):
            calls.append(("failed", symbols))
            raise RuntimeError("provider down")

        def fallback(symbols):
            calls.append(("fallback", symbols))
            return {
                symbol: {
                    "symbol": symbol,
                    "name": "测试股票",
                    "price": 10.0,
                    "prev_close": 9.5,
                    "change_pct": 5.26,
                    "amount_cny": 2000000,
                    "quote_time": "20261204143000",
                    "source": "fake",
                }
                for symbol in symbols
            }

        cache = QuoteCache(ttl_seconds=300, providers=[("failed", failed), ("fallback", fallback)])
        service = ScreeningService(ROOT, cache)
        result = service.screen({"model": ["asr"], "min_rank_pct": ["99.8"], "limit": ["3"]})
        self.assertEqual(result["returned"], 3)
        self.assertEqual(result["quote_count"], 3)
        self.assertEqual(calls[0][0], "failed")
        self.assertEqual(calls[1][0], "fallback")
        self.assertTrue(all(row["quote_source"] == "fake" for row in result["rows"]))

    def test_http_endpoints_expose_status_and_screen(self):
        def quotes(symbols):
            return {
                symbol: {
                    "symbol": symbol,
                    "name": "测试股票",
                    "price": 10.0,
                    "change_pct": 1.0,
                    "quote_time": "20261204143000",
                    "source": "fake",
                }
                for symbol in symbols
            }

        server = build_server("127.0.0.1", 0, ROOT, QuoteCache(providers=[("fake", quotes)]))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            with urlopen(base + "/api/status") as response:
                status = json.load(response)
            self.assertEqual(status["status"], "RESEARCH_ONLY_NO_AUTO_ORDER")
            self.assertGreater(status["candidate_count"], 0)
            with urlopen(base + "/api/screen?model=asr&min_rank_pct=99.9&limit=1") as response:
                screen = json.load(response)
            self.assertEqual(screen["model"], "asr")
            self.assertLessEqual(screen["returned"], 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
