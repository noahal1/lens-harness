"""Backward-compatible trace envelope tests; stdlib only.

Run with ``py -3 -m unittest tests.test_trace_contract -v``.
"""

from __future__ import annotations

import json
import shutil
import unittest

from lens_harness.compare import diff_traces
from lens_harness.eval_assert import evaluate_trace
from lens_harness.events import Emitter, Event, JsonlSink, ListSink, RUN_END, RUN_START, read_trace
from lens_harness.render import Palette, render_events
from lens_harness.serve import sse_frame
from tests._scratch import mkdtemp


LEGACY = {
    "seq": 0, "ts": 1.0, "run_id": "r_legacy", "thread_id": "t",
    "superstep": -1, "kind": RUN_START,
    "data": {"graph": {"name": "legacy", "nodes": [], "edges": []}, "inputs": {}},
}
CONTRACT_FIELDS = ("schema_version", "source", "completeness", "redaction")


class TraceContractTests(unittest.TestCase):
    def test_legacy_read_and_roundtrip_preserve_unknown_and_wire_shape(self):
        event = Event.from_json(json.dumps(LEGACY))
        for field in CONTRACT_FIELDS:
            self.assertIsNone(getattr(event, field))
        self.assertEqual(json.loads(event.to_json()), LEGACY)
        self.assertEqual(Event(**LEGACY), event)

    def test_missing_or_null_fields_never_upgrade_to_complete_or_redacted(self):
        for raw in (LEGACY, {**LEGACY, **dict.fromkeys(CONTRACT_FIELDS)}):
            event = Event.from_json(json.dumps(raw))
            self.assertIsNone(event.schema_version)
            self.assertIsNone(event.source)
            self.assertIsNone(event.completeness)
            self.assertIsNone(event.redaction)

    def test_explicit_contract_and_future_version_roundtrip_without_inference(self):
        raw = {**LEGACY, "schema_version": 7,
               "source": {"kind": "external", "provenance": "fixture"},
               "completeness": {"status": "unknown"},
               "redaction": {"status": "unknown"}}
        self.assertEqual(json.loads(Event.from_json(json.dumps(raw)).to_json()), raw)

    def test_emitter_writes_truthful_contract_on_every_event(self):
        sink = ListSink()
        emitter = Emitter(sink, run_id="r_contract")
        emitter.emit(RUN_START, graph={"name": "native"}, inputs={})
        emitter.emit(RUN_END, status="complete", supersteps=0, final_state={})
        for event in sink.events:
            raw = json.loads(event.to_json())
            self.assertEqual(event.schema_version, 1)
            self.assertEqual(raw["source"], {"kind": "local_engine", "producer": "lens-harness", "provenance": "native_emitter"})
            self.assertEqual(raw["completeness"]["status"], "partial")
            self.assertEqual(raw["completeness"]["scope"], "kernel_events")
            self.assertIn("state_snapshots_may_be_summarized", raw["completeness"]["limitations"])
            self.assertIn("sink_delivery_not_verified", raw["completeness"]["limitations"])
            self.assertEqual(raw["redaction"], {"status": "not_redacted"})
            self.assertEqual(Event.from_json(event.to_json()), event)
            metadata = json.dumps({key: raw[key] for key in CONTRACT_FIELDS})
            for private_value in ("http://", "https://", "127.0.0.1", "api_key", "token", "password"):
                self.assertNotIn(private_value, metadata)

    def test_event_contract_dictionaries_are_not_shared_between_emits(self):
        emitter = Emitter(ListSink())
        first = emitter.emit(RUN_START, graph={}, inputs={})
        first.source["producer"] = "changed"
        first.completeness["limitations"].append("changed")
        first.redaction["status"] = "changed"
        second = emitter.emit(RUN_START, graph={}, inputs={})
        self.assertEqual(second.source["producer"], "lens-harness")
        self.assertNotIn("changed", second.completeness["limitations"])
        self.assertEqual(second.redaction["status"], "not_redacted")

    def test_jsonl_read_and_sse_keep_new_contract_and_legacy_unknown(self):
        directory = mkdtemp(prefix="trace-contract-")
        try:
            with JsonlSink(directory, "r_contract") as sink:
                emitted = Emitter(sink, run_id="r_contract").emit(RUN_START, graph={}, inputs={})
                sink.emit(Event(**LEGACY))
            events = read_trace(sink.path)
            self.assertEqual(events[0], emitted)
            self.assertIsNone(events[1].redaction)
            frame = sse_frame(events[0])
            if isinstance(frame, bytes):
                frame = frame.decode("utf-8")
            payload = next(line[6:] for line in frame.splitlines() if line.startswith("data: "))
            self.assertEqual(json.loads(payload), json.loads(emitted.to_json()))
        finally:
            shutil.rmtree(directory)

    def test_legacy_replay_diff_eval_are_unchanged_by_envelope_metadata(self):
        legacy = [Event(**LEGACY), Event(1, 2.0, "r_legacy", "t", -1, RUN_END,
                  {"status": "complete", "supersteps": 0, "final_state": {"answer": "ok"}})]
        enriched = [Event.from_json(json.dumps({**json.loads(event.to_json()),
                    "schema_version": 1, "source": {"kind": "local_engine"},
                    "completeness": {"status": "partial"}, "redaction": {"status": "not_redacted"}}))
                    for event in legacy]
        self.assertTrue(diff_traces(legacy, enriched).identical)
        self.assertEqual(render_events(legacy, palette=Palette(False)), render_events(enriched, palette=Palette(False)))
        for events in (legacy, enriched):
            result = evaluate_trace(events, {"status": "complete", "final_contains": ["ok"]})
            self.assertTrue(result.passed)


if __name__ == "__main__":
    unittest.main()
