"""Offline tests; all HTTP calls mocked. Not live-provider availability evidence."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import requests

from research.collect_rights_documents_v91 import ROOT, SPEC, fetch, validate


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.spec = json.loads((ROOT / SPEC).read_text())

    def run_fetch(self, status=200, payload=b"%PDF-1.4 fake fixture", error=None):
        with tempfile.TemporaryDirectory() as tmp:
            response = MagicMock()
            response.status_code = status
            response.headers = {"Content-Type": "application/pdf", "Location": "https://other.invalid"}
            response.iter_content.return_value = [payload]
            response.__enter__.return_value = response
            with patch("requests.Session.get", side_effect=error, return_value=response) as mocked:
                fetch(self.spec["documents"][0], Path(tmp))
                self.assertEqual(mocked.call_count, 1)
                self.assertEqual(mocked.call_args.kwargs["timeout"], (3, 5))
                self.assertIs(mocked.call_args.kwargs["allow_redirects"], False)
            return json.loads((Path(tmp) / "response.json").read_text())

    def test_registered_urls_unique_and_reject_other_host(self):
        validate(self.spec)
        bad = copy.deepcopy(self.spec)
        bad["documents"][0]["url"] = "https://other.invalid/source.pdf"
        with self.assertRaises(AssertionError):
            validate(bad)

    def test_reject_duplicate_and_budget_change(self):
        bad = copy.deepcopy(self.spec)
        bad["documents"][-1] = bad["documents"][0]
        with self.assertRaises(AssertionError):
            validate(bad)
        bad = copy.deepcopy(self.spec)
        bad["maximum_http_requests"] = 10
        with self.assertRaises(AssertionError):
            validate(bad)

    def test_pdf_payload_is_only_download_evidence(self):
        result = self.run_fetch()
        self.assertTrue(result["complete_pdf"])
        self.assertEqual(result["file"], "source.pdf")

    def test_redirect_and_html_are_retained_but_rejected(self):
        self.assertFalse(self.run_fetch(status=302)["complete_pdf"])
        self.assertFalse(self.run_fetch(payload=b"<html>denied</html>")["complete_pdf"])

    def test_timeout_does_not_retry(self):
        result = self.run_fetch(error=requests.ReadTimeout("fixture"))
        self.assertFalse(result["complete_pdf"])
        self.assertEqual(result["error_type"], "ReadTimeout")

    def test_oversized_payload_rejected(self):
        result = self.run_fetch(payload=b"x" * (10 * 1024 * 1024 + 1))
        self.assertFalse(result["complete_pdf"])
        self.assertFalse(result["body_complete"])


if __name__ == "__main__":
    unittest.main()
