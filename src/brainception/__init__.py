"""Brainception: Neurosymbolic metacognition and selective-prediction monitor."""

from .models import (
    ActionIntent,
    CalibrationReport,
    DiagnosticReport,
    PolicyDecision,
    ReplayComparison,
    TraceEvent,
)
from .engine import (
    calibrate_trace,
    compare_policies,
    compute_state_hash,
    decide_policy,
    diagnose_trace,
    observe_events,
    replay_trace,
)
from .policy import PolicyContext, create_action_intent, ensure_contained_path, verify_action_intent
from .storage import TraceStore, to_jsonld
from .telemetry import emit_otel_spans

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "ActionIntent",
    "CalibrationReport",
    "DiagnosticReport",
    "PolicyContext",
    "PolicyDecision",
    "ReplayComparison",
    "TraceEvent",
    "TraceStore",
    "calibrate_trace",
    "compare_policies",
    "compute_state_hash",
    "create_action_intent",
    "decide_policy",
    "diagnose_trace",
    "emit_otel_spans",
    "ensure_contained_path",
    "observe_events",
    "replay_trace",
    "to_jsonld",
    "verify_action_intent",
]
