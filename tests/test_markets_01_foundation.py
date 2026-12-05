"""Checkpoint 1 tests: Markets config kill switch, FRED allowlist, watchlist JSON, and append-only attribution schema."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from private_assistant.config import AppConfig
from private_assistant.db import ensure_user, get_connection, init_db
from private_assistant.guardrails import GuardrailBlockedError, OutboundGuard


class TestMarkets01Foundation(unittest.TestCase):
    def test_markets_config_kill_switch_defaults_false_and_reads_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env.test"
            env_file.write_text("CORTEX_HOST=127.0.0.1\n", encoding="utf-8")
            cfg_off = AppConfig.from_env(env_file)
            self.assertFalse(cfg_off.markets_enabled)
            self.assertEqual(cfg_off.markets_max_alerts_per_day, 5)
            self.assertEqual(cfg_off.markets_cooldown_days, 7)

            env_file.write_text(
                "MARKETS_ENABLED=true\n"
                "FRED_API_KEY=dummy_fred_key\n"
                "SEC_USER_AGENT_EMAIL=bot@example.com\n"
                "MARKETS_MAX_ALERTS_PER_DAY=4\n"
                "MARKETS_MAX_CALLS_PER_DAY=250\n",
                encoding="utf-8",
            )
            cfg_on = AppConfig.from_env(env_file)
            self.assertTrue(cfg_on.markets_enabled)
            self.assertEqual(cfg_on.fred_api_key, "dummy_fred_key")
            self.assertEqual(cfg_on.sec_user_agent_email, "bot@example.com")
            self.assertEqual(cfg_on.markets_max_alerts_per_day, 4)
            self.assertEqual(cfg_on.markets_max_calls_per_day, 250)

    def test_outbound_guard_allows_fred_public_and_blocks_personal_scope(self):
        url = "https://api.stlouisfed.org/fred/series/observations?series_id=DGS10"
        self.assertEqual(
            OutboundGuard.validate_url(url, purpose="fred_macro", data_scope="public", method="GET"),
            url,
        )
        with self.assertRaises(GuardrailBlockedError):
            OutboundGuard.validate_url(url, purpose="fred_macro", data_scope="personal", method="GET")

    def test_editable_watchlist_json_contains_tickers_peers_and_thresholds(self):
        wl_path = Path("markets_watchlist.json")
        self.assertTrue(wl_path.exists())
        data = json.loads(wl_path.read_text(encoding="utf-8"))
        self.assertIn("tickers", data)
        self.assertGreaterEqual(len(data["tickers"]), 3)
        self.assertTrue(all("symbol" in item and isinstance(item.get("peers"), list) for item in data["tickers"]))
        self.assertEqual(data["thresholds"]["max_alerts_per_day"], 5)
        self.assertEqual(data["thresholds"]["cooldown_days"], 7)

    def test_signal_attribution_ledger_is_append_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = get_connection(Path(tmp) / "m1.db")
            init_db(conn)
            ensure_user(conn, "u1", "u1@example.com")
            conn.execute(
                """
                INSERT INTO signal_attribution_ledger(
                    id, user_id, created_at, ticker, rule_name, rule_version, prompt_version,
                    price_at_event, price_source, price_timestamp, spy_price_at_event,
                    data_quality, evidence_snapshot_json, rule_verdict, ollama_verdict,
                    ollama_model, ollama_memo_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "evt_1", "u1", "2026-12-05T12:00:00Z", "MU", "value_drawdown_watch", "1.0", "1.0",
                    95.5, "Stooq", "2026-12-04", 720.0, "complete", "{}", "buy_watch", "confirm",
                    "gpt-oss:20b", "{}",
                ),
            )
            conn.commit()
            with self.assertRaises(sqlite3.DatabaseError):
                conn.execute("UPDATE signal_attribution_ledger SET ollama_verdict = 'veto' WHERE id = 'evt_1'")
            with self.assertRaises(sqlite3.DatabaseError):
                conn.execute("DELETE FROM signal_attribution_ledger WHERE id = 'evt_1'")
            conn.close()


if __name__ == "__main__":
    unittest.main()
