"""Mocked unit tests for Cortex Core MCP server (Phase B, $0.00 spend)."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from private_assistant.config import AppConfig
from private_assistant.db import get_connection, init_db
from private_assistant.markets.attribution import synthesize_local_decision_memo
from private_assistant.markets.prices import PriceSeries
from private_assistant.mcp import (
    MCP_TOOL_NAMES,
    CortexCoreMCP,
    create_mcp_server,
    is_local_mcp_caller,
)


REQUIRED_ENVELOPE_KEYS = frozenset({
    "ok",
    "tool",
    "data",
    "source",
    "as_of",
    "confidence",
    "missing_reason",
    "code",
})


def _make_bars(days: int = 230, symbol: str = "MU", spike_indices: tuple[int, ...] = (120, 175)) -> list[dict[str, object]]:
    start = date(2025, 1, 2)
    bars: list[dict[str, object]] = []
    px = 100.0 if symbol != "SPY" else 500.0
    for idx in range(days):
        d = (start + timedelta(days=idx)).isoformat()
        delta = 0.25 if (idx % 3 != 0) else -0.15
        vol = 1_000_000.0
        if idx in spike_indices and symbol != "SPY":
            delta = 6.5
            vol = 3_000_000.0
        px = max(10.0, px + delta)
        bars.append({
            "date": d,
            "open": round(px - 0.5, 4),
            "high": round(px + 1.0, 4),
            "low": round(px - 1.0, 4),
            "close": round(px, 4),
            "volume": vol,
        })
    return bars


class FakePriceProvider:
    def __init__(self, series_map: dict[str, PriceSeries]):
        self.series_map = series_map
        self.calls: list[tuple[str, str, date | None]] = []

    def fetch_history(self, symbol: str, range_str: str = "1y", as_of_date: date | None = None) -> PriceSeries:
        sym = symbol.upper()
        self.calls.append((sym, range_str, as_of_date))
        return self.series_map.get(
            sym,
            PriceSeries(
                symbol=sym,
                bars=[],
                latest_close=None,
                price_source="mock",
                source_url="",
                price_timestamp="",
                is_stale=True,
                error=f"Mock: no data for {sym}",
            ),
        )


class CortexCoreMCPTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "test_mcp.db"
        self.conn = get_connection(self.db_path)
        init_db(self.conn)
        self.watchlist_path = self.root / "markets_watchlist.json"
        self.watchlist_path.write_text(
            json.dumps({
                "version": "1.0.0",
                "benchmark": "SPY",
                "tickers": [{"symbol": "MU", "cik": "0000723125", "peers": ["WDC"]}],
            }),
            encoding="utf-8",
        )
        self.config = AppConfig(
            db_path=self.db_path,
            vault_dir=self.root / "vault",
            markets_watchlist_path=self.watchlist_path,
            mcp_enabled=True,
            markets_enabled=False,
        )

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def test_mcp_disabled_by_default_and_blocks_all_tools(self) -> None:
        self.assertFalse(AppConfig().mcp_enabled)
        env_path = self.root / ".env.blank"
        env_path.write_text("# blank\n", encoding="utf-8")
        with patch.dict(os.environ, {}, clear=True):
            loaded = AppConfig.from_env(env_path=env_path)
            self.assertFalse(loaded.mcp_enabled)

        called: list[str] = []

        def fake_health(ctx):
            called.append("health")
            return {"status": "healthy"}

        def fake_vault(**kwargs):
            called.append("vault")
            return {"ok": True, "found": True, "answer": "secret"}

        class ExplodingPriceProvider:
            def fetch_history(self, *args, **kwargs):
                called.append("price")
                raise AssertionError("Should never be called when MCP_ENABLED=false")

        disabled_cfg = AppConfig(db_path=self.db_path, mcp_enabled=False)
        svc = CortexCoreMCP(
            conn=self.conn,
            config=disabled_cfg,
            price_provider=ExplodingPriceProvider(),
            health_collector=fake_health,
            vault_querier=fake_vault,
        )

        results = [
            svc.get_health(),
            svc.get_verified_snapshot("MU"),
            svc.get_markets_digest("2026-12-06"),
            svc.run_backtest("trend_or_volume_anomaly", "MU", "2025-01-02", "2025-08-20"),
            svc.query_local_vault("what is in my vault?"),
        ]
        for res in results:
            self.assertFalse(res["ok"])
            self.assertEqual(res["code"], "MCP_DISABLED")
            self.assertIsNone(res["data"])
            self.assertEqual(res["confidence"], "none")
            self.assertIn("MCP_ENABLED=false", res["missing_reason"] or "")
            self.assertEqual(set(res.keys()), REQUIRED_ENVELOPE_KEYS)
        self.assertEqual(called, [])

    def test_all_five_tools_return_typed_envelope_schema(self) -> None:
        mu_bars = _make_bars(230, "MU")
        spy_bars = _make_bars(230, "SPY")
        provider = FakePriceProvider({
            "MU": PriceSeries(
                symbol="MU",
                bars=mu_bars,
                latest_close=float(mu_bars[-1]["close"]),
                price_source="MockStooq",
                source_url="https://stooq.com/q/d/l/?s=mu.us&i=d",
                price_timestamp=str(mu_bars[-1]["date"]),
                is_delayed=True,
                is_stale=False,
            ),
            "SPY": PriceSeries(
                symbol="SPY",
                bars=spy_bars,
                latest_close=float(spy_bars[-1]["close"]),
                price_source="MockStooq",
                source_url="https://stooq.com/q/d/l/?s=spy.us&i=d",
                price_timestamp=str(spy_bars[-1]["date"]),
                is_delayed=True,
                is_stale=False,
            ),
        })
        self.conn.execute(
            """
            INSERT INTO markets_digests(id, day_et, job_name, payload_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                "dig-1",
                "2026-12-06",
                "eod_digest",
                json.dumps({"day_et": "2026-12-06", "scanned_count": 6, "triggered_count": 1}),
                "2026-12-06T16:15:00Z",
            ),
        )
        self.conn.commit()

        cfg = AppConfig(
            db_path=self.db_path,
            vault_dir=self.root / "vault",
            markets_watchlist_path=self.watchlist_path,
            mcp_enabled=True,
            sec_user_agent_email="research-secondary@example.net",
            fred_api_key="mock-fred-key",
        )
        svc = CortexCoreMCP(
            conn=self.conn,
            config=cfg,
            price_provider=provider,
            health_collector=lambda ctx: {"status": "healthy", "timestamp_utc": "2026-12-06T12:00:00Z"},
            sec_fetcher=lambda client, cik, email: {
                "ok": True,
                "cik": cik,
                "latest_filed_at": "2026-10-01",
                "ocf_ttm": 10_000_000.0,
                "capex_ttm": 2_000_000.0,
                "fcf_ttm": 8_000_000.0,
                "net_income": 6_000_000.0,
                "stockholders_equity": 30_000_000.0,
                "roe_pct": 20.0,
                "operating_margin_pct": 25.0,
                "debt_to_equity": 0.4,
                "source_url": "https://data.sec.gov/api/xbrl/companyfacts/CIK0000723125.json",
            },
            fred_fetcher=lambda client, key: {
                "ok": True,
                "as_of_date": "2026-12-05",
                "t10y2y_flipped": False,
                "yield_10y_weekly_jump_bps": 4.2,
                "series": {"DGS10": {"latest_value": 4.15, "latest_date": "2026-12-05"}},
                "source_url": "https://fred.stlouisfed.org",
            },
            vault_querier=lambda **kwargs: {
                "ok": True,
                "found": True,
                "answer": "Policy doc note [policy.md — lines 1-10]",
                "citations": [{"file": "policy.md", "location": "lines 1-10", "score": 0.9, "excerpt": "Rule"}],
                "model_used": "gemma4:26b",
                "cloud_blocked": True,
            },
        )

        envelopes = [
            svc.get_health(),
            svc.get_verified_snapshot("MU"),
            svc.get_markets_digest("2026-12-06"),
            svc.run_backtest("trend_or_volume_anomaly", "MU", str(mu_bars[0]["date"]), str(mu_bars[-1]["date"])),
            svc.query_local_vault("what did policy.md say?"),
        ]
        for env, expected_name in zip(envelopes, MCP_TOOL_NAMES):
            self.assertEqual(set(env.keys()), REQUIRED_ENVELOPE_KEYS)
            self.assertEqual(env["tool"], expected_name)
            self.assertTrue(env["ok"], f"{expected_name} failed: {env}")
            self.assertEqual(env["confidence"], "high")
            self.assertTrue(env["source"])
            self.assertTrue(env["as_of"])
            # Must cleanly JSON serialize
            encoded = json.dumps(env)
            self.assertTrue(encoded.startswith("{"))

    def test_get_verified_snapshot_null_honesty_on_missing_sec_and_fred(self) -> None:
        mu_bars = _make_bars(90, "MU")
        provider = FakePriceProvider({
            "MU": PriceSeries(
                symbol="MU",
                bars=mu_bars,
                latest_close=float(mu_bars[-1]["close"]),
                price_source="MockStooq",
                source_url="https://stooq.com/q/d/l/?s=mu.us&i=d",
                price_timestamp=str(mu_bars[-1]["date"]),
                is_delayed=True,
                is_stale=False,
            )
        })
        svc = CortexCoreMCP(conn=self.conn, config=self.config, price_provider=provider)
        res = svc.get_verified_snapshot("MU")

        self.assertTrue(res["ok"])
        self.assertEqual(res["code"], "PARTIAL_DATA")
        self.assertEqual(res["confidence"], "medium")
        self.assertIsNotNone(res["missing_reason"])
        self.assertIn("SEC_USER_AGENT_EMAIL", res["missing_reason"])
        self.assertIn("FRED_API_KEY", res["missing_reason"])
        self.assertIsNone(res["data"]["fundamentals"])
        self.assertIsNone(res["data"]["macro"])
        self.assertEqual(res["data"]["price"]["latest_close"], float(mu_bars[-1]["close"]))
        self.assertIsNotNone(res["data"]["indicators"]["rsi14"])

        # Missing ticker prices must also return honest nulls without fabrication
        missing_res = svc.get_verified_snapshot("MISSING")
        self.assertFalse(missing_res["ok"])
        self.assertEqual(missing_res["code"], "UPSTREAM_ERROR")
        self.assertEqual(missing_res["confidence"], "none")
        self.assertIsNone(missing_res["data"]["price"])
        self.assertIsNone(missing_res["data"]["indicators"])

    def test_get_markets_digest_found_and_not_found(self) -> None:
        svc = CortexCoreMCP(conn=self.conn, config=self.config)
        missing = svc.get_markets_digest("2026-12-06")
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["code"], "NOT_FOUND")
        self.assertIsNone(missing["data"])
        self.assertIn("No markets digest", missing["missing_reason"])

        bad = svc.get_markets_digest("not-a-date")
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["code"], "INVALID_INPUT")
        self.assertIsNone(bad["data"])

    def test_run_backtest_date_filtering_and_insufficient_bars(self) -> None:
        mu_bars = _make_bars(220, "MU", spike_indices=(80, 110, 195))
        spy_bars = _make_bars(220, "SPY")
        provider = FakePriceProvider({
            "MU": PriceSeries(symbol="MU", bars=mu_bars, latest_close=120.0, price_source="MockStooq", source_url="", price_timestamp=str(mu_bars[-1]["date"])),
            "SPY": PriceSeries(symbol="SPY", bars=spy_bars, latest_close=520.0, price_source="MockStooq", source_url="", price_timestamp=str(spy_bars[-1]["date"])),
        })
        svc = CortexCoreMCP(conn=self.conn, config=self.config, price_provider=provider)

        win_start = str(mu_bars[5]["date"])
        win_end = str(mu_bars[160]["date"])
        ok_res = svc.run_backtest("trend_or_volume_anomaly", "MU", win_start, win_end)
        self.assertTrue(ok_res["ok"])
        self.assertEqual(ok_res["code"], "OK")
        self.assertTrue(ok_res["data"]["anti_lookahead_enforced"])
        self.assertGreaterEqual(ok_res["data"]["total_signals"], 1)
        for tr in ok_res["data"]["trades"]:
            self.assertGreaterEqual(tr["entry_date"], win_start)
            self.assertLessEqual(tr["exit_date"], win_end)
        self.assertIn(("MU", "5y", date.fromisoformat(win_end)), provider.calls)
        self.assertIn(("SPY", "5y", date.fromisoformat(win_end)), provider.calls)

        short_res = svc.run_backtest("trend_or_volume_anomaly", "MU", str(mu_bars[0]["date"]), str(mu_bars[20]["date"]))
        self.assertFalse(short_res["ok"])
        self.assertEqual(short_res["code"], "PARTIAL_DATA")
        self.assertIsNone(short_res["data"])
        self.assertIn("60 OHLCV bars", short_res["missing_reason"])

        # Missing SPY benchmark must fail cleanly instead of returning a 0-signal high-confidence pass
        no_spy_provider = FakePriceProvider({
            "MU": PriceSeries(symbol="MU", bars=mu_bars, latest_close=120.0, price_source="MockStooq", source_url="", price_timestamp=str(mu_bars[-1]["date"])),
        })
        no_spy_svc = CortexCoreMCP(conn=self.conn, config=self.config, price_provider=no_spy_provider)
        no_spy_res = no_spy_svc.run_backtest("trend_or_volume_anomaly", "MU", win_start, win_end)
        self.assertFalse(no_spy_res["ok"])
        self.assertEqual(no_spy_res["code"], "UPSTREAM_ERROR")
        self.assertIsNone(no_spy_res["data"])
        self.assertEqual(no_spy_res["confidence"], "none")

        # value_drawdown_watch without SEC credentials must fail honestly as PARTIAL_DATA
        missing_sec_res = svc.run_backtest("value_drawdown_watch", "MU", win_start, win_end)
        self.assertFalse(missing_sec_res["ok"])
        self.assertEqual(missing_sec_res["code"], "PARTIAL_DATA")
        self.assertIsNone(missing_sec_res["data"])
        self.assertIn("SEC_USER_AGENT_EMAIL", missing_sec_res["missing_reason"])

        # value_drawdown_watch WITH SEC companyfacts honors filed_date anti-look-ahead
        dip_bars = _make_bars(160, "MU")
        for idx in range(95, 115):
            dip_bars[idx]["close"] = round(float(dip_bars[idx]["close"]) * 0.72, 4)
        cfg_sec = AppConfig(
            db_path=self.db_path,
            markets_watchlist_path=self.watchlist_path,
            mcp_enabled=True,
            sec_user_agent_email="research-secondary@example.net",
        )
        sec_provider = FakePriceProvider({
            "MU": PriceSeries(symbol="MU", bars=dip_bars, latest_close=90.0, price_source="MockStooq", source_url="", price_timestamp=str(dip_bars[-1]["date"])),
            "SPY": PriceSeries(symbol="SPY", bars=spy_bars[:160], latest_close=520.0, price_source="MockStooq", source_url="", price_timestamp=str(spy_bars[159]["date"])),
        })
        fake_companyfacts = {
            "facts": {
                "us-gaap": {
                    "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": [{"val": 5e9, "filed": "2024-11-01", "end": "2024-09-30", "form": "10-K"}]}},
                    "PaymentsToAcquirePropertyPlantAndEquipment": {"units": {"USD": [{"val": 1e9, "filed": "2024-11-01", "end": "2024-09-30", "form": "10-K"}]}},
                    "NetIncomeLoss": {"units": {"USD": [{"val": 2e9, "filed": "2024-11-01", "end": "2024-09-30", "form": "10-K"}]}},
                    "StockholdersEquity": {"units": {"USD": [{"val": 10e9, "filed": "2024-11-01", "end": "2024-09-30", "form": "10-K"}]}},
                }
            }
        }
        sec_svc = CortexCoreMCP(
            conn=self.conn,
            config=cfg_sec,
            price_provider=sec_provider,
            companyfacts_fetcher=lambda client, cik, email: fake_companyfacts,
        )
        vd_res = sec_svc.run_backtest("value_drawdown_watch", "MU", str(dip_bars[0]["date"]), str(dip_bars[-1]["date"]))
        self.assertTrue(vd_res["ok"])
        self.assertGreaterEqual(vd_res["data"]["total_signals"], 1)
        self.assertEqual(vd_res["data"]["trades"][0]["filed_at_used"], "2024-11-01")

        # Input validation checks
        self.assertEqual(svc.run_backtest("invented_rule", "MU", win_start, win_end)["code"], "INVALID_INPUT")
        self.assertEqual(svc.run_backtest("trend_or_volume_anomaly", "MU", win_end, win_start)["code"], "INVALID_INPUT")
        self.assertEqual(svc.run_backtest("trend_or_volume_anomaly", "MU", "bad-date", win_end)["code"], "INVALID_INPUT")
        self.assertEqual(svc.run_backtest("trend_or_volume_anomaly", "BAD$TICKER", win_start, win_end)["code"], "INVALID_INPUT")

    def test_query_local_vault_refuses_non_local_callers(self) -> None:
        vault_calls: list[dict[str, object]] = []

        def fake_vault(**kwargs):
            vault_calls.append(kwargs)
            return {"ok": True, "found": True, "answer": "leak", "citations": [], "cloud_blocked": True}

        svc = CortexCoreMCP(conn=self.conn, config=self.config, vault_querier=fake_vault)

        non_local_cases = [
            ("100.113.122.75", "stdio"),   # Tailscale IP must be refused
            ("203.0.113.10", "stdio"),     # Public IP must be refused
            ("192.168.1.50", "stdio"),     # LAN RFC1918 IP must be refused
            ("remote", "stdio"),           # Hostname other than loopback must be refused
            ("127.0.0.1", "http"),         # Non-local transport must be refused
            ("127.0.0.1", "sse"),          # SSE transport must be refused
            ("127.0.0.1", "streamable-http"),
            ("", "stdio"),
        ]
        for host, transport in non_local_cases:
            self.assertFalse(is_local_mcp_caller(host, transport))
            res = svc.query_local_vault("medical records", caller_host=host, transport=transport)
            self.assertFalse(res["ok"])
            self.assertEqual(res["code"], "VAULT_NON_LOCAL_REFUSED")
            self.assertIsNone(res["data"])
            self.assertEqual(res["confidence"], "none")
            self.assertIn("local-only", res["missing_reason"])

        # Bound remote service must also refuse even via default args
        remote_svc = CortexCoreMCP(
            conn=self.conn,
            config=self.config,
            vault_querier=fake_vault,
            caller_host="100.113.122.75",
            transport="http",
        )
        remote_res = remote_svc.query_local_vault("medical records")
        self.assertEqual(remote_res["code"], "VAULT_NON_LOCAL_REFUSED")
        self.assertEqual(vault_calls, [])

    def test_query_local_vault_allows_loopback_stdio_and_blocks_cloud(self) -> None:
        captured: list[dict[str, object]] = []

        def fake_vault(**kwargs):
            captured.append(kwargs)
            return {
                "ok": True,
                "found": True,
                "answer": "Deductible is $1,500 [plan.pdf — page 2]",
                "citations": [{"file": "plan.pdf", "location": "page 2", "score": 0.91, "excerpt": "Deductible $1,500"}],
                "model_used": "gemma4:26b",
                "cloud_blocked": True,
            }

        svc = CortexCoreMCP(conn=self.conn, config=self.config, vault_querier=fake_vault)
        for host in ("127.0.0.1", "localhost", "::1"):
            self.assertTrue(is_local_mcp_caller(host, "stdio"))
            res = svc.query_local_vault("deductible amount", caller_host=host, transport="stdio")
            self.assertTrue(res["ok"])
            self.assertEqual(res["code"], "OK")
            self.assertTrue(res["data"]["found"])
            self.assertTrue(res["data"]["cloud_blocked"])
            self.assertEqual(len(res["data"]["citations"]), 1)

        self.assertEqual(len(captured), 3)
        for call in captured:
            self.assertFalse(call["allow_cloud_fallback"])
            self.assertIsNone(call["cloud_fn"])

        def exploding_vault(**kwargs):
            raise RuntimeError("sqlite disk error")

        err_svc = CortexCoreMCP(conn=self.conn, config=self.config, vault_querier=exploding_vault)
        err_res = err_svc.query_local_vault("deductible amount", caller_host="127.0.0.1", transport="stdio")
        self.assertFalse(err_res["ok"])
        self.assertEqual(err_res["code"], "UPSTREAM_ERROR")
        self.assertIsNone(err_res["data"])
        self.assertIn("sqlite disk error", err_res["missing_reason"])

    def test_official_mcp_sdk_registers_all_five_tools(self) -> None:
        svc = CortexCoreMCP(
            conn=self.conn,
            config=self.config,
            health_collector=lambda ctx: {"status": "healthy", "timestamp_utc": "2026-12-06T12:00:00Z"},
            vault_querier=lambda **kwargs: {"ok": True, "found": False, "answer": "Not found.", "citations": [], "cloud_blocked": True},
        )
        server = create_mcp_server(svc)
        tools = asyncio.run(server.list_tools())
        registered_names = [t.name for t in tools]
        self.assertEqual(registered_names, list(MCP_TOOL_NAMES))
        for tool_def in tools:
            self.assertIsNotNone(tool_def.output_schema)
            self.assertTrue(tool_def.annotations.read_only_hint)

        # Invoke through official MCPServer.call_tool
        call_res = asyncio.run(server.call_tool("get_health", {}))
        self.assertFalse(bool(call_res.is_error))
        self.assertTrue(call_res.structured_content["ok"])
        self.assertEqual(call_res.structured_content["tool"], "get_health")

        # Non-local MCP server must refuse vault calls without letting client override caller_host
        remote_svc = CortexCoreMCP(
            conn=self.conn,
            config=self.config,
            caller_host="100.113.122.75",
            transport="http",
        )
        remote_server = create_mcp_server(remote_svc)
        vault_tool = next(t for t in asyncio.run(remote_server.list_tools()) if t.name == "query_local_vault")
        self.assertEqual(list((vault_tool.input_schema.get("properties") or {}).keys()), ["query"])
        vault_res = asyncio.run(remote_server.call_tool("query_local_vault", {"query": "test"}))
        self.assertEqual(vault_res.structured_content["code"], "VAULT_NON_LOCAL_REFUSED")

    def test_b5_decision_memo_enforces_think_false_and_json_mode(self) -> None:
        seen_calls: list[dict[str, object]] = []

        class RecordingOllama:
            def generate(self, **kwargs):
                seen_calls.append(kwargs)
                return type(
                    "Resp",
                    (),
                    {
                        "ok": True,
                        "model_used": "gemma4:26b",
                        "text": json.dumps({
                            "verdict": "wait",
                            "observation": "MU pulled back 14% with positive FCF.",
                            "evidence": ["RSI=31.0", "FCF>0"],
                            "counterevidence": ["Macro yield volatility"],
                            "market_context": "sector_wide",
                            "buffett_way_8_tests": {"score": 5, "tests": [{"name": "Positive FCF", "assessment": "pass"}]},
                            "scenarios": {"bull": "Rebound", "base": "Range", "bear": "Margin compression"},
                            "invalidation": "Two consecutive quarters of negative FCF",
                            "plain_language_context": "MU dipped toward oversold levels while cash flow remained positive.",
                            "next_action": "monitor",
                            "confidence_basis": "Complete OHLCV and XBRL snapshot",
                        }),
                    },
                )()

        snap = {
            "symbol": "MU",
            "data_quality": "complete",
            "missing_flags": [],
            "price_meta": {"price_source": "Stooq EoD CSV", "is_stale": False},
            "price_metrics": {"drawdown_52w_pct": 14.2, "rsi14": 31.0, "return_1d_pct": -4.4},
            "fundamentals": {"latest_filed_at": "2026-10-01", "roe_pct": 16.5, "fcf_ttm": 2500000000.0},
        }
        out = synthesize_local_decision_memo(RecordingOllama(), "MU", "value_drawdown_watch", "Drawdown triggered", snap)
        self.assertEqual(len(seen_calls), 1)
        self.assertTrue(seen_calls[0]["format_json"])
        self.assertFalse(seen_calls[0]["think"])
        self.assertFalse(seen_calls[0]["allow_cloud_fallback"])
        self.assertEqual(seen_calls[0]["data_scope"], "holdings")
        self.assertEqual(out["model_used"], "gemma4:26b")
        self.assertEqual(out["memo"]["verdict"], "wait")
        self.assertEqual(out["memo"]["next_action"], "monitor")
        self.assertEqual(out["memo"]["buffett_way_8_tests"]["score"], "5")


if __name__ == "__main__":
    unittest.main()
