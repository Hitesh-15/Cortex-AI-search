# Plan: Pure-Python ATR-14, Bollinger Bands (20, 2.0), and Relative Strength (`v7.4.0`)

**Branch:** `feature/markets-v7.4` (NEVER commit/push directly to `main`)
**Role Gate:** `Planner -> Builder -> (Reviewer + Safety & Spend Auditor in parallel) -> Commit`
**Stop Condition:** Maximum **2 fix loops** per step; if still blocked, halt and report.
**Cloud Spend:** `$0.00` (100% pure-Python deterministic math + mocked unit tests; zero network calls).

---

## 1. Scope & Exact Files to Modify
- **Modify:** `private_assistant/markets/indicators.py`
- **Modify:** `tests/test_markets_03_prices_and_indicators.py`
- **No changes to:** `private_assistant/markets/worker.py`, `private_assistant/markets/backtest.py`, `private_assistant/markets/prices.py`, `cortex_server.py`, or any frontend JS/HTML/CSS files.

---

## 2. Exact Signatures, Math & Edge-Case Contracts

### 2.1 `compute_atr14(bars: list[dict[str, Any]], period: int = 14) -> float | None`
- **Inputs & Guards:**
  - If `not bars` or `period <= 0`: return `None`.
  - Do not mutate `bars`. Walk `bars` in order and build normalized `(high, low, close)` tuples:
    - Skip any bar where `b.get("close")` is `None`, non-numeric, or non-finite (`not math.isfinite(c)`).
    - If `b.get("high")` is `None`, non-numeric, or non-finite, fall back to `close`.
    - If `b.get("low")` is `None`, non-numeric, or non-finite, fall back to `close`.
    - Normalize `hi = max(high, low)` and `lo = min(high, low)` so inverted OHLC data never yields a negative True Range.
  - Require `len(clean) >= period + 1` (because `TR[i]` requires `prev_close` from `clean[i - 1]`); otherwise return `None`.
- **Calculation (Wilder smoothing, matching `compute_rsi14`):**
  - For `i` in `1 .. len(clean) - 1`:
    `tr_i = max(hi_i - lo_i, abs(hi_i - prev_close), abs(lo_i - prev_close))`
  - Initial ATR: `atr = sum(trs[:period]) / float(period)`
  - Wilder smoothing for each `tr` in `trs[period:]`:
    `atr = ((atr * (period - 1)) + tr) / float(period)`
- **Return:** `round(atr, 4)` (consistent with `compute_sma` and `latest_close`).

### 2.2 `compute_bollinger_bands(closes: list[float], period: int = 20, num_std: float = 2.0) -> dict[str, float] | None`
- **Inputs & Guards:**
  - If `not closes` or `period <= 0` or `num_std < 0`: return `None`.
  - If `len(closes) < period`: return `None`.
  - Slice `window = [float(x) for x in closes[-period:]]`; if any value is non-finite (`not math.isfinite(x)`), return `None`.
- **Calculation (population std dev, matching `compute_annualized_vol`):**
  - `middle = sum(window) / float(period)`
  - `std = statistics.pstdev(window)`
  - `upper = middle + (float(num_std) * std)`
  - `lower = middle - (float(num_std) * std)`
  - `band_width = upper - lower`
  - **Zero-division guards:**
    - `bandwidth_pct = ((band_width / middle) * 100.0) if middle > 0.0 else 0.0`
    - `percent_b = ((window[-1] - lower) / band_width) if band_width > 0.0 else 0.5`
- **Return:**
  ```python
  {
      "upper": round(upper, 4),
      "middle": round(middle, 4),
      "lower": round(lower, 4),
      "bandwidth_pct": round(bandwidth_pct, 2),
      "percent_b": round(percent_b, 4),
  }
  ```

### 2.3 `compute_relative_strength(asset_bars: list[dict[str, Any]], benchmark_bars: list[dict[str, Any]], period: int = 20) -> dict[str, float | int | str] | None`
- **Inputs & Guards:**
  - If `period <= 0` or `not asset_bars` or `not benchmark_bars`: return `None`.
  - Build `{date_str: close}` dicts for both inputs, keeping only bars with non-empty ISO date (`str(b.get("date") or "").strip()[:10]`) and finite positive `close > 0.0`.
  - Compute sorted date intersection: `common_dates = sorted(set(asset_by_date) & set(bench_by_date))`.
  - Require `len(common_dates) >= period + 1`; otherwise return `None`.
  - `start_date = common_dates[-(period + 1)]`, `end_date = common_dates[-1]`.
  - `a_start = asset_by_date[start_date]`, `a_end = asset_by_date[end_date]`
  - `b_start = bench_by_date[start_date]`, `b_end = bench_by_date[end_date]`
  - Defensive guard: if `a_start <= 0.0` or `b_start <= 0.0` or `b_end <= 0.0`: return `None`.
- **Calculation:**
  - `asset_return_pct = ((a_end - a_start) / a_start) * 100.0`
  - `benchmark_return_pct = ((b_end - b_start) / b_start) * 100.0`
  - `excess_return_pct = asset_return_pct - benchmark_return_pct`
  - `rs_ratio = (a_end / a_start) / (b_end / b_start)`
- **Return:**
  ```python
  {
      "asset_return_pct": round(asset_return_pct, 2),
      "benchmark_return_pct": round(benchmark_return_pct, 2),
      "excess_return_pct": round(excess_return_pct, 2),
      "rs_ratio": round(rs_ratio, 4),
      "start_date": start_date,
      "end_date": end_date,
      "aligned_bars": len(common_dates),
  }
  ```

### 2.4 `compute_snapshot_metrics(bars: list[dict[str, Any]]) -> dict[str, Any]`
- **100% Backward Compatibility:**
  - Keep empty-series early return unchanged: `{"bar_count": 0, "latest_close": None}`.
  - Preserve all 13 existing keys (`bar_count`, `latest_close`, `latest_date`, `return_1d_pct`, `return_5d_pct`, `return_20d_pct`, `sma50`, `sma200`, `sma_cross`, `rsi14`, `drawdown_52w_pct`, `volume_ratio`, `annualized_vol_pct`).
- **New Keys Added:**
  - `atr14 = compute_atr14(bars, period=14)`
  - `"atr14": atr14`
  - `"atr14_pct": round((atr14 / cur) * 100.0, 2) if (atr14 is not None and cur > 0.0) else None`
  - `"bollinger_20": compute_bollinger_bands(closes, period=20, num_std=2.0)`
- Keep `compute_snapshot_metrics` single-argument (`bars`) so `worker.py` and `backtest.py` remain untouched and 100% compatible.

---

## 3. Mandatory Invariants
1. **Zero Look-Ahead Bias:** `compute_atr14` and `compute_bollinger_bands` are strictly causal; `compute_relative_strength` strictly intersects dates between `asset_bars` and `benchmark_bars` so sliced `asset_bars` cannot read future `benchmark_bars`.
2. **Zero Division & Crash Safety:** No `ZeroDivisionError`, `ValueError`, or `IndexError` on empty lists, `period <= 0`, missing `high`/`low`, `std == 0`, `middle <= 0`, `cur <= 0`, or zero/negative prices.
3. **Privacy & Spend Invariants:** Pure local computation on caller-supplied dicts/lists; `$0.00` spend, zero network calls, stdlib `math` & `statistics` only, zero PII/secrets.

---

## 4. Atomic Implementation Steps & Mocked Acceptance Tests (`$0.00` Spend)
1. Implement `compute_atr14(bars, period=14)` + unit tests (Wilder ATR with gaps, missing `high`/`low` fallback, invalid/short inputs returning `None`).
2. Implement `compute_bollinger_bands(closes, period=20, num_std=2.0)` + unit tests (closed-form check, flat zero-stdev `percent_b=0.5`, all-zero `0.0` series, short/invalid inputs returning `None`).
3. Implement `compute_relative_strength(asset_bars, benchmark_bars, period=20)` + unit tests (exact excess return + RS ratio, future benchmark bars ignored via date intersection, insufficient overlap/`<= 0` prices returning `None`).
4. Update `compute_snapshot_metrics(bars)` to include `atr14`, `atr14_pct`, and `bollinger_20` while keeping all existing 13 keys intact + unit tests; verify `test_markets_03_prices_and_indicators.py`, `test_markets_06_worker_backtest_and_api.py`, `test_req*.py`, and `scratch/check_js.py`.
