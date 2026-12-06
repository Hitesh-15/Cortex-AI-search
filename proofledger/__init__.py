"""ProofLedger — Domain-Agnostic Immutable Attribution Ledger & ROI Engine."""

from __future__ import annotations

from proofledger.domains import (
    CompetitiveIntelDomainPlugin,
    DomainPlugin,
    DomainRegistry,
    DomainValidationError,
    MarketsDomainPlugin,
)
from proofledger.engine import ProofLedgerEngine
from proofledger.ledger import (
    VALID_HUMAN_ACTIONS,
    VALID_VARIANTS,
    freeze_prediction,
    get_prediction,
    init_proofledger_db,
    list_predictions,
    record_feedback,
    record_outcome,
)
from proofledger.review import run_weekly_self_review
from proofledger.roi import evaluate_variant_roi

__all__ = [
    "CompetitiveIntelDomainPlugin",
    "DomainPlugin",
    "DomainRegistry",
    "DomainValidationError",
    "MarketsDomainPlugin",
    "ProofLedgerEngine",
    "VALID_HUMAN_ACTIONS",
    "VALID_VARIANTS",
    "evaluate_variant_roi",
    "freeze_prediction",
    "get_prediction",
    "init_proofledger_db",
    "list_predictions",
    "record_feedback",
    "record_outcome",
    "run_weekly_self_review",
]
