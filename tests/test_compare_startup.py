"""Actual CLI/HTTP startup Compare regression, including the inline page script.

Run: py -3.13 -m tests.test_compare_startup (requires Node for the page test).
Set LENS_COMPARE_BROWSER=1 to also check isolated real Chrome on each service.
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import unittest
import urllib.request
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lens_harness.events import Event
from lens_harness.serve import make_server

ROOT = Path(__file__).resolve().parent.parent


class CompareStartup(unittest.TestCase):
    def setUp(self):
        self.directory = ROOT / ".lens-test-tmp" / ("compare-startup-" + uuid.uuid4().hex)
        self.directory.mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.directory)

    def trace(self, filename, run_id, parent=None, value="parent", empty=False):
        target = self.directory / filename
        lineage = {"parent_run_id": parent, "forked_from": "checkpoint"} if parent else {}
        events = [] if empty else [
            Event(seq=0, ts=100, run_id=run_id, thread_id="t", superstep=-1,
                  kind="run_start", data={"inputs": {}, **lineage}),
            Event(seq=1, ts=101, run_id=run_id, thread_id="t", superstep=0,
                  kind="node_end", data={"node": "writer", "writes": {"text": value}}),
            Event(seq=2, ts=102, run_id=run_id, thread_id="t", superstep=0,
                  kind="run_end", data={"state": {"text": value}}),
        ]
        target.write_text("".join(event.to_json() + "\n" for event in events), encoding="utf-8")
        return target

    def check_pair(self, first, second, expected, related):
        # Exercise the shipped CLI, not a mocked handler or reordered make_server.
        process = subprocess.Popen(
            [sys.executable, "-u", "-m", "lens_harness", "serve", str(first), str(second),
             "--port", "0"], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8")
        lines = queue.Queue()
        def output():
            for line in process.stdout:
                lines.put(line)
            lines.put(None)
        reader = threading.Thread(target=output, daemon=True)
        reader.start()
        try:
            base = None
            while base is None:
                line = lines.get(timeout=20)
                self.assertIsNotNone(line, "CLI terminated before announcing HTTP endpoint")
                if "diff : http://" in line:
                    base = line.split("diff : ", 1)[1].split("/compare", 1)[0].strip()
            def get(route):
                with urllib.request.urlopen(base + route, timeout=10) as response:
                    return json.load(response)
            listing = get("/api/studio_traces")
            self.assertEqual(listing["startup_pair"], [first.name, second.name])
            data = get("/api/diff")
            self.assertEqual([data["a"]["trace"], data["b"]["trace"]], expected)
            if related:
                self.assertEqual(data["a"]["run_id"], "real-parent")
                self.assertEqual(data["b"]["parent_run_id"], "real-parent")
                self.assertEqual(data["first_divergence"]["kind"], "node_end")
                self.assertNotIn("parent_run_id", data["first_divergence"]["changed_fields"])
                self.assertIsNotNone(data["provenance_first"])
            # Explicit selectors must stay reversible, even for parent/fork pairs.
            swapped = get("/api/diff?a=" + second.name + "&b=" + first.name)
            self.assertEqual([swapped["a"]["trace"], swapped["b"]["trace"]],
                             [second.name, first.name])
            env = {**os.environ, "BASE_URL": base, "EXPECTED_A": expected[0],
                   "EXPECTED_B": expected[1], "EXPECT_RELATED": "1" if related else "0"}
            page = subprocess.run(["node", "tests/test_compare_startup.cjs"], cwd=ROOT,
                                  env=env, capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertEqual(page.returncode, 0, page.stdout + page.stderr)
            if os.environ.get("LENS_COMPARE_BROWSER") == "1":
                browser = subprocess.run(["node", "tests/test_compare_browser.cjs"], cwd=ROOT,
                                         env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
                self.assertEqual(browser.returncode, 0, browser.stdout + browser.stderr)
                print(browser.stdout)
        finally:
            process.terminate()
            process.wait(timeout=10)
            reader.join(timeout=2)
            process.stdout.close()

    def test_parent_and_fork_in_both_cli_orders_with_renamed_files(self):
        # Names and equal timestamps offer no lineage hints.
        parent = self.trace("z-renamed.jsonl", "real-parent")
        fork = self.trace("a-renamed.jsonl", "real-child", "real-parent", "fork")
        for first, second in [(parent, fork), (fork, parent)]:
            with self.subTest(first=first.name):
                self.check_pair(first, second, [parent.name, fork.name], True)

    def test_unrelated_runs_preserve_cli_order_in_both_directions(self):
        first = self.trace("fork-looking.jsonl", "unrelated-a", "absent-parent")
        second = self.trace("parent-looking.jsonl", "unrelated-b")
        for a, b in [(first, second), (second, first)]:
            with self.subTest(first=a.name):
                self.check_pair(a, b, [a.name, b.name], False)

    def test_empty_trace_does_not_invent_a_relationship(self):
        first = self.trace("empty.jsonl", "unused", empty=True)
        second = self.trace("full.jsonl", "real-child", "unused")
        self.check_pair(first, second, [first.name, second.name], False)

    def test_startup_pair_reuses_studio_selectors_but_reads_file_lineage(self):
        parent = self.trace("real-parent.jsonl", "real-parent")
        fork = self.trace("real-child.jsonl", "real-child", "real-parent", "fork")
        session = SimpleNamespace(runs=[{"run_id": "real-parent"},
                                       {"run_id": "real-child", "parent_run_id": "stale"}],
                                  trace_dir=str(self.directory))
        server = make_server(str(fork), compare_path=str(parent), port=0)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        with patch("lens_harness.studio.get_session", return_value=session):
            worker.start()
            try:
                base = "http://127.0.0.1:" + str(server.server_address[1])
                with urllib.request.urlopen(base + "/api/studio_traces", timeout=10) as response:
                    listing = json.load(response)
                self.assertEqual(listing["startup_pair"], ["real-child", "real-parent"])
                self.assertEqual(len(listing["runs"]), 2)
                self.assertEqual(listing["runs"][0]["parent_run_id"], "real-parent")
                env = {**os.environ, "BASE_URL": base, "EXPECTED_A": parent.name,
                       "EXPECTED_B": fork.name, "SELECTOR_A": "real-parent",
                       "SELECTOR_B": "real-child", "EXPECT_RELATED": "1"}
                page = subprocess.run(["node", "tests/test_compare_startup.cjs"], cwd=ROOT,
                                      env=env, capture_output=True, text=True, encoding="utf-8", timeout=30)
                self.assertEqual(page.returncode, 0, page.stdout + page.stderr)
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
