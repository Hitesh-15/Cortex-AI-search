"""Decision Attribution Ledger, Local Ollama Decision Memo, Alert Hygiene (5/day + 7d cooldown), & Sunday Self-Review."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from private_assistant.action_log import log_action
from private_assistant.advisor import BUFFETT_WAY_8_TESTS
from private_assistant.config import AppConfig
from private_assistant.db import _DB_LOCK, get_user_settings, utc_now_iso
from private_assistant.discord_alerts import send_discord_alert
from private_assistant.items import create_item
from private_assistant.markets.calendar_et import today_et_str
from private_assistant.ollama_client import OllamaClient
from private_assistant.scorecard import default_public_price_fetcher


PROMPT_VERSION = "7.4.0"
VALID_OLLAMA_VERDICTS = ("confirm", "veto", "wait", "insufficient_data")
VALID_NEXT_ACTIONS = ("ignore", "monitor", "research", "paper_test", "human_review")
VALID_HUMAN_ACTIONS = ("acted", "monitoring", "ignored", "rejected_noise")


def _parse_iso(ts: str) -> datetime:
    clean = (ts or "").strip()
    if clean.endswith("Z"):
        clean = clean[:-1] + "+00:00"
    dt = datetime.fromisoformat(clean)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _default_memo(ticker: str, rule_name: str, rule_reason: str, evidence_snapshot: dict[str, Any]) -> dict[str, Any]:
    dq = str(evidence_snapshot.get("data_quality") or "partial")
    default_verdict = "insufficient_data" if dq == "insufficient_data" else "wait"
    return {
        "verdict": default_verdict,
        "observation": rule_reason,
        "evidence": [rule_reason],
        "counterevidence": ["Verify peer valuations and macro regime before taking any action."],
        "market_context": "stock_specific",
        "buffett_way_8_tests": {
            "score": "N/A (verify SEC XBRL & moat durability)",
            "tests": [{"name": t, "assessment": "Review frozen fundamental snapshot"} for t in BUFFETT_WAY_8_TESTS],
        },
        "scenarios": {
            "bull": f"{ticker} sustains free cash flow growth and multiple expands.",
            "base": f"{ticker} tracks sector cash flow growth within normal volatility.",
            "bear": f"{ticker} margin compression or cyclical slowdown extends drawdown.",
        },
        "invalidation": f"Thesis is invalidated if TTM free cash flow turns negative or debt/equity rises sharply for {ticker}.",
        "plain_language_context": "Free cash flow is the cash left after paying operating bills and capital equipment—positive cash flow gives a business cushion during slowdowns.",
        "next_action": "monitor" if dq != "insufficient_data" else "ignore",
        "confidence_basis": f"Grounded on local snapshot with data_quality={dq}.",
    }


def _build_compact_memo_evidence(evidence_snapshot: dict[str, Any], max_chars: int = 1800) -> tuple[dict[str, Any], str]:
    """Distill a full evidence snapshot into high-signal scalar metrics within a bounded prompt budget."""
    pm = evidence_snapshot.get("price_metrics") or {}
    pmeta = evidence_snapshot.get("price_meta") or {}
    fund = evidence_snapshot.get("fundamentals") or {}
    ins = evidence_snapshot.get("insider_summary") or {}
    macro = evidence_snapshot.get("macro") or {}
    series = macro.get("series") or {}

    compact: dict[str, Any] = {
        "symbol": evidence_snapshot.get("symbol"),
        "is_peer_only": bool(evidence_snapshot.get("is_peer_only")),
        "data_quality": evidence_snapshot.get("data_quality") or "partial",
        "missing_flags": list(evidence_snapshot.get("missing_flags") or [])[:6],
        "price": {
            "close": pm.get("latest_close") if pm.get("latest_close") is not None else pmeta.get("latest_close"),
            "date": pm.get("latest_date") or pmeta.get("price_timestamp"),
            "source": pmeta.get("price_source"),
            "stale": bool(pmeta.get("is_stale")),
            "ret_1d_pct": pm.get("return_1d_pct"),
            "ret_5d_pct": pm.get("return_5d_pct"),
            "ret_20d_pct": pm.get("return_20d_pct"),
            "drawdown_52w_pct": pm.get("drawdown_52w_pct"),
            "rsi14": pm.get("rsi14"),
            "sma50": pm.get("sma50"),
            "sma200": pm.get("sma200"),
            "vol_ratio": pm.get("volume_ratio"),
            "atr14_pct": pm.get("atr14_pct"),
        },
        "fundamentals": {
            "filed": fund.get("latest_filed_at"),
            "roe_pct": fund.get("roe_pct"),
            "fcf_ttm": fund.get("fcf_ttm"),
            "op_margin_pct": fund.get("operating_margin_pct"),
            "debt_to_equity": fund.get("debt_to_equity"),
        } if fund else {},
        "insiders": {
            "open_market_buy_usd": ins.get("open_market_buy_usd"),
            "distinct_buyers_14d": ins.get("distinct_buyers_14d"),
        } if ins else {},
        "macro": {
            "as_of": macro.get("as_of_date"),
            "t10y2y_flipped": macro.get("t10y2y_flipped"),
            "y10_jump_bps": macro.get("yield_10y_weekly_jump_bps"),
            "vix": macro.get("vix"),
            **{
                k: (series[k] or {}).get("latest_value")
                for k in ("DGS10", "T10Y2Y", "FEDFUNDS", "UNRATE")
                if isinstance(series.get(k), dict) and (series[k] or {}).get("latest_value") is not None
            },
        } if (macro or series) else {},
    }
    compact = {k: v for k, v in compact.items() if v not in (None, {}, []) or k in ("symbol", "data_quality")}
    encoded = json.dumps(compact, default=str, separators=(",", ":"))
    if len(encoded) > max_chars:
        compact.pop("missing_flags", None)
        encoded = json.dumps(compact, default=str, separators=(",", ":"))[:max_chars]
    return compact, encoded


def synthesize_local_decision_memo(
    ollama: OllamaClient | None,
    ticker: str,
    rule_name: str,
    rule_reason: str,
    evidence_snapshot: dict[str, Any],
) -> dict[str, Any]:
    """
    Level 2 Trigger-Only Local Ollama memo ($0.00, cloud permanently blocked).
    Always returns validated structured Decision Memo including Buffett score & plain-language context.
    """
    fallback = _default_memo(ticker, rule_name, rule_reason, evidence_snapshot)
    if ollama is None:
        return {"ok": True, "model_used": "deterministic_fallback", "memo": fallback, "compact_evidence_chars": 0, "fallback_reason": "no_ollama_client"}

    _, compact_json = _build_compact_memo_evidence(evidence_snapshot, max_chars=1800)
    system = (
        "You are Cortex Markets Local Analyst running offline on Ollama. "
        "NEVER recommend automatic orders. Based ONLY on the frozen numerical snapshot below, "
        "output strictly valid JSON with keys: verdict (confirm|veto|wait|insufficient_data), "
        "observation, evidence (list), counterevidence (list), market_context (stock_specific|sector_wide|macro_driven), "
        "buffett_way_8_tests ({score, tests:[{name, assessment}]}), scenarios ({bull, base, bear}), "
        "invalidation, plain_language_context (1 plain-English sentence), next_action (ignore|monitor|research|paper_test|human_review), confidence_basis."
    )
    prompt = f"Ticker: {ticker}\nTrigger Rule: {rule_name}\nObservation: {rule_reason}\n\nFrozen Evidence Snapshot:\n{compact_json}"
    res = ollama.generate(
        prompt=prompt,
        system_prompt=system,
        data_scope="holdings",
        allow_cloud_fallback=False,
        timeout=180.0,
        format_json=True,
        think=False,
    )
    if not res.ok:
        return {
            "ok": True,
            "model_used": "deterministic_fallback",
            "memo": fallback,
            "ollama_error": res.error,
            "compact_evidence_chars": len(compact_json),
            "fallback_reason": res.error or "ollama_unavailable",
        }

    raw = res.text.strip()
    start, end = raw.find("{"), raw.rfind("}")
    memo = dict(fallback)
    parsed_ok = False
    if 0 <= start < end:
        try:
            parsed = json.loads(raw[start : end + 1])
            if isinstance(parsed, dict):
                parsed_ok = True
                v = str(parsed.get("verdict") or "").strip().lower()
                if v in VALID_OLLAMA_VERDICTS:
                    memo["verdict"] = v
                act = str(parsed.get("next_action") or "").strip().lower()
                if act in VALID_NEXT_ACTIONS:
                    memo["next_action"] = act
                mc = str(parsed.get("market_context") or "").strip().lower()
                if mc in ("stock_specific", "sector_wide", "macro_driven"):
                    memo["market_context"] = mc
                for txt_key in ("observation", "invalidation", "plain_language_context", "confidence_basis"):
                    if parsed.get(txt_key):
                        memo[txt_key] = str(parsed[txt_key]).strip()
                for list_key in ("evidence", "counterevidence"):
                    if isinstance(parsed.get(list_key), list) and parsed[list_key]:
                        memo[list_key] = [str(x).strip() for x in parsed[list_key] if str(x).strip()][:5]
                if isinstance(parsed.get("scenarios"), dict):
                    memo["scenarios"] = {**memo["scenarios"], **{k: str(val) for k, val in parsed["scenarios"].items() if k in ("bull", "base", "bear") and val}}
                if isinstance(parsed.get("buffett_way_8_tests"), dict):
                    bw = parsed["buffett_way_8_tests"]
                    memo["buffett_way_8_tests"] = {
                        "score": str(bw.get("score") or memo["buffett_way_8_tests"]["score"]),
                        "tests": bw["tests"] if isinstance(bw.get("tests"), list) and len(bw["tests"]) >= 1 else memo["buffett_way_8_tests"]["tests"],
                    }
        except Exception:
            pass
    if evidence_snapshot.get("data_quality") == "insufficient_data":
        memo["verdict"] = "insufficient_data"
    out = {"ok": True, "model_used": res.model_used, "memo": memo, "compact_evidence_chars": len(compact_json)}
    if not parsed_ok:
        out["fallback_reason"] = "non_json_response"
    return out


def record_signal_event(
    conn: sqlite3.Connection,
    user_id: str,
    ticker: str,
    rule_name: str,
    rule_version: str,
    rule_verdict: str,
    price_at_event: float | None,
    price_source: str,
    price_timestamp: str,
    spy_price_at_event: float | None,
    data_quality: str,
    evidence_snapshot: dict[str, Any],
    ollama_verdict: str,
    ollama_model: str,
    ollama_memo: dict[str, Any],
    cloud_verdict: str | None = None,
    cloud_model: str | None = None,
    cloud_cost_usd: float | None = None,
    cloud_memo: dict[str, Any] | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """Insert immutable frozen event row into signal_attribution_ledger."""
    ev_id = f"sig_{uuid.uuid4().hex[:14]}"
    ts = (created_at or "").strip() or utc_now_iso()
    verdict = ollama_verdict if ollama_verdict in VALID_OLLAMA_VERDICTS else "wait"
    dq = data_quality if data_quality in ("complete", "partial", "insufficient_data") else "partial"
    with _DB_LOCK:
        conn.execute(
            """
            INSERT INTO signal_attribution_ledger(
                id, user_id, created_at, ticker, rule_name, rule_version, prompt_version,
                price_at_event, price_source, price_timestamp, spy_price_at_event, data_quality,
                evidence_snapshot_json, rule_verdict, ollama_verdict, ollama_model, ollama_memo_json,
                cloud_verdict, cloud_model, cloud_cost_usd, cloud_memo_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ev_id,
                user_id,
                ts,
                ticker.strip().upper(),
                rule_name.strip(),
                rule_version,
                PROMPT_VERSION,
                float(price_at_event) if price_at_event is not None else None,
                price_source or "unknown",
                price_timestamp or ts[:10],
                float(spy_price_at_event) if spy_price_at_event is not None else None,
                dq,
                json.dumps(evidence_snapshot, default=str),
                rule_verdict,
                verdict,
                ollama_model,
                json.dumps(ollama_memo, default=str),
                cloud_verdict,
                cloud_model,
                float(cloud_cost_usd) if cloud_cost_usd is not None else None,
                json.dumps(cloud_memo, default=str) if cloud_memo is not None else None,
            ),
        )
        conn.commit()
    return dict(conn.execute("SELECT * FROM signal_attribution_ledger WHERE id = ?", (ev_id,)).fetchone())


def record_human_feedback(
    conn: sqlite3.Connection,
    event_id: str,
    user_id: str,
    human_action: str,
    useful_flag: bool,
    changed_my_mind: bool = False,
    scorecard_id: str = "",
) -> dict[str, Any]:
    eid = (event_id or "").strip()
    if not eid:
        raise ValueError("event_id is required.")
    act = (human_action or "").strip().lower()
    if act not in VALID_HUMAN_ACTIONS:
        raise ValueError(f"human_action must be one of {VALID_HUMAN_ACTIONS}, got `{human_action}`.")
    owner_row = conn.execute(
        "SELECT 1 FROM signal_attribution_ledger WHERE id = ? AND user_id = ?",
        (eid, user_id),
    ).fetchone()
    if not owner_row:
        raise ValueError(f"Signal event `{eid}` not found for user.")
    now = utc_now_iso()
    with _DB_LOCK:
        conn.execute(
            """
            INSERT INTO signal_human_feedback(event_id, user_id, reviewed_at, human_action, useful_flag, changed_my_mind, scorecard_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(event_id) DO UPDATE SET
                reviewed_at = excluded.reviewed_at,
                human_action = excluded.human_action,
                useful_flag = excluded.useful_flag,
                changed_my_mind = excluded.changed_my_mind,
                scorecard_id = excluded.scorecard_id
            """,
            (eid, user_id, now, act, 1 if useful_flag else 0, 1 if changed_my_mind else 0, scorecard_id.strip()),
        )
        conn.commit()
    return dict(conn.execute("SELECT * FROM signal_human_feedback WHERE event_id = ?", (eid,)).fetchone())


def list_signal_events(
    conn: sqlite3.Connection,
    user_id: str,
    limit: int = 25,
    ticker: str | None = None,
) -> list[dict[str, Any]]:
    """List frozen signal ledger events for user_id joined with human feedback & 30/90/180d evaluations."""
    safe_limit = max(1, min(100, int(limit or 25)))
    sym_filter = (ticker or "").strip().upper()
    params: list[Any] = [user_id]
    sql = """
        SELECT l.id, l.created_at, l.ticker, l.rule_name, l.rule_version, l.prompt_version,
               l.price_at_event, l.price_source, l.price_timestamp, l.spy_price_at_event,
               l.data_quality, l.rule_verdict, l.ollama_verdict, l.ollama_model, l.ollama_memo_json,
               l.cloud_verdict, l.cloud_model, l.cloud_cost_usd,
               f.human_action, f.useful_flag, f.changed_my_mind, f.reviewed_at
        FROM signal_attribution_ledger l
        LEFT JOIN signal_human_feedback f ON f.event_id = l.id AND f.user_id = l.user_id
        WHERE l.user_id = ?
    """
    if sym_filter:
        sql += " AND l.ticker = ?"
        params.append(sym_filter)
    sql += " ORDER BY l.created_at DESC LIMIT ?"
    params.append(safe_limit)

    rows = conn.execute(sql, tuple(params)).fetchall()
    event_ids = [str(r["id"]) for r in rows]
    evals_by_id: dict[str, list[dict[str, Any]]] = {}
    if event_ids:
        placeholders = ",".join("?" for _ in event_ids)
        eval_rows = conn.execute(
            f"""
            SELECT event_id, horizon_days, evaluated_at, asset_price, spy_price,
                   asset_return_pct, spy_return_pct, alpha_vs_spy_pct
            FROM signal_attribution_evaluations
            WHERE event_id IN ({placeholders})
            ORDER BY horizon_days ASC
            """,
            tuple(event_ids),
        ).fetchall()
        for er in eval_rows:
            evals_by_id.setdefault(str(er["event_id"]), []).append(dict(er))

    out: list[dict[str, Any]] = []
    for r in rows:
        try:
            memo = json.loads(r["ollama_memo_json"] or "{}")
            if not isinstance(memo, dict):
                memo = {}
        except Exception:
            memo = {}
        out.append({
            "id": r["id"],
            "created_at": r["created_at"],
            "ticker": r["ticker"],
            "rule_name": r["rule_name"],
            "rule_version": r["rule_version"],
            "prompt_version": r["prompt_version"],
            "price_at_event": r["price_at_event"],
            "price_source": r["price_source"],
            "price_timestamp": r["price_timestamp"],
            "spy_price_at_event": r["spy_price_at_event"],
            "data_quality": r["data_quality"],
            "rule_verdict": r["rule_verdict"],
            "ollama_verdict": r["ollama_verdict"],
            "ollama_model": r["ollama_model"],
            "cloud_verdict": r["cloud_verdict"],
            "cloud_cost_usd": r["cloud_cost_usd"],
            "memo": memo,
            "human_action": r["human_action"],
            "useful_flag": (bool(r["useful_flag"]) if r["useful_flag"] is not None else None),
            "changed_my_mind": (bool(r["changed_my_mind"]) if r["changed_my_mind"] is not None else None),
            "reviewed_at": r["reviewed_at"],
            "evaluations": evals_by_id.get(str(r["id"]), []),
        })
    return out


def dispatch_market_alert_with_hygiene(
    conn: sqlite3.Connection,
    config: AppConfig,
    user_id: str,
    ticker: str,
    rule_name: str,
    title: str,
    memo: dict[str, Any],
    source_url: str,
    data_timestamp: str,
    max_alerts_per_day: int | None = None,
    cooldown_days: int | None = None,
    now_dt: datetime | None = None,
    http_post: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Enforce <= 5 alerts/day (excess routes to digest), 7-day cooldown per ticker+rule, and source_url+timestamp."""
    src = (source_url or "").strip()
    ts_data = (data_timestamp or "").strip()
    if not src or not ts_data:
        return {"ok": False, "routed_to": "suppressed", "reason": "Missing required source_url or data_timestamp."}

    cur_utc = (now_dt or datetime.now(timezone.utc)).astimezone(timezone.utc)
    day_et = today_et_str(cur_utc)
    max_day = int(max_alerts_per_day if max_alerts_per_day is not None else config.markets_max_alerts_per_day)
    cd_days = int(cooldown_days if cooldown_days is not None else config.markets_cooldown_days)
    sym = ticker.strip().upper()

    cutoff_iso = (cur_utc - timedelta(days=cd_days)).isoformat(timespec="seconds").replace("+00:00", "Z")
    prev_row = conn.execute(
        """
        SELECT created_at FROM markets_alert_log
        WHERE user_id = ? AND ticker = ? AND rule_name = ? AND routed_to IN ('discord', 'digest') AND created_at >= ?
        ORDER BY created_at DESC LIMIT 1
        """,
        (user_id, sym, rule_name, cutoff_iso),
    ).fetchone()
    if prev_row is not None:
        return {"ok": True, "sent": False, "routed_to": "suppressed", "reason": f"{cd_days}d cooldown active for {sym}/{rule_name}."}

    sent_today = conn.execute(
        "SELECT COUNT(*) FROM markets_alert_log WHERE user_id = ? AND day_et = ? AND routed_to = 'discord'",
        (user_id, day_et),
    ).fetchone()[0]

    bw_score = ((memo.get("buffett_way_8_tests") or {}).get("score")) or "N/A"
    summary_text = (
        f"[{str(memo.get('verdict') or 'wait').upper()} | Buffett: {bw_score}] "
        f"{memo.get('observation', '')} "
        f"Context: {memo.get('plain_language_context', '')} "
        f"(Data as of: {ts_data})"
    )
    item = create_item(
        conn,
        user_id=user_id,
        item_type="market_signal",
        title=title,
        summary=summary_text,
        tag="market-signal",
        source_url=src,
        metadata={"ticker": sym, "rule_name": rule_name, "data_timestamp": ts_data, "memo": memo},
    )

    alert_id = f"mal_{uuid.uuid4().hex[:14]}"
    now_iso = cur_utc.isoformat(timespec="seconds").replace("+00:00", "Z")
    if int(sent_today) >= max_day:
        with _DB_LOCK:
            conn.execute(
                "INSERT INTO markets_alert_log(id, user_id, ticker, rule_name, day_et, routed_to, source_url, data_timestamp, created_at) VALUES (?, ?, ?, ?, ?, 'digest', ?, ?, ?)",
                (alert_id, user_id, sym, rule_name, day_et, src, ts_data, now_iso),
            )
            conn.commit()
        return {"ok": True, "sent": False, "routed_to": "digest", "item_id": item["id"], "reason": f"Daily Discord cap ({max_day}/day) reached; routed to daily digest."}

    settings = get_user_settings(conn, user_id)
    webhook = settings.get("discord_webhook_url") or config.discord_webhook_url
    d_res = send_discord_alert(
        webhook_url=webhook,
        item_id=item["id"],
        title=title,
        summary=summary_text,
        tag="market-signal",
        base_url=config.tailscale_base_url,
        source_url=src,
        http_post=http_post,
    )
    routed = "discord" if d_res.get("sent") else "digest"
    with _DB_LOCK:
        conn.execute(
            "INSERT INTO markets_alert_log(id, user_id, ticker, rule_name, day_et, routed_to, source_url, data_timestamp, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (alert_id, user_id, sym, rule_name, day_et, routed, src, ts_data, now_iso),
        )
        conn.commit()
    return {"ok": True, "sent": bool(d_res.get("sent")), "routed_to": routed, "item_id": item["id"], "discord": d_res}


def evaluate_attribution_outcomes(
    conn: sqlite3.Connection,
    user_id: str,
    price_fetcher: Callable[[str], dict[str, Any]] | None = None,
    horizons: tuple[int, ...] = (30, 90, 180),
    as_of: str | None = None,
) -> dict[str, Any]:
    """Counterfactual scoring comparing Rule-Only vs. Rule+Ollama Confirm vs. Ollama Veto vs. Cloud vs. Human."""
    fetcher = price_fetcher or default_public_price_fetcher
    now_dt = _parse_iso(as_of) if as_of else datetime.now(timezone.utc)
    rows = conn.execute("SELECT * FROM signal_attribution_ledger WHERE user_id = ? ORDER BY created_at DESC", (user_id,)).fetchall()

    newly_scored = 0
    for r in rows:
        if r["price_at_event"] is None or float(r["price_at_event"]) <= 0:
            continue
        created_dt = _parse_iso(r["created_at"])
        elapsed_days = (now_dt - created_dt).total_seconds() / 86400.0
        for h in horizons:
            if elapsed_days < h:
                continue
            done = conn.execute(
                "SELECT 1 FROM signal_attribution_evaluations WHERE event_id = ? AND horizon_days = ?",
                (r["id"], h),
            ).fetchone()
            if done:
                continue
            try:
                asset_q = fetcher(r["ticker"])
                spy_q = fetcher("SPY")
                ap = float(asset_q["price"])
                sp = float(spy_q["price"])
            except Exception:
                continue
            base_a = float(r["price_at_event"])
            base_s = float(r["spy_price_at_event"] or sp)
            a_ret = ((ap - base_a) / base_a) * 100.0
            s_ret = ((sp - base_s) / base_s) * 100.0 if base_s > 0 else 0.0
            alpha = a_ret - s_ret
            with _DB_LOCK:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO signal_attribution_evaluations(
                        id, event_id, horizon_days, evaluated_at, asset_price, spy_price,
                        asset_return_pct, spy_return_pct, alpha_vs_spy_pct
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (f"sae_{uuid.uuid4().hex[:14]}", r["id"], h, now_dt.isoformat(timespec="seconds").replace("+00:00", "Z"), ap, sp, round(a_ret, 3), round(s_ret, 3), round(alpha, 3)),
                )
                conn.commit()
            newly_scored += 1

    # Aggregate counterfactual stats
    eval_rows = conn.execute(
        """
        SELECT l.id, l.rule_name, l.rule_verdict, l.ollama_verdict, l.cloud_verdict, l.cloud_cost_usd,
               e.horizon_days, e.alpha_vs_spy_pct, f.useful_flag, f.human_action
        FROM signal_attribution_ledger l
        LEFT JOIN signal_attribution_evaluations e ON e.event_id = l.id
        LEFT JOIN signal_human_feedback f ON f.event_id = l.id
        WHERE l.user_id = ?
        """,
        (user_id,),
    ).fetchall()

    def _avg(vals: list[float]) -> float | None:
        return round(sum(vals) / len(vals), 2) if vals else None

    rule_alphas: list[float] = []
    ollama_confirm_alphas: list[float] = []
    ollama_veto_alphas: list[float] = []
    cloud_confirm_alphas: list[float] = []
    rule_stats: dict[str, dict[str, Any]] = {}
    feedback_rows: list[int] = []
    seen_fb: set[str] = set()
    total_cloud_cost = 0.0
    seen_cost: set[str] = set()

    for er in eval_rows:
        eid = er["id"]
        if eid not in seen_fb and er["useful_flag"] is not None:
            seen_fb.add(eid)
            feedback_rows.append(int(er["useful_flag"]))
        if eid not in seen_cost and er["cloud_cost_usd"] is not None:
            seen_cost.add(eid)
            total_cloud_cost += float(er["cloud_cost_usd"])

        rname = er["rule_name"]
        rs = rule_stats.setdefault(rname, {"events": 0, "evals": 0, "alphas": [], "useful_count": 0, "noise_count": 0, "_seen": set()})
        if eid not in rs["_seen"]:
            rs["_seen"].add(eid)
            rs["events"] += 1
            if er["useful_flag"] == 1:
                rs["useful_count"] += 1
            elif er["useful_flag"] == 0:
                rs["noise_count"] += 1

        if er["alpha_vs_spy_pct"] is not None:
            a = float(er["alpha_vs_spy_pct"])
            rs["evals"] += 1
            rs["alphas"].append(a)
            if er["rule_verdict"] == "buy_watch":
                rule_alphas.append(a)
                if er["ollama_verdict"] == "confirm":
                    ollama_confirm_alphas.append(a)
                elif er["ollama_verdict"] == "veto":
                    ollama_veto_alphas.append(a)
                if er["cloud_verdict"] == "confirm":
                    cloud_confirm_alphas.append(a)

    by_rule = []
    for rname, rs in rule_stats.items():
        rated = rs["useful_count"] + rs["noise_count"]
        noise_pct = round((rs["noise_count"] / rated) * 100.0, 1) if rated else None
        by_rule.append({
            "rule_name": rname,
            "events": rs["events"],
            "evals": rs["evals"],
            "avg_alpha_vs_spy_pct": _avg(rs["alphas"]),
            "noise_rate_pct": noise_pct,
        })
    by_rule.sort(key=lambda x: (-(x["noise_rate_pct"] if x["noise_rate_pct"] is not None else -1.0), x["avg_alpha_vs_spy_pct"] or 0.0))

    useful_rate_pct = round((sum(feedback_rows) / len(feedback_rows)) * 100.0, 1) if feedback_rows else None
    veto_accuracy_pct = round((sum(1 for a in ollama_veto_alphas if a < 0) / len(ollama_veto_alphas)) * 100.0, 1) if ollama_veto_alphas else None
    return {
        "ok": True,
        "newly_scored": newly_scored,
        "total_events": len(rows),
        "rule_only_avg_alpha_pct": _avg(rule_alphas),
        "ollama_confirm_avg_alpha_pct": _avg(ollama_confirm_alphas),
        "ollama_veto_avg_alpha_pct": _avg(ollama_veto_alphas),
        "ollama_veto_accuracy_pct": veto_accuracy_pct,
        "cloud_confirm_avg_alpha_pct": _avg(cloud_confirm_alphas),
        "total_cloud_cost_usd": round(total_cloud_cost, 4),
        "useful_rate_pct": useful_rate_pct,
        "by_rule": by_rule,
    }


def run_weekly_self_review(
    conn: sqlite3.Connection,
    config: AppConfig,
    user_id: str,
    price_fetcher: Callable[[str], dict[str, Any]] | None = None,
    http_post: Callable[..., Any] | None = None,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Sunday 6 PM ET review scoring 30/90d outcomes vs SPY and ranking the noisiest rules."""
    summary = evaluate_attribution_outcomes(conn, user_id, price_fetcher=price_fetcher, horizons=(30, 90), as_of=as_of)
    by_rule = summary.get("by_rule") or []
    noisiest = [r for r in by_rule if (r.get("noise_rate_pct") or 0) >= 50.0 or (r.get("avg_alpha_vs_spy_pct") is not None and r["avg_alpha_vs_spy_pct"] < 0)]
    top_noisy_txt = ", ".join(
        f"{r['rule_name']} (noise={r['noise_rate_pct']}%, alpha={r['avg_alpha_vs_spy_pct']}%)"
        for r in (noisiest[:3] or by_rule[:3])
    ) or "No evaluated rules yet"

    review_txt = (
        f"Weekly Self-Review: {summary['total_events']} tracked events | "
        f"Rule-Only Alpha={summary['rule_only_avg_alpha_pct']}% | "
        f"Ollama Confirm Alpha={summary['ollama_confirm_avg_alpha_pct']}% | "
        f"Veto Accuracy={summary['ollama_veto_accuracy_pct']}% | "
        f"Noisiest/Weakest Rules: {top_noisy_txt}"
    )
    now_iso = utc_now_iso()
    day_et = today_et_str()
    dig_id = f"dig_{uuid.uuid4().hex[:14]}"
    with _DB_LOCK:
        conn.execute(
            "INSERT INTO markets_digests(id, day_et, job_name, payload_json, created_at) VALUES (?, ?, 'weekly_review', ?, ?)",
            (dig_id, day_et, json.dumps({**summary, "noisiest_rules": noisiest, "summary_text": review_txt}), now_iso),
        )
        conn.commit()

    item = create_item(conn, user_id=user_id, item_type="markets_weekly_review", title="Sunday Markets Self-Review", summary=review_txt, tag="market-review", source_url="", metadata=summary)
    settings = get_user_settings(conn, user_id)
    webhook = settings.get("discord_webhook_url") or config.discord_webhook_url
    alert_res = send_discord_alert(webhook_url=webhook, item_id=item["id"], title="Sunday Markets Self-Review", summary=review_txt, tag="market-review", base_url=config.tailscale_base_url, http_post=http_post)
    log_action(conn, user_id, "markets_weekly_review", "weekly_review", "success", review_txt)
    return {"ok": True, "digest_id": dig_id, "item_id": item["id"], "summary": summary, "noisiest_rules": noisiest, "alert": alert_res}
