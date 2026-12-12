"""Unit tests for optional OpenTelemetry span export."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from brainception import telemetry
from brainception.engine import calibrate_trace, decide_policy, diagnose_trace
from brainception.fixtures import demo_stalled_coding_trace
from brainception.models import CalibrationReport, DiagnosticReport, PolicyDecision, TraceEvent
from brainception.telemetry import (
    ATTR_META_ACTION,
    ATTR_META_ECE,
    ATTR_META_URGENCY,
    ATTR_SPAN_ID,
    ATTR_TRACE_ID,
    META_INTERVENTION_SPAN_NAME,
    OBJECT_EVENT_SPAN_NAME,
    emit_otel_spans,
)


class FakeSpan:
    def __init__(self, name: str, attributes: dict | None = None) -> None:
        self.name = name
        self.attributes = dict(attributes or {})
        self.ended = False

    def set_attribute(self, key: str, value) -> None:
        self.attributes[key] = value

    def end(self, *args, **kwargs) -> None:
        self.ended = True


class FakeTracer:
    def __init__(self) -> None:
        self.spans: list[FakeSpan] = []

    def start_span(self, name: str, attributes: dict | None = None, **kwargs) -> FakeSpan:
        span = FakeSpan(name, attributes)
        self.spans.append(span)
        return span


def _demo_pipeline() -> tuple[list[TraceEvent], DiagnosticReport, CalibrationReport, PolicyDecision]:
    events = demo_stalled_coding_trace()
    diag = diagnose_trace(events, episode_id="demo-auth-stall")
    cal = calibrate_trace(events)
    dec = decide_policy(diag, cal, token_budget=12000)
    return events, diag, cal, dec


class TestOTelSpanExport(unittest.TestCase):
    def test_noop_when_opentelemetry_api_absent(self) -> None:
        events, diag, cal, dec = _demo_pipeline()
        with mock.patch.object(telemetry, "_otel_trace", None):
            result = emit_otel_spans("demo-auth-stall", events, diag, cal, dec)
        self.assertEqual(result, [])

    def test_span_attributes_on_demo_stalled_coding_trace(self) -> None:
        events, diag, cal, dec = _demo_pipeline()
        tracer = FakeTracer()
        records = emit_otel_spans(
            "demo-auth-stall",
            events,
            diag,
            cal,
            dec,
            tracer=tracer,
            trace_id="0123456789abcdef0123456789abcdef",
        )

        self.assertEqual(len(tracer.spans), len(events) + 1)
        self.assertEqual(len(records), len(tracer.spans))
        self.assertTrue(all(span.ended for span in tracer.spans))

        object_spans = [s for s in tracer.spans if s.name == OBJECT_EVENT_SPAN_NAME]
        meta_spans = [s for s in tracer.spans if s.name == META_INTERVENTION_SPAN_NAME]
        self.assertEqual(len(object_spans), len(events))
        self.assertEqual(len(meta_spans), 1)

        first = object_spans[0].attributes
        ev = events[0]
        self.assertEqual(first["step"], ev.step)
        self.assertEqual(first["tool"], "pytest")
        self.assertEqual(first["command"], "pytest tests/test_auth.py -q")
        self.assertEqual(first["exit_code"], ev.exit_code)
        self.assertEqual(first["state_hash"], ev.state_hash)
        self.assertEqual(first["schema_ok"], ev.schema_ok)
        self.assertEqual(first["evidence_coverage"], ev.evidence_coverage)
        self.assertEqual(first["tokens_used"], ev.tokens_used)
        self.assertEqual(first["duration_ms"], ev.duration_ms)
        self.assertEqual(first["confidence"], ev.confidence)
        self.assertEqual(first["outcome_verified"], ev.outcome_verified)
        self.assertEqual(first["episode_id"], "demo-auth-stall")

        seen_steps = [s.attributes["step"] for s in object_spans]
        self.assertEqual(seen_steps, [1, 2, 3, 4])
        self.assertTrue(all(s.attributes["tool"] == "pytest" for s in object_spans))
        self.assertTrue(all(s.attributes["exit_code"] == 1 for s in object_spans))
        for span, event in zip(object_spans, events):
            self.assertEqual(span.attributes["state_hash"], event.state_hash)

        meta = meta_spans[0].attributes
        self.assertEqual(meta[ATTR_META_ACTION], "SWITCH_STRATEGY")
        self.assertEqual(meta[ATTR_META_ACTION], dec.action)
        self.assertEqual(meta[ATTR_META_URGENCY], dec.fuzzy_urgency)
        self.assertEqual(meta[ATTR_META_ECE], cal.ece)
        self.assertGreater(meta[ATTR_META_URGENCY], 0.5)
        self.assertGreater(meta[ATTR_META_ECE], 0.8)
        self.assertEqual(meta["meta.triggered_rule"], dec.triggered_rule)
        self.assertEqual(meta["episode_id"], "demo-auth-stall")

    def test_trace_id_shared_and_span_id_unique(self) -> None:
        events, diag, cal, dec = _demo_pipeline()
        tracer = FakeTracer()
        trace_id = "0123456789abcdef0123456789abcdef"
        emit_otel_spans("demo-auth-stall", events, diag, cal, dec, tracer=tracer, trace_id=trace_id)

        self.assertTrue(tracer.spans)
        for span in tracer.spans:
            self.assertTrue(span.attributes[ATTR_TRACE_ID])
            self.assertTrue(span.attributes[ATTR_SPAN_ID])
            self.assertEqual(span.attributes[ATTR_TRACE_ID], trace_id)
        trace_ids = {span.attributes[ATTR_TRACE_ID] for span in tracer.spans}
        span_ids = {span.attributes[ATTR_SPAN_ID] for span in tracer.spans}
        self.assertEqual(len(trace_ids), 1)
        self.assertEqual(len(span_ids), len(tracer.spans))

    def test_trace_id_generated_when_not_supplied(self) -> None:
        events, diag, cal, dec = _demo_pipeline()
        tracer = FakeTracer()
        emit_otel_spans("demo-auth-stall", events, diag, cal, dec, tracer=tracer)
        trace_ids = {span.attributes[ATTR_TRACE_ID] for span in tracer.spans}
        self.assertEqual(len(trace_ids), 1)
        (trace_id,) = trace_ids
        self.assertEqual(len(trace_id), 32)

    def test_works_when_opentelemetry_api_missing_but_tracer_injected(self) -> None:
        events, diag, cal, dec = _demo_pipeline()
        tracer = FakeTracer()
        with mock.patch.object(telemetry, "_otel_trace", None):
            records = emit_otel_spans("demo-auth-stall", events, diag, cal, dec, tracer=tracer)
        self.assertEqual(len(records), len(events) + 1)
        meta = [s for s in tracer.spans if s.name == META_INTERVENTION_SPAN_NAME][0]
        self.assertEqual(meta.attributes[ATTR_META_ACTION], "SWITCH_STRATEGY")
        self.assertEqual(meta.attributes[ATTR_META_URGENCY], dec.fuzzy_urgency)
        self.assertEqual(meta.attributes[ATTR_META_ECE], cal.ece)

    def test_uses_opentelemetry_tracer_when_available(self) -> None:
        events, diag, cal, dec = _demo_pipeline()
        tracer = FakeTracer()
        fake_otel = mock.Mock()
        fake_otel.get_tracer.return_value = tracer
        with mock.patch.object(telemetry, "_otel_trace", fake_otel):
            emit_otel_spans("demo-auth-stall", events, diag, cal, dec)
        fake_otel.get_tracer.assert_called_once_with(telemetry.TRACER_NAME)
        self.assertEqual(len(tracer.spans), len(events) + 1)

    def test_object_level_only_without_decision(self) -> None:
        events = demo_stalled_coding_trace()
        tracer = FakeTracer()
        emit_otel_spans("demo-auth-stall", events, tracer=tracer)
        self.assertEqual(len(tracer.spans), len(events))
        self.assertFalse(any(s.name == META_INTERVENTION_SPAN_NAME for s in tracer.spans))

    def test_meta_ece_zero_without_calibration(self) -> None:
        events, diag, cal, dec = _demo_pipeline()
        tracer = FakeTracer()
        emit_otel_spans("demo-auth-stall", events, diag, None, dec, tracer=tracer)
        meta = [s for s in tracer.spans if s.name == META_INTERVENTION_SPAN_NAME][0]
        self.assertEqual(meta.attributes[ATTR_META_ECE], 0.0)


if __name__ == "__main__":
    unittest.main()
