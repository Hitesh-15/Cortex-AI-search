"""Isolated MarketsWorker with kill switch, NYSE calendar, heartbeat catch-up, peer expansion & digest export."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from private_assistant.action_log import log_action
from private_assistant.config import AppConfig
from private_assistant.db import _DB_LOCK, get_user_settings, utc_now_iso
from private_assistant.discord_alerts import send_discord_alert
from private_assistant.guardrails import format_error
from private_assistant.items import create_item
from private_assistant.markets.attribution import (
    dispatch_market_alert_with_hygiene,
    record_signal_event,
    run_weekly_self_review,
    synthesize_local_decision_memo,
)
from private_assistant.markets.calendar_et import is_nyse_trading_day, is_sunday_self_review_due, next_nyse_trading_day, to_et, today_et_str
from private_assistant.markets.fred_macro import fetch_fred_macro_snapshot
from private_assistant.markets.http_client import MarketsCallCapExceeded, MarketsHttpClient
from private_assistant.markets.indicators import compute_snapshot_metrics, evaluate_deterministic_triggers, load_watchlist
from private_assistant.markets.prices import PriceProvider
from private_assistant.markets.sec_edgar import SecThrottle, fetch_sec_fundamentals, fetch_sec_recent_filings_and_form4
from private_assistant.ollama_client import OllamaClient


def record_heartbeat(
    conn: sqlite3.Connection,
    job_name: str,
    started_at: str,
    status: str,
    summary: str,
    next_expected_at: str = "",
) -> dict[str, Any]:
    finished_at = utc_now_iso()
    with _DB_LOCK:
        conn.execute(
            """
            INSERT INTO markets_heartbeats(job_name, started_at, finished_at, status, summary, next_expected_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (job_name, started_at, finished_at, status, summary[:300], next_expected_at),
        )
        conn.commit()
    return {"job_name": job_name, "started_at": started_at, "finished_at": finished_at, "status": status, "summary": summary, "next_expected_at": next_expected_at}


def get_latest_heartbeat(conn: sqlite3.Connection) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM markets_heartbeats ORDER BY id DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def get_latest_digest(conn: sqlite3.Connection, day_et: str | None = None) -> dict[str, Any] | None:
    if day_et:
        row = conn.execute("SELECT * FROM markets_digests WHERE day_et = ? ORDER BY created_at DESC LIMIT 1", (day_et,)).fetchone()
    else:
        row = conn.execute("SELECT * FROM markets_digests ORDER BY created_at DESC LIMIT 1").fetchone()
    if not row:
        return None
    d = dict(row)
    try:
        d["payload"] = json.loads(d.pop("payload_json") or "{}")
    except Exception:
        d["payload"] = {}
    return d


def check_missed_run_and_alert(
    conn: sqlite3.Connection,
    config: AppConfig,
    user_id: str,
    now_utc: datetime | None = None,
    max_late_hours: float = 2.0,
    http_post: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Alert via Discord if latest expected trading-day run is > 2 hours late."""
    if not config.markets_enabled:
        return {"ok": False, "late": False, "code": "MARKETS_DISABLED"}
    cur_utc = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if not is_nyse_trading_day(cur_utc):
        return {"ok": True, "late": False, "reason": "Non-trading day"}

    hb = get_latest_heartbeat(conn)
    if not hb or not hb.get("next_expected_at"):
        return {"ok": True, "late": False, "reason": "No prior next_expected_at recorded"}

    exp_raw = str(hb["next_expected_at"]).strip()
    if exp_raw.endswith("Z"):
        exp_raw = exp_raw[:-1] + "+00:00"
    try:
        exp_dt = datetime.fromisoformat(exp_raw)
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        else:
            exp_dt = exp_dt.astimezone(timezone.utc)
    except Exception:
        return {"ok": True, "late": False, "reason": "Invalid next_expected_at timestamp"}

    late_hours = (cur_utc - exp_dt).total_seconds() / 3600.0
    if late_hours <= max_late_hours:
        return {"ok": True, "late": False, "late_hours": round(late_hours, 2)}

    msg = f"Markets heartbeat overdue by {late_hours:.1f}h (last `{hb['job_name']}` expected next run at {hb['next_expected_at']}). Running wake catch-up."
    item = create_item(conn, user_id=user_id, item_type="markets_heartbeat_late", title="Cortex Markets Missed Scheduled Run", summary=msg, tag="market-heartbeat", source_url="")
    settings = get_user_settings(conn, user_id)
    webhook = settings.get("discord_webhook_url") or config.discord_webhook_url
    alert_res = send_discord_alert(webhook_url=webhook, item_id=item["id"], title="Cortex Markets Missed Run", summary=msg, tag="market-heartbeat", base_url=config.tailscale_base_url, http_post=http_post)
    log_action(conn, user_id, "markets_worker", "heartbeat_late", "warning", msg)
    return {"ok": True, "late": True, "late_hours": round(late_hours, 2), "item_id": item["id"], "alert": alert_res}


class MarketsWorker:
    """Fault-isolated, schedule-aware market scanner running strictly at $0.00 cloud spend."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        config: AppConfig,
        ollama: OllamaClient | None = None,
        http_client: MarketsHttpClient | None = None,
        price_provider: PriceProvider | None = None,
        http_post: Callable[..., Any] | None = None,
    ):
        self.conn = conn
        self.config = config
        self.ollama = ollama or OllamaClient(base_url=config.ollama_base_url, default_model=config.ollama_default_model)
        self.client = http_client or MarketsHttpClient(
            conn,
            max_calls_per_run=config.markets_max_calls_per_run,
            max_calls_per_day=config.markets_max_calls_per_day,
        )
        self.prices = price_provider or PriceProvider(self.client)
        self._http_post = http_post

    def _expand_watchlist_with_peers(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        wl = load_watchlist(self.config.markets_watchlist_path)
        items_by_sym: dict[str, dict[str, Any]] = {}
        for entry in wl.get("tickers") or []:
            sym = str(entry.get("symbol") or "").strip().upper()
            if not sym:
                continue
            items_by_sym[sym] = {
                "symbol": sym,
                "cik": str(entry.get("cik") or "").strip(),
                "peers": [str(p).strip().upper() for p in (entry.get("peers") or []) if str(p).strip()],
                "earnings_date": str(entry.get("earnings_date") or "").strip(),
                "is_peer_only": False,
            }
        # Auto-include competitor peers into the scan
        for base in list(items_by_sym.values()):
            for peer_sym in base["peers"]:
                if peer_sym not in items_by_sym:
                    items_by_sym[peer_sym] = {
                        "symbol": peer_sym,
                        "cik": "",
                        "peers": [],
                        "earnings_date": "",
                        "is_peer_only": True,
                        "peer_of": base["symbol"],
                    }
        return list(items_by_sym.values()), wl

    def run_job(
        self,
        job_name: str = "intraday_scan",
        user_id: str = "",
        force_non_trading: bool = False,
        now_dt: datetime | None = None,
        price_fetcher_for_review: Callable[[str], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        started_at = utc_now_iso()
        cur_utc = (now_dt or datetime.now(timezone.utc)).astimezone(timezone.utc)
        cur_et = to_et(cur_utc)
        target_uid = user_id or self._resolve_default_user_id()

        if not self.config.markets_enabled:
            res = format_error(
                "MARKETS_DISABLED",
                "Markets worker is disabled by MARKETS_ENABLED=false in .env.",
                "Set MARKETS_ENABLED=true in .env to enable scheduled market scanning.",
            )
            record_heartbeat(self.conn, job_name, started_at, "disabled", res["error"])
            return res

        if job_name == "weekly_review":
            if not force_non_trading and not is_sunday_self_review_due(cur_et, hour_et=18):
                record_heartbeat(self.conn, job_name, started_at, "skipped", "Weekly review only runs Sunday >= 18:00 ET.")
                return {"ok": True, "skipped": True, "reason": "Weekly review runs Sunday 6 PM ET."}
            rev = run_weekly_self_review(
                self.conn,
                self.config,
                target_uid,
                price_fetcher=price_fetcher_for_review,
                http_post=self._http_post,
                as_of=cur_utc.isoformat(timespec="seconds").replace("+00:00", "Z"),
            )
            nxt = (cur_utc + timedelta(days=7)).isoformat(timespec="seconds").replace("+00:00", "Z")
            record_heartbeat(self.conn, job_name, started_at, "ok", f"Weekly self-review completed ({rev['summary']['total_events']} events).", next_expected_at=nxt)
            return rev

        if not force_non_trading and not is_nyse_trading_day(cur_et):
            nxt_d = next_nyse_trading_day(cur_et.date())
            nxt_iso = f"{nxt_d.isoformat()}T14:00:00Z"
            record_heartbeat(self.conn, job_name, started_at, "skipped_holiday", f"Skipped non-trading day {cur_et.date().isoformat()}", next_expected_at=nxt_iso)
            return {"ok": True, "skipped": True, "reason": f"Non-trading day ({cur_et.date().isoformat()})"}

        watchlist_entries, wl_cfg = self._expand_watchlist_with_peers()
        thresholds = wl_cfg.get("thresholds") or {}
        as_of_d = cur_et.date()

        try:
            spy_series = self.prices.fetch_history("SPY", as_of_date=as_of_d)
        except MarketsCallCapExceeded as exc:
            record_heartbeat(self.conn, job_name, started_at, "cap_reached", str(exc))
            return {"ok": False, "code": "HTTP_CAP_REACHED", "error": str(exc)}

        macro_snap: dict[str, Any] = {}
        if self.config.fred_api_key:
            try:
                macro_snap = fetch_fred_macro_snapshot(self.client, self.config.fred_api_key)
            except MarketsCallCapExceeded:
                macro_snap = {"errors": ["HTTP cap reached"]}

        throttle = SecThrottle()
        events_created: list[dict[str, Any]] = []
        alerts_dispatched = 0
        digested_count = 0
        scanned_symbols: list[str] = []

        for entry in watchlist_entries:
            sym = entry["symbol"]
            scanned_symbols.append(sym)
            try:
                px = self.prices.fetch_history(sym, as_of_date=as_of_d)
            except MarketsCallCapExceeded:
                break

            metrics = compute_snapshot_metrics(px.bars)
            fund: dict[str, Any] = {}
            filings: list[dict[str, Any]] = []
            ins: dict[str, Any] = {}
            if entry.get("cik") and self.config.sec_user_agent_email:
                try:
                    fund = fetch_sec_fundamentals(self.client, entry["cik"], self.config.sec_user_agent_email, as_of_date=as_of_d, throttle=throttle)
                    rec = fetch_sec_recent_filings_and_form4(self.client, entry["cik"], self.config.sec_user_agent_email, lookback_days=7, as_of_date=as_of_d, throttle=throttle)
                    if rec.get("ok"):
                        filings = rec.get("primary_filings") or []
                        ins = rec.get("insider_summary") or {}
                except MarketsCallCapExceeded:
                    pass

            eval_res = evaluate_deterministic_triggers(
                sym,
                metrics,
                price_meta=px.to_dict(),
                fundamentals=fund if fund.get("ok") else {},
                insider_summary=ins,
                recent_filings=filings,
                earnings_date=entry.get("earnings_date") or "",
                macro=macro_snap if macro_snap.get("ok") else {},
                thresholds=thresholds,
                as_of_date=as_of_d,
            )

            for trig in eval_res["triggers"]:
                snapshot = {
                    "symbol": sym,
                    "is_peer_only": entry["is_peer_only"],
                    "peers": entry["peers"],
                    "data_quality": eval_res["data_quality"],
                    "missing_flags": eval_res["missing_flags"],
                    "price_metrics": metrics,
                    "price_meta": px.to_dict(),
                    "fundamentals": fund if fund.get("ok") else {},
                    "insider_summary": ins,
                    "macro": macro_snap if macro_snap.get("ok") else {},
                }
                memo_res = synthesize_local_decision_memo(self.ollama, sym, trig["rule_name"], trig["reason"], snapshot)
                memo = memo_res["memo"]
                ev_row = record_signal_event(
                    self.conn,
                    user_id=target_uid,
                    ticker=sym,
                    rule_name=trig["rule_name"],
                    rule_version=eval_res["rule_version"],
                    rule_verdict=trig["rule_verdict"],
                    price_at_event=px.latest_close,
                    price_source=px.price_source,
                    price_timestamp=px.price_timestamp or as_of_d.isoformat(),
                    spy_price_at_event=spy_series.latest_close,
                    data_quality=eval_res["data_quality"],
                    evidence_snapshot=snapshot,
                    ollama_verdict=memo["verdict"],
                    ollama_model=memo_res["model_used"],
                    ollama_memo=memo,
                    cloud_verdict=None,  # Automated runs NEVER invoke paid cloud AI
                    created_at=cur_utc.isoformat(timespec="seconds").replace("+00:00", "Z"),
                )
                al_res = dispatch_market_alert_with_hygiene(
                    self.conn,
                    self.config,
                    user_id=target_uid,
                    ticker=sym,
                    rule_name=trig["rule_name"],
                    title=f"{sym}: {trig['rule_name']}",
                    memo=memo,
                    source_url=trig["source_url"] or px.source_url or "https://www.sec.gov",
                    data_timestamp=trig["data_timestamp"] or px.price_timestamp or as_of_d.isoformat(),
                    max_alerts_per_day=int(thresholds.get("max_alerts_per_day") or self.config.markets_max_alerts_per_day),
                    cooldown_days=int(thresholds.get("cooldown_days") or self.config.markets_cooldown_days),
                    now_dt=cur_utc,
                    http_post=self._http_post,
                )
                if al_res.get("routed_to") == "discord":
                    alerts_dispatched += 1
                elif al_res.get("routed_to") == "digest":
                    digested_count += 1
                events_created.append({"event_id": ev_row["id"], "ticker": sym, "rule_name": trig["rule_name"], "ollama_verdict": memo["verdict"], "routed_to": al_res.get("routed_to")})

        day_et = today_et_str(cur_utc)
        digest_payload = {
            "day_et": day_et,
            "job_name": job_name,
            "generated_at": utc_now_iso(),
            "scanned_symbols": scanned_symbols,
            "events_count": len(events_created),
            "alerts_dispatched": alerts_dispatched,
            "routed_to_digest": digested_count,
            "macro": macro_snap if macro_snap.get("ok") else {},
            "events": events_created,
        }
        dig_id = f"dig_{uuid.uuid4().hex[:14]}"
        with _DB_LOCK:
            self.conn.execute(
                "INSERT INTO markets_digests(id, day_et, job_name, payload_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (dig_id, day_et, job_name, json.dumps(digest_payload, default=str), utc_now_iso()),
            )
            self.conn.commit()
        try:
            digest_file = self.config.db_path.parent / "markets_latest_digest.json"
            digest_file.write_text(json.dumps(digest_payload, indent=2, default=str), encoding="utf-8")
        except Exception:
            pass

        nxt_d = next_nyse_trading_day(cur_et.date())
        nxt_iso = f"{nxt_d.isoformat()}T14:00:00Z"
        summary_msg = f"Scanned {len(scanned_symbols)} symbols (incl. peers): {len(events_created)} trigger(s), {alerts_dispatched} Discord alert(s), {digested_count} digest item(s)."
        record_heartbeat(self.conn, job_name, started_at, "ok", summary_msg, next_expected_at=nxt_iso)
        log_action(self.conn, target_uid, "markets_worker", job_name, "success", summary_msg)
        return {"ok": True, "digest_id": dig_id, "summary": summary_msg, **digest_payload}

    def _resolve_default_user_id(self) -> str:
        row = self.conn.execute("SELECT user_id FROM users WHERE is_admin = 1 ORDER BY created_at ASC LIMIT 1").fetchone()
        if not row:
            row = self.conn.execute("SELECT user_id FROM users ORDER BY created_at ASC LIMIT 1").fetchone()
        return str(row["user_id"]) if row else "local_admin"
