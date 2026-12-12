"""Optional OpenTelemetry export for observable object-level and meta-level agent traces."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any
from uuid import uuid4

from .models import CalibrationReport, DiagnosticReport, PolicyDecision, TraceEvent

try:
    from opentelemetry import trace as _otel_trace
except ImportError:
    _otel_trace = None

TRACER_NAME = "brainception"

OBJECT_EVENT_SPAN_NAME = "brainception.object_event"
META_INTERVENTION_SPAN_NAME = "brainception.meta_intervention"

ATTR_TRACE_ID = "trace_id"
ATTR_SPAN_ID = "span_id"
ATTR_META_ACTION = "meta.action"
ATTR_META_URGENCY = "meta.urgency"
ATTR_META_ECE = "meta.ece"

OTEL_AVAILABLE = _otel_trace is not None


def _read_span_context(span: Any) -> tuple[str, str]:
    """Return (trace_id, span_id) hex strings from an OpenTelemetry span context, if any."""
    trace_val = ""
    span_val = ""
    get_ctx = getattr(span, "get_span_context", None)
    if not callable(get_ctx):
        return trace_val, span_val
    try:
        ctx = get_ctx()
    except Exception:
        return trace_val, span_val
    if ctx is None:
        return trace_val, span_val
    raw_trace = getattr(ctx, "trace_id", 0) or 0
    raw_span = getattr(ctx, "span_id", 0) or 0
    if isinstance(raw_trace, int):
        trace_val = format(raw_trace, "032x") if raw_trace else ""
    else:
        trace_val = str(raw_trace)
    if isinstance(raw_span, int):
        span_val = format(raw_span, "016x") if raw_span else ""
    else:
        span_val = str(raw_span)
    return trace_val, span_val


def _make_parent_context(trace_id: str) -> Any | None:
    """Build an OpenTelemetry parent context pinning `trace_id`, when supported."""
    if _otel_trace is None:
        return None
    set_span_in_context = getattr(_otel_trace, "set_span_in_context", None)
    span_context_cls = getattr(_otel_trace, "SpanContext", None)
    non_recording_span_cls = getattr(_otel_trace, "NonRecordingSpan", None)
    trace_flags_cls = getattr(_otel_trace, "TraceFlags", None)
    if not (callable(set_span_in_context) and span_context_cls and non_recording_span_cls):
        return None
    try:
        trace_id_int = int(trace_id, 16)
    except (TypeError, ValueError):
        return None
    if trace_id_int <= 0 or trace_id_int.bit_length() > 128:
        return None
    span_id_int = int(uuid4().hex[:16], 16)
    kwargs: dict[str, Any] = {"trace_id": trace_id_int, "span_id": span_id_int, "is_remote": False}
    if trace_flags_cls is not None:
        try:
            kwargs["trace_flags"] = trace_flags_cls(trace_flags_cls.SAMPLED)
        except Exception:
            kwargs["trace_flags"] = trace_flags_cls(1)
    try:
        span_context = span_context_cls(**kwargs)
        return set_span_in_context(non_recording_span_cls(span_context))
    except Exception:
        return None


def _emit_span(
    tracer: Any,
    name: str,
    attributes: dict[str, Any],
    trace_id: str,
    parent_context: Any | None = None,
) -> dict[str, Any] | None:
    """Emit one span carrying `attributes`, returning a plain record of what was sent."""
    span_id = uuid4().hex[:16]
    base_attributes = {key: value for key, value in attributes.items() if value is not None}
    full_attributes = {**base_attributes, ATTR_TRACE_ID: trace_id, ATTR_SPAN_ID: span_id}

    span_kwargs: dict[str, Any] = {"attributes": full_attributes}
    if parent_context is not None:
        span_kwargs["context"] = parent_context
    try:
        try:
            span = tracer.start_span(name, **span_kwargs)
        except TypeError:
            try:
                span = tracer.start_span(name, attributes=full_attributes)
            except TypeError:
                span = tracer.start_span(name)
    except Exception:
        return None

    set_attribute = getattr(span, "set_attribute", None)
    if callable(set_attribute):
        for key, value in full_attributes.items():
            if value is None:
                continue
            try:
                set_attribute(key, value)
            except Exception:
                continue
        _, intrinsic_span_id = _read_span_context(span)
        if intrinsic_span_id:
            span_id = intrinsic_span_id
            try:
                set_attribute(ATTR_SPAN_ID, span_id)
            except Exception:
                pass
        try:
            set_attribute(ATTR_TRACE_ID, trace_id)
        except Exception:
            pass

    final_attributes = {**full_attributes, ATTR_TRACE_ID: trace_id, ATTR_SPAN_ID: span_id}

    end = getattr(span, "end", None)
    if callable(end):
        try:
            end()
        except Exception:
            pass

    return {
        "name": name,
        "trace_id": trace_id,
        "span_id": span_id,
        "attributes": final_attributes,
    }


def emit_otel_spans(
    episode_id: str,
    events: list[TraceEvent] | Iterable[TraceEvent],
    diagnostics: DiagnosticReport | None = None,
    calibration: CalibrationReport | None = None,
    decision: PolicyDecision | None = None,
    *,
    tracer: Any | None = None,
    trace_id: str | None = None,
) -> list[dict[str, Any]]:
    """Emit observable object-level events and meta-level interventions as OpenTelemetry spans.

    Object-level spans (`brainception.object_event`) are emitted per observable
    `TraceEvent`. When `decision` is provided, one meta-level span
    (`brainception.meta_intervention`) is emitted carrying `meta.action`,
    `meta.urgency`, `meta.ece`, `trace_id`, `span_id`, and context. Every span
    in a call shares one `trace_id`. All spans are tagged with `trace_id` and
    `span_id` attributes.

    When `tracer` is omitted, spans go to `opentelemetry.trace.get_tracer(...)`
    if `opentelemetry-api` is installed. When it is absent (and no `tracer` is
    injected), this is a non-blocking no-op returning an empty list.

    Returns plain records describing the spans emitted (empty when nothing was emitted).
    """
    if tracer is None:
        if _otel_trace is None:
            return []
        try:
            tracer = _otel_trace.get_tracer(TRACER_NAME)
        except Exception:
            return []

    call_trace_id = trace_id or uuid4().hex
    ep = episode_id or "episode-1"
    emitted: list[dict[str, Any]] = []
    parent_context = _make_parent_context(call_trace_id)

    for ev in events:
        attributes: dict[str, Any] = {
            "episode_id": ep,
            "step": ev.step,
            "tool": ev.tool,
            "command": ev.command,
            "exit_code": ev.exit_code,
            "state_hash": ev.state_hash,
            "schema_ok": ev.schema_ok,
            "evidence_coverage": ev.evidence_coverage,
            "tokens_used": ev.tokens_used,
            "duration_ms": ev.duration_ms,
            "confidence": ev.confidence,
            "note": ev.note,
            "timestamp": ev.timestamp,
        }
        if ev.outcome_verified is not None:
            attributes["outcome_verified"] = ev.outcome_verified
        record = _emit_span(tracer, OBJECT_EVENT_SPAN_NAME, attributes, call_trace_id, parent_context)
        if record is not None:
            emitted.append(record)

    if decision is not None:
        meta_attributes: dict[str, Any] = {
            "episode_id": ep,
            ATTR_META_ACTION: decision.action,
            ATTR_META_URGENCY: float(decision.fuzzy_urgency),
            ATTR_META_ECE: float(calibration.ece) if calibration is not None else 0.0,
            "meta.triggered_rule": decision.triggered_rule,
            "meta.confidence": float(decision.confidence_in_decision),
            "meta.intent_digest": decision.intent_digest,
            "meta.rationale": decision.rationale,
        }
        if diagnostics is not None:
            meta_attributes.update(
                {
                    "meta.stall_ratio": diagnostics.stall_ratio,
                    "meta.failure_rate": diagnostics.failure_rate,
                    "meta.cycle_detected": diagnostics.cycle_detected,
                    "meta.severity": diagnostics.severity,
                    "meta.total_tokens": diagnostics.total_tokens,
                    "meta.total_steps": diagnostics.total_steps,
                }
            )
        record = _emit_span(tracer, META_INTERVENTION_SPAN_NAME, meta_attributes, call_trace_id, parent_context)
        if record is not None:
            emitted.append(record)

    return emitted
