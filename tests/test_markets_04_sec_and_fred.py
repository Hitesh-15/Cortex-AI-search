"""Checkpoint 4 tests: SEC EDGAR (XBRL anti-look-ahead, Form 4 P-buys vs grants, 13F diffs) & FRED macro."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from private_assistant.db import get_connection, init_db
from private_assistant.markets.fred_macro import fetch_fred_macro_snapshot
from private_assistant.markets.http_client import MarketsHttpClient
from private_assistant.markets.sec_edgar import (
    SecThrottle,
    compute_13f_quarterly_shifts,
    fetch_sec_fundamentals,
    fetch_sec_recent_filings_and_form4,
    parse_form4_open_market_buys,
)


class _FakeResp:
    def __init__(self, status_code: int, text: str):
        self.status_code = status_code
        self.text = text


class TestMarkets04SecAndFred(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.conn = get_connection(Path(self.tmpdir.name) / "m4.db")
        init_db(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmpdir.cleanup()

    def test_sec_fundamentals_fails_closed_without_email_and_enforces_filed_date_anti_lookahead(self):
        client = MarketsHttpClient(self.conn, http_get=lambda *a, **kw: _FakeResp(200, "{}"), sleep_fn=lambda _: None)
        missing = fetch_sec_fundamentals(client, "0000723125", "")
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["code"], "SEC_EMAIL_REQUIRED")

        facts_payload = json.dumps({
            "facts": {
                "us-gaap": {
                    "NetCashProvidedByUsedInOperatingActivities": {
                        "units": {"USD": [
                            {"val": 5000, "filed": "2026-08-01", "end": "2026-06-30", "form": "10-Q"},
                            {"val": 9999, "filed": "2026-11-15", "end": "2026-09-30", "form": "10-Q"},
                        ]}
                    },
                    "PaymentsToAcquirePropertyPlantAndEquipment": {
                        "units": {"USD": [
                            {"val": 1000, "filed": "2026-08-01", "end": "2026-06-30", "form": "10-Q"},
                            {"val": 1500, "filed": "2026-11-15", "end": "2026-09-30", "form": "10-Q"},
                        ]}
                    },
                    "NetIncomeLoss": {
                        "units": {"USD": [{"val": 2000, "filed": "2026-08-01", "end": "2026-06-30", "form": "10-Q"}]}
                    },
                    "StockholdersEquity": {
                        "units": {"USD": [{"val": 10000, "filed": "2026-08-01", "end": "2026-06-30", "form": "10-Q"}]}
                    },
                }
            }
        })
        seen_headers = []

        def mock_get(url, headers=None, params=None, timeout=10.0):
            seen_headers.append(headers or {})
            return _FakeResp(200, facts_payload)

        c2 = MarketsHttpClient(self.conn, http_get=mock_get, sleep_fn=lambda _: None)
        # Evaluated BEFORE 2026-11-15 filing -> MUST exclude future Q3 numbers
        snap_before = fetch_sec_fundamentals(c2, "0000723125", "bot@example.org", as_of_date=date(2026, 10, 15))
        self.assertTrue(snap_before["ok"])
        self.assertEqual(snap_before["fcf_ttm"], 4000.0)
        self.assertEqual(snap_before["roe_pct"], 20.0)
        self.assertEqual(snap_before["latest_filed_at"], "2026-08-01")
        self.assertIn("bot@example.org", seen_headers[0]["User-Agent"])

        # Evaluated AFTER 2026-11-15 -> uses new filing
        snap_after = fetch_sec_fundamentals(c2, "0000723125", "bot@example.org", as_of_date=date(2026, 12, 1))
        self.assertEqual(snap_after["fcf_ttm"], 8499.0)

    def test_form4_keeps_open_market_p_only_and_13f_diffs(self):
        form4_xml = """<?xml version="1.0"?>
        <ownershipDocument>
          <reportingOwner>
            <reportingOwnerId><rptOwnerName>Jane CEO</rptOwnerName></reportingOwnerId>
            <reportingOwnerRelationship><isOfficer>1</isOfficer><isDirector>1</isDirector></reportingOwnerRelationship>
          </reportingOwner>
          <nonDerivativeTable>
            <nonDerivativeTransaction>
              <transactionDate><value>2026-12-03</value></transactionDate>
              <transactionCoding><transactionCode>A</transactionCode></transactionCoding>
              <transactionAmounts>
                <transactionShares><value>50000</value></transactionShares>
                <transactionPricePerShare><value>100</value></transactionPricePerShare>
                <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
              </transactionAmounts>
            </nonDerivativeTransaction>
            <nonDerivativeTransaction>
              <transactionDate><value>2026-12-04</value></transactionDate>
              <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
              <transactionAmounts>
                <transactionShares><value>3000</value></transactionShares>
                <transactionPricePerShare><value>110</value></transactionPricePerShare>
                <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
              </transactionAmounts>
            </nonDerivativeTransaction>
          </nonDerivativeTable>
        </ownershipDocument>"""
        buys = parse_form4_open_market_buys(form4_xml, source_url="https://www.sec.gov/Archives/form4.xml", filed_at="2026-12-04")
        self.assertEqual(len(buys), 1)
        self.assertEqual(buys[0]["dollar_value"], 330000.0)

        submissions_json = json.dumps({
            "filings": {
                "recent": {
                    "form": ["10-Q", "4"],
                    "filingDate": ["2026-12-03", "2026-12-04"],
                    "accessionNumber": ["0001-26-0001", "0001-26-0002"],
                    "primaryDocument": ["mu10q.htm", "xslF345X05/form4.xml"],
                }
            }
        })
        sleeps = []
        clock_vals = iter([10.0, 10.0, 10.01, 10.20])
        throttle = SecThrottle(min_interval_sec=0.125, clock_fn=lambda: next(clock_vals, 11.0), sleep_fn=sleeps.append)

        def mock_get(url, headers=None, params=None, timeout=10.0):
            if "submissions" in url:
                return _FakeResp(200, submissions_json)
            return _FakeResp(200, form4_xml)

        client = MarketsHttpClient(self.conn, http_get=mock_get, sleep_fn=lambda _: None)
        res = fetch_sec_recent_filings_and_form4(client, "0000723125", "bot@example.org", lookback_days=7, as_of_date=date(2026, 12, 5), throttle=throttle)
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["primary_filings"]), 1)
        self.assertEqual(res["insider_summary"]["open_market_buy_usd"], 330000.0)
        self.assertTrue(any(s > 0 for s in sleeps))

        shifts = compute_13f_quarterly_shifts(
            "Berkshire Hathaway",
            {"AAPL": 100.0, "BRK-B": 50.0, "OLD": 20.0},
            {"AAPL": 130.0, "BRK-B": 52.0, "NEW": 40.0},
            filed_at="2026-11-14",
        )
        by_sym = {s["symbol"]: s["change_type"] for s in shifts}
        self.assertEqual(by_sym["AAPL"], "ADDED")
        self.assertEqual(by_sym["NEW"], "NEW_POSITION")
        self.assertEqual(by_sym["OLD"], "EXITED")
        self.assertNotIn("BRK-B", by_sym)

    def test_fred_macro_fails_closed_without_key_and_detects_stress(self):
        c1 = MarketsHttpClient(self.conn, http_get=lambda *a, **kw: _FakeResp(200, "{}"), sleep_fn=lambda _: None)
        missing = fetch_fred_macro_snapshot(c1, "")
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["code"], "FRED_API_KEY_MISSING")

        def mock_fred(url, headers=None, params=None, timeout=10.0):
            if "DGS10" in url:
                return _FakeResp(200, json.dumps({"observations": [
                    {"date": "2026-12-04", "value": "4.45"},
                    {"date": "2026-11-27", "value": "4.10"},
                ]}))
            if "T10Y2Y" in url:
                return _FakeResp(200, json.dumps({"observations": [
                    {"date": "2026-12-04", "value": "0.08"},
                    {"date": "2026-11-27", "value": "-0.05"},
                ]}))
            return _FakeResp(200, json.dumps({"observations": [{"date": "2026-12-04", "value": "4.33"}]}))

        c2 = MarketsHttpClient(self.conn, http_get=mock_fred, sleep_fn=lambda _: None)
        snap = fetch_fred_macro_snapshot(c2, "dummy_key_123", series_ids=["DGS10", "T10Y2Y"])
        self.assertTrue(snap["ok"])
        self.assertEqual(snap["license_tier"], "public_domain_us_gov")
        self.assertTrue(snap["t10y2y_flipped"])
        self.assertEqual(snap["yield_10y_weekly_jump_bps"], 35.0)
        # Ensure secret never leaks in snapshot or SQLite call audit
        self.assertNotIn("dummy_key_123", json.dumps(snap))
        urls = [r[0] for r in self.conn.execute("SELECT url FROM markets_http_calls").fetchall()]
        self.assertFalse(any("dummy_key_123" in u for u in urls))


if __name__ == "__main__":
    unittest.main()
