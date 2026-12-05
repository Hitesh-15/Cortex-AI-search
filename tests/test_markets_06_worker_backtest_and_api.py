"""Checkpoint 6 tests: Isolated MarketsWorker, kill switch, heartbeat >2h late alert, backtester anti-look-ahead, & API routes."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from cortex_server import CortexHTTPServer, ServerContext
from private_assistant.config import AppConfig
from private_assistant.db import ensure_user, get_connection, init_db
from private_assistant.markets.backtest import backtest_rule
from private_assistant.markets.http_client import MarketsHttpClient
from private_assistant.markets.prices import PriceProvider
from private_assistant.markets.worker import MarketsWorker, check_missed_run_and_alert, get_latest_digest, record_heartbeat
from private_assistant.ollama_client import OllamaResponse


class _StubOllama:
    def generate(self, **kwargs):
        payload = {
            "verdict": "confirm",
            "observation": "MU earnings upcoming",
            "plain_language_context": "Earnings releases move prices.",
            "buffett_way_8_tests": {"score": "6/8", "tests": [{"name": "Moat", "assessment": "Review"}]},
        }
        return OllamaResponse(ok=True, text=json.dumps(payload), model_used="gpt-oss:20b", via="local_ollama", cloud_blocked=True)


class _FakeResp:
    def __init__(self, status_code: int, text: str = ""):
        self.status_code = status_code
        self.text = text


class TestMarkets06WorkerBacktestAndApi(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.wl_path = Path(self.tmpdir.name) / "watchlist.json"
        self.wl_path.write_text(json.dumps({
            "version": "1.0.0",
            "benchmark": "SPY",
            "tickers": [{
                "symbol": "MU",
                "cik": "0000723125",
                "peers": ["WDC"],
                "earnings_date": "2026-12-09",
            }],
            "thresholds": {"earnings_window_days": 5, "max_alerts_per_day": 5, "cooldown_days": 7},
        }), encoding="utf-8")

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_kill_switch_stops_all_work_and_late_heartbeat_alerts_after_2h(self):
        db_path = Path(self.tmpdir.name) / "m6_worker.db"
        conn = get_connection(db_path)
        init_db(conn)
        ensure_user(conn, "u1", "u1@example.com", is_admin=True)

        # Kill switch disabled -> zero network calls
        called = []
        cfg_off = AppConfig(
            host="127.0.0.1", port=0, db_path=db_path, markets_enabled=False, markets_watchlist_path=self.wl_path,
        )
        client_off = MarketsHttpClient(conn, http_get=lambda *a, **kw: called.append(a) or _FakeResp(200, ""), sleep_fn=lambda _: None)
        res_off = MarketsWorker(conn, cfg_off, http_client=client_off).run_job("intraday_scan", force_non_trading=True)
        self.assertFalse(res_off["ok"])
        self.assertEqual(res_off["code"], "MARKETS_DISABLED")
        self.assertEqual(len(called), 0)

        # Enable kill switch, test >2h late heartbeat Discord ping on Monday trading day
        cfg_on = AppConfig(
            host="127.0.0.1",
            port=0,
            db_path=db_path,
            tailscale_base_url="https://ambulkar.tail2c7788.ts.net",
            discord_webhook_url="https://discord.com/api/webhooks/111/mock_hook",
            markets_enabled=True,
            markets_watchlist_path=self.wl_path,
        )
        exp_past = (datetime(2026, 12, 7, 14, 0, tzinfo=timezone.utc)).isoformat().replace("+00:00", "Z")
        record_heartbeat(conn, "pre_market", exp_past, "ok", "earlier", next_expected_at=exp_past)
        posted = []
        late = check_missed_run_and_alert(
            conn,
            cfg_on,
            "u1",
            now_utc=datetime(2026, 12, 7, 16, 30, tzinfo=timezone.utc),  # 2.5h late -> alert
            http_post=lambda u, json=None, timeout=10: posted.append(json) or _FakeResp(204, ""),
        )
        self.assertTrue(late["late"])
        self.assertEqual(len(posted), 1)

        # Enabled scan skips weekend/holiday and expands peers when run on trading day
        mon = datetime(2026, 12, 7, 16, 0, tzinfo=timezone.utc)
        stooq_csv = "Date,Open,High,Low,Close,Volume\n2026-12-04,100,103,99,102,1500000\n2026-12-07,102,106,101,105,2000000\n"
        c_on = MarketsHttpClient(conn, http_get=lambda *a, **kw: _FakeResp(200, stooq_csv), sleep_fn=lambda _: None)
        worker = MarketsWorker(conn, cfg_on, ollama=_StubOllama(), http_client=c_on, price_provider=PriceProvider(c_on), http_post=lambda u, json=None, timeout=10: posted.append(json) or _FakeResp(204, ""))
        sat = datetime(2026, 12, 5, 15, 0, tzinfo=timezone.utc)
        skip_sat = worker.run_job("intraday_scan", user_id="u1", now_dt=sat)
        self.assertTrue(skip_sat.get("skipped"))

        run_mon = worker.run_job("intraday_scan", user_id="u1", now_dt=mon)
        self.assertTrue(run_mon["ok"])
        self.assertIn("MU", run_mon["scanned_symbols"])
        self.assertIn("WDC", run_mon["scanned_symbols"])  # Auto-included competitor peer!
        self.assertGreaterEqual(run_mon["events_count"], 1)  # earnings_upcoming triggered
        self.assertIsNotNone(get_latest_digest(conn))
        conn.close()

    def test_backtester_enforces_filed_date_anti_lookahead(self):
        base_d = datetime(2026, 1, 2).date()
        bars = []
        spy_bars = []
        # 100 trading days: drop cleanly around day 60 so value_drawdown_watch can only fire once SEC Q1 is FILED
        for i in range(110):
            d = (base_d + timedelta(days=i)).isoformat()
            px = 120.0 if i < 55 else (95.0 if i < 70 else 130.0)
            bars.append({"date": d, "open": px, "high": px, "low": px, "close": px, "volume": 1000.0})
            spy_bars.append({"date": d, "open": 500.0, "high": 502.0, "low": 499.0, "close": 500.0 + i * 0.1, "volume": 1000.0})

        # Filing does not exist until day 105 -> earlier drawdown days must NOT fire using future financials!
        future_facts = {
            "facts": {
                "us-gaap": {
                    "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": [{"val": 5000, "filed": "2026-04-20", "end": "2026-03-31"}]}},
                    "PaymentsToAcquirePropertyPlantAndEquipment": {"units": {"USD": [{"val": 1000, "filed": "2026-04-20", "end": "2026-03-31"}]}},
                    "NetIncomeLoss": {"units": {"USD": [{"val": 2000, "filed": "2026-04-20", "end": "2026-03-31"}]}},
                    "StockholdersEquity": {"units": {"USD": [{"val": 10000, "filed": "2026-04-20", "end": "2026-03-31"}]}},
                }
            }
        }
        res_locked = backtest_rule("MU", bars, spy_bars, rule_name="value_drawdown_watch", companyfacts_json=future_facts, cik="0000723125", horizon_days=20)
        self.assertTrue(res_locked["ok"])
        self.assertEqual(res_locked["total_signals"], 0)

        # Filed early on 2026-02-01 -> signals fire legitimately and return positive alpha
        early_facts = json.loads(json.dumps(future_facts).replace("2026-04-20", "2026-02-01"))
        res_open = backtest_rule("MU", bars, spy_bars, rule_name="value_drawdown_watch", companyfacts_json=early_facts, cik="0000723125", horizon_days=20)
        self.assertGreaterEqual(res_open["total_signals"], 1)
        self.assertGreater(res_open["avg_alpha_vs_spy_pct"], 0.0)

    def test_markets_http_api_routes(self):
        cfg = AppConfig(
            host="127.0.0.1",
            port=0,
            db_path=Path(self.tmpdir.name) / "m6_api.db",
            install_settings_path=Path(self.tmpdir.name) / "install.json",
            markets_enabled=False,
            markets_watchlist_path=self.wl_path,
        )
        ctx = ServerContext(cfg)
        ensure_user(ctx.conn, "admin_u", "admin@example.com", is_admin=True)
        srv = CortexHTTPServer(("127.0.0.1", 0), ctx)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            r_status = requests.get(f"{base}/api/markets/status", timeout=5)
            self.assertEqual(r_status.status_code, 200)
            self.assertFalse(r_status.json()["markets_enabled"])

            r_dig = requests.get(f"{base}/api/markets/digest", timeout=5)
            self.assertEqual(r_dig.status_code, 200)

            r_attr = requests.get(f"{base}/api/markets/attribution", timeout=5)
            self.assertEqual(r_attr.status_code, 200)
            self.assertTrue(r_attr.json()["ok"])

            # Watchlist GET / POST / DELETE CRUD
            r_wl0 = requests.get(f"{base}/api/markets/watchlist", timeout=5)
            self.assertEqual(r_wl0.status_code, 200)
            self.assertEqual(len(r_wl0.json()["watchlist"]["tickers"]), 1)

            r_wl_add = requests.post(
                f"{base}/api/markets/watchlist",
                json={"symbol": "nvda", "peers": "AMD, avgo, NVDA", "earnings_date": "2026-12-20", "notes": "GPU check"},
                timeout=5,
            )
            self.assertEqual(r_wl_add.status_code, 200)
            self.assertEqual(r_wl_add.json()["entry"]["peers"], ["AMD", "AVGO"])

            r_wl_del = requests.delete(f"{base}/api/markets/watchlist/NVDA", timeout=5)
            self.assertEqual(r_wl_del.status_code, 200)
            self.assertTrue(r_wl_del.json()["deleted"])
            syms_after = [t["symbol"] for t in r_wl_del.json()["watchlist"]["tickers"]]
            self.assertNotIn("NVDA", syms_after)
        finally:
            srv.shutdown()
            srv.server_close()
            ctx.close()


if __name__ == "__main__":
    unittest.main()
