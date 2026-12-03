"""Regression: one deep runner (runs.run_spec), no hidden module global.

Covers the architecture fix: dsl.run_spec is a thin adapter over runs.run_spec;
sub-graph traces land in the runner's trace_dir WITHOUT any caller mutating
dsl._SUB_TRACE_DIR (the global no longer exists).
"""

import json
import os
import tempfile
import unittest

from lens_harness import dsl, runs

SUB_SPEC = {
    "name": "child",
    "state": {"x": "str", "out": "str"},
    "entry": "echo",
    "nodes": {"echo": {"type": "transform", "set": {"out": "child:{x}"}}},
    "edges": {"echo": "__end__"},
}

PARENT_SPEC = {
    "name": "parent",
    "state": {"question": "str", "sub_out": "str",
              "run_into": ["list[str]", "overwrite"]},
    "entry": "sub",
    "nodes": {"sub": {"type": "subgraph", "spec": "child.json",
                      "inputs": {"question": "x"},
                      "outputs": {"sub_out": "out"},
                      "run_into": "run_into"}},
    "edges": {"sub": "__end__"},
}


class SingleRunnerTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.spec_dir = tempfile.mkdtemp()
        with open(os.path.join(self.spec_dir, "child.json"), "w",
                  encoding="utf-8") as fh:
            json.dump(SUB_SPEC, fh)

    def test_no_hidden_global_on_dsl(self):
        """The module global is gone: runners configure trace placement via
        parameters, never by mutating module state."""
        self.assertFalse(hasattr(dsl, "_SUB_TRACE_DIR"),
                         "dsl._SUB_TRACE_DIR must stay deleted")

    def test_runs_run_spec_places_subgraph_traces_via_param(self):
        """Sub-graph checkpoints land under the runner's trace_dir with NO
        global set — pure parameter threading through build_graph(trace_dir=...).
        The child's own events ride the parent trace (run_into carries the
        child run_id), matching the joinable-traces contract."""
        result, trace_path, record = runs.run_spec(
            PARENT_SPEC, {"question": "hi"}, trace_dir=self.dir,
            spec_dir_override=self.spec_dir)
        self.assertEqual(result.status, "complete")
        self.assertEqual(result.state["sub_out"], "child:hi")
        child_run_id = result.state["run_into"]
        # child checkpoints sit under the runner's trace_dir, placed by
        # PARAMETER — walk the tree (thread ids containing '/' make subdirs)
        found = False
        for root, _dirs, files in os.walk(self.dir):
            for f in files:
                if f.endswith(".json"):
                    j = json.load(open(os.path.join(root, f),
                                       encoding="utf-8"))
                    if j.get("run_id") == child_run_id:
                        found = True
        self.assertTrue(found,
                        "child checkpoints must live under the runner's trace_dir")
        # parent trace references the child's run_id — traces stay joinable
        parent_text = open(trace_path, encoding="utf-8").read()
        self.assertIn(child_run_id, parent_text)

    def test_dsl_run_spec_delegates_to_runs(self):
        """The CLI adapter returns the same events the single runner wrote."""
        path = os.path.join(self.spec_dir, "parent.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(PARENT_SPEC, fh)
        tdir = tempfile.mkdtemp()
        events = dsl.run_spec(path, {"question": "yo"}, trace_dir=tdir)
        self.assertTrue(any(e.kind == "run_start" for e in events))
        self.assertTrue(any(e.kind == "run_end" for e in events))


if __name__ == "__main__":
    unittest.main()
