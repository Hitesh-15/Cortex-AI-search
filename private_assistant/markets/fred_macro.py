"""Official FRED public-domain macroeconomic fetcher (requires FRED_API_KEY in .env)."""

from __future__ import annotations

import json
from typing import Any

from private_assistant.guardrails import format_error
from private_assistant.markets.http_client import MarketsHttpClient


PUBLIC_DOMAIN_FRED_SERIES: dict[str, str] = {
    "DGS10": "10-Year Treasury Constant Maturity Rate",
    "DGS2": "2-Year Treasury Constant Maturity Rate",
    "T10Y2Y": "10-Year minus 2-Year Treasury Spread",
    "FEDFUNDS": "Effective Federal Funds Rate",
    "CPIAUCSL": "Consumer Price Index (All Urban Consumers)",
    "UNRATE": "Unemployment Rate",
}


def _parse_fred_observations(raw_json: str | dict[str, Any]) -> list[dict[str, Any]]:
    data = json.loads(raw_json) if isinstance(raw_json, str) else (raw_json or {})
    obs = data.get("observations") or []
    cleaned: list[dict[str, Any]] = []
    for o in obs:
        if not isinstance(o, dict):
            continue
        val_raw = str(o.get("value") or "").strip()
        d_raw = str(o.get("date") or "").strip()[:10]
        if not val_raw or val_raw == "." or not d_raw:
            continue
        try:
            cleaned.append({"date": d_raw, "value": float(val_raw)})
        except ValueError:
            continue
    cleaned.sort(key=lambda r: r["date"])
    return cleaned


def fetch_fred_macro_snapshot(
    client: MarketsHttpClient,
    fred_api_key: str,
    series_ids: tuple[str, ...] | list[str] | None = None,
) -> dict[str, Any]:
    """Fetch public-domain Fed/Treasury/BLS series via FRED API without leaking API key in outputs."""
    clean_key = (fred_api_key or "").strip()
    if not clean_key or "replace" in clean_key.lower():
        return format_error(
            "FRED_API_KEY_MISSING",
            "FRED_API_KEY is missing in .env.",
            "Obtain a free FRED API key at fred.stlouisfed.org and set FRED_API_KEY in .env.",
        )

    targets = [s for s in (series_ids or list(PUBLIC_DOMAIN_FRED_SERIES.keys())) if s in PUBLIC_DOMAIN_FRED_SERIES]
    series_data: dict[str, dict[str, Any]] = {}
    errors: list[str] = []

    for sid in targets:
        url = (
            f"https://api.stlouisfed.org/fred/series/observations"
            f"?series_id={sid}&api_key={clean_key}&file_type=json&sort_order=desc&limit=10"
        )
        try:
            resp = client.get(url, provider="fred", purpose=f"fred_series_{sid}")
            code = int(getattr(resp, "status_code", 0) or 0)
            if code != 200:
                errors.append(f"{sid}: HTTP {code}")
                continue
            pts = _parse_fred_observations(getattr(resp, "text", "{}"))
            if not pts:
                errors.append(f"{sid}: empty observations")
                continue
            latest = pts[-1]
            prior = pts[-6] if len(pts) >= 6 else pts[0]
            series_data[sid] = {
                "title": PUBLIC_DOMAIN_FRED_SERIES[sid],
                "latest_value": latest["value"],
                "latest_date": latest["date"],
                "prior_value": prior["value"],
                "prior_date": prior["date"],
                "license_tier": "public_domain_us_gov",
                "source_url": f"https://fred.stlouisfed.org/series/{sid}",
            }
        except Exception as exc:
            errors.append(f"{sid}: {exc}")

    t10y2y = series_data.get("T10Y2Y")
    curve_flipped = False
    if t10y2y:
        curve_flipped = (t10y2y["prior_value"] < 0 <= t10y2y["latest_value"]) or (t10y2y["prior_value"] >= 0 > t10y2y["latest_value"])

    dgs10 = series_data.get("DGS10")
    y10_jump_bps = None
    if dgs10:
        y10_jump_bps = round((dgs10["latest_value"] - dgs10["prior_value"]) * 100.0, 1)

    dates = [v["latest_date"] for v in series_data.values() if v.get("latest_date")]
    return {
        "ok": bool(series_data),
        "license_tier": "public_domain_us_gov",
        "as_of_date": max(dates) if dates else "",
        "series": series_data,
        "t10y2y_flipped": curve_flipped,
        "yield_10y_weekly_jump_bps": y10_jump_bps,
        "source_url": "https://fred.stlouisfed.org",
        "errors": errors,
    }
