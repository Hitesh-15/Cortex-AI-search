"""Domain plugin contracts and baselines for ProofLedger evaluation."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from typing import Any


class DomainValidationError(ValueError):
    """Raised when domain scoring inputs are missing or mathematically invalid."""


class DomainPlugin(ABC):
    """Abstract domain adapter defining baseline and deterministic outcome scoring."""

    domain_id: str
    baseline_id: str
    baseline_description: str
    outcome_unit: str

    @abstractmethod
    def score_outcome(self, prediction: dict[str, Any], outcome: dict[str, Any]) -> dict[str, Any]:
        """Compute deterministic observed value, baseline value, lift, and dollar value."""


class MarketsDomainPlugin(DomainPlugin):
    """Markets attribution plugin benchmarked strictly against SPY total return delta."""

    domain_id = "markets"
    baseline_id = "SPY"
    baseline_description = "SPDR S&P 500 ETF Trust (SPY) equal-horizon return"
    outcome_unit = "alpha_pct_vs_spy"

    def __init__(self, default_notional_usd: float = 10_000.0):
        val = float(default_notional_usd)
        if not math.isfinite(val) or val <= 0.0:
            raise DomainValidationError("default_notional_usd must be finite and > 0.")
        self.default_notional_usd = val

    def score_outcome(self, prediction: dict[str, Any], outcome: dict[str, Any]) -> dict[str, Any]:
        _ = prediction
        raw_notional = outcome["notional_usd"] if outcome.get("notional_usd") is not None else self.default_notional_usd
        entry_px = float(outcome.get("entry_price") if outcome.get("entry_price") is not None else 0.0)
        exit_px = float(outcome.get("exit_price") if outcome.get("exit_price") is not None else 0.0)
        spy_in = float(outcome.get("spy_entry_price") if outcome.get("spy_entry_price") is not None else 0.0)
        spy_out = float(outcome.get("spy_exit_price") if outcome.get("spy_exit_price") is not None else 0.0)
        notional = float(raw_notional)

        for num in (entry_px, exit_px, spy_in, spy_out, notional):
            if not math.isfinite(num):
                raise DomainValidationError("Markets outcome fields must be finite numbers.")
        if entry_px <= 0.0 or exit_px <= 0.0 or spy_in <= 0.0 or spy_out <= 0.0:
            raise DomainValidationError(
                "Markets outcome requires strictly positive entry_price, exit_price, spy_entry_price, and spy_exit_price."
            )
        if notional <= 0.0:
            raise DomainValidationError("notional_usd must be > 0.")

        asset_ret_pct = ((exit_px - entry_px) / entry_px) * 100.0
        spy_ret_pct = ((spy_out - spy_in) / spy_in) * 100.0
        lift_pct = asset_ret_pct - spy_ret_pct
        value_usd = notional * (lift_pct / 100.0)
        return {
            "baseline_id": self.baseline_id,
            "baseline_value": round(spy_ret_pct, 4),
            "observed_value": round(asset_ret_pct, 4),
            "lift_over_baseline": round(lift_pct, 4),
            "beat_baseline": lift_pct > 0.0,
            "value_usd": round(value_usd, 4),
            "detail": {
                "asset_return_pct": round(asset_ret_pct, 4),
                "spy_return_pct": round(spy_ret_pct, 4),
                "alpha_vs_spy_pct": round(lift_pct, 4),
                "notional_usd": round(notional, 2),
            },
        }


class CompetitiveIntelDomainPlugin(DomainPlugin):
    """
    B2B Competitive Intelligence attribution plugin.
    Baseline: documented 40.0% keyword-alert signal precision ($100/hr analyst rate).
    """

    domain_id = "competitive_intel"
    baseline_id = "manual_analyst_baseline"
    baseline_description = "Keyword-alert baseline (40.0% historical actionable signal precision; $100/hr analyst cost)"
    outcome_unit = "precision_lift_pp"

    def __init__(
        self,
        baseline_precision_pct: float = 40.0,
        analyst_hourly_rate_usd: float = 100.0,
    ):
        prec = float(baseline_precision_pct)
        rate = float(analyst_hourly_rate_usd)
        if not (0.0 <= prec <= 100.0):
            raise DomainValidationError("baseline_precision_pct must be within [0, 100].")
        if rate <= 0.0:
            raise DomainValidationError("analyst_hourly_rate_usd must be > 0.")
        self.baseline_precision_pct = prec
        self.analyst_hourly_rate_usd = rate

    def score_outcome(self, prediction: dict[str, Any], outcome: dict[str, Any]) -> dict[str, Any]:
        _ = prediction
        if "actionable" not in outcome:
            raise DomainValidationError("CompetitiveIntel outcome requires boolean `actionable`.")
        actionable = bool(outcome.get("actionable"))
        hours_saved = float(outcome.get("analyst_hours_saved") if outcome.get("analyst_hours_saved") is not None else 0.0)
        baseline_hours = float(outcome.get("baseline_hours_saved") if outcome.get("baseline_hours_saved") is not None else 0.0)
        raw_rate = outcome["analyst_hourly_rate_usd"] if outcome.get("analyst_hourly_rate_usd") is not None else self.analyst_hourly_rate_usd
        rate = float(raw_rate)
        if not math.isfinite(hours_saved) or not math.isfinite(baseline_hours) or not math.isfinite(rate):
            raise DomainValidationError("CompetitiveIntel numeric fields must be finite numbers.")
        hours_saved = max(0.0, hours_saved)
        baseline_hours = max(0.0, baseline_hours)
        if rate <= 0.0:
            raise DomainValidationError("analyst_hourly_rate_usd must be > 0.")

        observed_pct = 100.0 if actionable else 0.0
        lift_pp = observed_pct - self.baseline_precision_pct
        net_hours = max(0.0, hours_saved - baseline_hours) if actionable else 0.0
        value_usd = net_hours * rate
        return {
            "baseline_id": self.baseline_id,
            "baseline_value": round(self.baseline_precision_pct, 4),
            "observed_value": round(observed_pct, 4),
            "lift_over_baseline": round(lift_pp, 4),
            "beat_baseline": lift_pp > 0.0,
            "value_usd": round(value_usd, 4),
            "detail": {
                "actionable": actionable,
                "analyst_hours_saved": round(hours_saved, 2),
                "baseline_hours_saved": round(baseline_hours, 2),
                "net_hours_saved": round(net_hours, 2),
                "analyst_hourly_rate_usd": round(rate, 2),
            },
        }


class DomainRegistry:
    """Registry of ProofLedger evaluation domain plugins."""

    def __init__(self, plugins: list[DomainPlugin] | None = None):
        self._plugins: dict[str, DomainPlugin] = {}
        for pl in plugins or ():
            self.register(pl)

    def register(self, plugin: DomainPlugin) -> DomainPlugin:
        clean_id = (plugin.domain_id or "").strip().lower()
        if not clean_id:
            raise DomainValidationError("Domain plugin requires non-empty domain_id.")
        self._plugins[clean_id] = plugin
        return plugin

    def get(self, domain_id: str) -> DomainPlugin | None:
        return self._plugins.get((domain_id or "").strip().lower())

    def list_domains(self) -> list[dict[str, str]]:
        return [
            {
                "domain_id": self._plugins[k].domain_id,
                "baseline_id": self._plugins[k].baseline_id,
                "baseline_description": self._plugins[k].baseline_description,
                "outcome_unit": self._plugins[k].outcome_unit,
            }
            for k in sorted(self._plugins)
        ]

    @classmethod
    def default(cls) -> "DomainRegistry":
        return cls([MarketsDomainPlugin(), CompetitiveIntelDomainPlugin()])
