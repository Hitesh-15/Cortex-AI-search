"""Official SEC EDGAR REST client (XBRL companyfacts, 10-K/10-Q/8-K, Form 4 P-buys, 13F diffs) with anti-look-ahead."""

from __future__ import annotations

import json
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from private_assistant.guardrails import format_error
from private_assistant.markets.http_client import MarketsHttpClient


SEC_MAX_REQ_PER_SEC = 8.0
_DEFAULT_MIN_INTERVAL = 1.0 / SEC_MAX_REQ_PER_SEC


class SecConfigError(ValueError):
    """Raised when SEC_USER_AGENT_EMAIL is missing or invalid."""


def build_sec_headers(user_agent_email: str) -> dict[str, str]:
    clean = (user_agent_email or "").strip()
    if not clean or "@" not in clean or "example.com" in clean.lower():
        raise SecConfigError("SEC_USER_AGENT_EMAIL is missing in .env (set your secondary email per SEC Fair Access policy).")
    return {
        "User-Agent": f"CortexResearch/7.4 ({clean})",
        "Accept": "application/json, application/xml, text/xml;q=0.9",
    }


def normalize_cik(cik: str | int) -> str:
    digits = "".join(ch for ch in str(cik or "") if ch.isdigit())
    if not digits:
        raise ValueError(f"Invalid CIK: {cik}")
    return digits.zfill(10)


class SecThrottle:
    """Enforces SEC Fair Access cap <= 8 requests/sec cleanly."""

    def __init__(
        self,
        min_interval_sec: float = _DEFAULT_MIN_INTERVAL,
        clock_fn: Callable[[], float] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ):
        self.min_interval_sec = max(0.0, float(min_interval_sec))
        self._clock = clock_fn or time.monotonic
        self._sleep = sleep_fn or time.sleep
        self._last_ts: float | None = None

    def wait(self) -> None:
        now = self._clock()
        if self._last_ts is not None:
            elapsed = now - self._last_ts
            if elapsed < self.min_interval_sec:
                self._sleep(self.min_interval_sec - elapsed)
        self._last_ts = self._clock()


def _latest_xbrl_fact(
    us_gaap: dict[str, Any],
    tag_names: tuple[str, ...],
    unit_key: str = "USD",
    as_of_date: date | None = None,
    require_annual_or_latest: bool = False,
) -> dict[str, Any] | None:
    cutoff = as_of_date.isoformat() if as_of_date else None
    candidates: list[dict[str, Any]] = []
    for tag in tag_names:
        node = us_gaap.get(tag)
        if not isinstance(node, dict):
            continue
        units = (node.get("units") or {}).get(unit_key) or []
        for item in units:
            if not isinstance(item, dict):
                continue
            val = item.get("val")
            filed = str(item.get("filed") or "").strip()[:10]
            if val is None or not filed:
                continue
            if cutoff and filed > cutoff:
                # Strict anti-look-ahead: never use facts filed after evaluation date
                continue
            form = str(item.get("form") or "").upper()
            if require_annual_or_latest and form not in ("10-K", "10-Q"):
                continue
            candidates.append(
                {
                    "tag": tag,
                    "val": float(val),
                    "filed": filed,
                    "end": str(item.get("end") or "")[:10],
                    "form": form,
                    "accn": str(item.get("accn") or ""),
                }
            )
    if not candidates:
        return None
    candidates.sort(key=lambda c: (c["end"], c["filed"]), reverse=True)
    return candidates[0]


def parse_companyfacts_json(
    raw_json: str | dict[str, Any],
    cik: str | int,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    data = json.loads(raw_json) if isinstance(raw_json, str) else (raw_json or {})
    us_gaap = ((data.get("facts") or {}).get("us-gaap")) or {}
    norm_cik = normalize_cik(cik)
    src_url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{norm_cik}.json"

    ocf = _latest_xbrl_fact(us_gaap, ("NetCashProvidedByUsedInOperatingActivities",), as_of_date=as_of_date)
    capex = _latest_xbrl_fact(us_gaap, ("PaymentsToAcquirePropertyPlantAndEquipment", "CapitalExpendituresIncurredButNotYetPaid"), as_of_date=as_of_date)
    net_inc = _latest_xbrl_fact(us_gaap, ("NetIncomeLoss",), as_of_date=as_of_date)
    equity = _latest_xbrl_fact(us_gaap, ("StockholdersEquity",), as_of_date=as_of_date)
    op_inc = _latest_xbrl_fact(us_gaap, ("OperatingIncomeLoss",), as_of_date=as_of_date)
    rev = _latest_xbrl_fact(
        us_gaap,
        ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet"),
        as_of_date=as_of_date,
    )
    debt = _latest_xbrl_fact(us_gaap, ("LongTermDebtNoncurrent", "LongTermDebt"), as_of_date=as_of_date)

    fcf_ttm = (ocf["val"] - abs(capex["val"])) if (ocf and capex) else (ocf["val"] if ocf else None)
    roe_pct = round((net_inc["val"] / equity["val"]) * 100.0, 2) if (net_inc and equity and equity["val"] > 0) else None
    op_margin_pct = round((op_inc["val"] / rev["val"]) * 100.0, 2) if (op_inc and rev and rev["val"] > 0) else None
    debt_to_equity = round((debt["val"] / equity["val"]), 2) if (debt and equity and equity["val"] > 0) else None

    filed_dates = [f["filed"] for f in (ocf, capex, net_inc, equity, op_inc, rev, debt) if f and f.get("filed")]
    latest_filed = max(filed_dates) if filed_dates else ""

    return {
        "ok": True,
        "cik": norm_cik,
        "license_tier": "public_domain_us_gov",
        "source_url": src_url,
        "latest_filed_at": latest_filed,
        "ocf_ttm": ocf["val"] if ocf else None,
        "capex_ttm": abs(capex["val"]) if capex else None,
        "fcf_ttm": fcf_ttm,
        "net_income": net_inc["val"] if net_inc else None,
        "stockholders_equity": equity["val"] if equity else None,
        "roe_pct": roe_pct,
        "operating_margin_pct": op_margin_pct,
        "debt_to_equity": debt_to_equity,
    }


def fetch_sec_fundamentals(
    client: MarketsHttpClient,
    cik: str | int,
    user_agent_email: str,
    as_of_date: date | None = None,
    throttle: SecThrottle | None = None,
) -> dict[str, Any]:
    try:
        headers = build_sec_headers(user_agent_email)
    except SecConfigError as exc:
        return format_error("SEC_EMAIL_REQUIRED", str(exc), "Set SEC_USER_AGENT_EMAIL to your secondary email in .env.")
    norm_cik = normalize_cik(cik)
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{norm_cik}.json"
    if throttle:
        throttle.wait()
    resp = client.get(url, provider="sec_edgar", purpose="sec_xbrl_facts", headers=headers)
    if int(getattr(resp, "status_code", 0) or 0) != 200:
        return format_error(
            "SEC_HTTP_ERROR",
            f"SEC companyfacts returned HTTP {getattr(resp, 'status_code', 0)} for CIK {norm_cik}.",
            "Verify CIK and SEC_USER_AGENT_EMAIL in .env.",
        )
    return parse_companyfacts_json(getattr(resp, "text", "{}"), norm_cik, as_of_date=as_of_date)


def parse_form4_open_market_buys(xml_text: str, source_url: str = "", filed_at: str = "") -> list[dict[str, Any]]:
    """Extract strictly open-market purchases (`transactionCode == 'P'`) from Form 4 XML."""
    buys: list[dict[str, Any]] = []
    if not (xml_text or "").strip():
        return buys
    root = ET.fromstring(xml_text)
    owner = (root.findtext(".//rptOwnerName") or "Insider").strip()
    is_officer = (root.findtext(".//isOfficer") or "0").strip() in ("1", "true", "True")
    is_director = (root.findtext(".//isDirector") or "0").strip() in ("1", "true", "True")

    for tx in root.findall(".//nonDerivativeTransaction"):
        code = (tx.findtext(".//transactionCoding/transactionCode") or "").strip().upper()
        if code != "P":
            # Exclude awards (A), option exercises (M), gifts (G), sales (S), tax withholding (F)
            continue
        acq_disp = (tx.findtext(".//transactionAmounts/transactionAcquiredDisposedCode/value") or "A").strip().upper()
        if acq_disp != "A":
            continue
        try:
            shares = float(tx.findtext(".//transactionAmounts/transactionShares/value") or 0.0)
            price = float(tx.findtext(".//transactionAmounts/transactionPricePerShare/value") or 0.0)
        except (TypeError, ValueError):
            continue
        if shares <= 0 or price <= 0:
            continue
        buys.append(
            {
                "owner": owner,
                "is_officer": is_officer,
                "is_director": is_director,
                "transaction_code": "P",
                "shares": shares,
                "price_per_share": price,
                "dollar_value": round(shares * price, 2),
                "transaction_date": (tx.findtext(".//transactionDate/value") or filed_at)[:10],
                "filed_at": filed_at,
                "source_url": source_url,
            }
        )
    return buys


def fetch_sec_recent_filings_and_form4(
    client: MarketsHttpClient,
    cik: str | int,
    user_agent_email: str,
    lookback_days: int = 7,
    as_of_date: date | None = None,
    throttle: SecThrottle | None = None,
    max_form4_fetches: int = 3,
) -> dict[str, Any]:
    try:
        headers = build_sec_headers(user_agent_email)
    except SecConfigError as exc:
        return format_error("SEC_EMAIL_REQUIRED", str(exc), "Set SEC_USER_AGENT_EMAIL to your secondary email in .env.")
    norm_cik = normalize_cik(cik)
    sub_url = f"https://data.sec.gov/submissions/CIK{norm_cik}.json"
    if throttle:
        throttle.wait()
    resp = client.get(sub_url, provider="sec_edgar", purpose="sec_submissions", headers=headers)
    if int(getattr(resp, "status_code", 0) or 0) != 200:
        return format_error("SEC_HTTP_ERROR", f"SEC submissions returned HTTP {getattr(resp, 'status_code', 0)}.", "Retry later.")

    data = json.loads(getattr(resp, "text", "{}") or "{}")
    recent = ((data.get("filings") or {}).get("recent")) or {}
    forms = recent.get("form") or []
    filed_dates = recent.get("filingDate") or []
    accns = recent.get("accessionNumber") or []
    prim_docs = recent.get("primaryDocument") or []

    ref_d = as_of_date or datetime.now(timezone.utc).date()
    min_d = (ref_d - timedelta(days=max(1, int(lookback_days)))).isoformat()
    max_d = ref_d.isoformat()

    primary_filings: list[dict[str, Any]] = []
    form4_candidates: list[dict[str, str]] = []
    cik_num = str(int(norm_cik))
    for i, form in enumerate(forms):
        f_date = str(filed_dates[i] if i < len(filed_dates) else "")[:10]
        if not f_date or f_date > max_d or f_date < min_d:
            continue
        f_upper = str(form or "").upper()
        accn = str(accns[i] if i < len(accns) else "")
        accn_nodash = accn.replace("-", "")
        doc = str(prim_docs[i] if i < len(prim_docs) else "").lstrip("/")
        if "/" in doc and f_upper == "4":
            # SEC primaryDocument for Form 4 often includes an XSLT prefix like "xslF345X05/doc.xml"; raw XML is the basename
            doc = doc.rsplit("/", 1)[-1]
        doc_url = f"https://www.sec.gov/Archives/edgar/data/{cik_num}/{accn_nodash}/{doc}" if (accn_nodash and doc) else sub_url
        if f_upper in ("10-K", "10-Q", "8-K"):
            primary_filings.append({"form": f_upper, "filed_at": f_date, "accession": accn, "source_url": doc_url})
        elif f_upper == "4" and doc.lower().endswith(".xml"):
            form4_candidates.append({"filed_at": f_date, "url": doc_url})

    open_market_buys: list[dict[str, Any]] = []
    for cand in form4_candidates[: max(0, int(max_form4_fetches))]:
        try:
            if throttle:
                throttle.wait()
            f4_resp = client.get(cand["url"], provider="sec_edgar", purpose="sec_form4_xml", headers=headers)
            if int(getattr(f4_resp, "status_code", 0) or 0) == 200:
                open_market_buys.extend(parse_form4_open_market_buys(getattr(f4_resp, "text", ""), source_url=cand["url"], filed_at=cand["filed_at"]))
        except Exception:
            continue

    total_buy_usd = round(sum(float(b["dollar_value"]) for b in open_market_buys), 2)
    distinct_buyers = len({str(b["owner"]).lower() for b in open_market_buys})
    return {
        "ok": True,
        "cik": norm_cik,
        "primary_filings": primary_filings,
        "insider_summary": {
            "open_market_buy_usd": total_buy_usd,
            "distinct_buyers_14d": distinct_buyers,
            "buys": open_market_buys,
            "latest_filed_at": open_market_buys[0]["filed_at"] if open_market_buys else "",
            "source_url": open_market_buys[0]["source_url"] if open_market_buys else sub_url,
        },
    }


def compute_13f_quarterly_shifts(
    manager_name: str,
    prev_holdings: dict[str, float],
    curr_holdings: dict[str, float],
    min_pct_change: float = 15.0,
    filed_at: str = "",
    source_url: str = "",
) -> list[dict[str, Any]]:
    """Compute quarterly 13F position additions, trims, and exits between two quarter snapshots."""
    shifts: list[dict[str, Any]] = []
    all_syms = sorted(set(prev_holdings.keys()) | set(curr_holdings.keys()))
    for sym in all_syms:
        prev_sh = float(prev_holdings.get(sym, 0.0) or 0.0)
        curr_sh = float(curr_holdings.get(sym, 0.0) or 0.0)
        if prev_sh == 0.0 and curr_sh > 0.0:
            shifts.append({
                "manager": manager_name,
                "symbol": sym.upper(),
                "change_type": "NEW_POSITION",
                "pct_change": 100.0,
                "significant": True,
                "filed_at": filed_at,
                "source_url": source_url,
            })
        elif prev_sh > 0.0 and curr_sh == 0.0:
            shifts.append({
                "manager": manager_name,
                "symbol": sym.upper(),
                "change_type": "EXITED",
                "pct_change": -100.0,
                "significant": True,
                "filed_at": filed_at,
                "source_url": source_url,
            })
        elif prev_sh > 0.0:
            pct = round(((curr_sh - prev_sh) / prev_sh) * 100.0, 2)
            if abs(pct) >= float(min_pct_change):
                shifts.append({
                    "manager": manager_name,
                    "symbol": sym.upper(),
                    "change_type": "ADDED" if pct > 0 else "TRIMMED",
                    "pct_change": pct,
                    "significant": True,
                    "filed_at": filed_at,
                    "source_url": source_url,
                })
    return shifts
