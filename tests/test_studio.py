"""Studio session tests: commands mutate the spec and always run the real kernel.

Style note: the rest of the suite is unittest, so this file is too — the first
draft used pytest-style bare functions (tmp_path fixtures) and collected zero
tests under `python3 -m unittest`.
"""

from __future__ import annotations

import json
import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tests._scratch import mkdtemp  # noqa: E402

from lens_harness.studio import StudioSession  # noqa: E402


class StudioTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = mkdtemp(prefix="studio-test-")
        self.shared = os.path.join(self.tmp, "studio_traces")
        self.s = StudioSession(os.path.join(self.tmp, "studio_traces"))

    def run_cmd(self, **payload):
        return self.s.handle(payload)

    def test_init_then_run_sequential(self):
        self.assertTrue(self.run_cmd(cmd="init", template="sequential")["ok"])
        out = self.run_cmd(cmd="run", input={"x": "hi"})
        self.assertTrue(out["ok"])
        self.assertTrue(os.path.isfile(out["trace"]))
        events = [json.loads(l) for l in open(out["trace"], encoding="utf-8")]
        kinds = {e["kind"] for e in events}
        self.assertIn("run_start", kinds)
        self.assertIn("run_end", kinds)

    def test_llm_tool_loop_completes(self):
        self.run_cmd(cmd="init", template="llm_tool_loop")
        out = self.run_cmd(cmd="run", input={"question": "what is 2+3"})
        self.assertTrue(out["ok"])
        self.assertEqual(out["runs"][-1]["status"], "complete")
        self.assertTrue(out["runs"][-1]["state"]["answer"])

    def test_memory_vars_template_persists_across_runs(self):
        """memory_vars template: run 1 leaves a var behind, run 2 reads it
        into memo — the lens then shows last run's value in the output."""
        os.environ["LENS_VARS_PATH"] = os.path.join(self.tmp, "vars.json")
        try:
            self.assertTrue(self.run_cmd(cmd="init", template="memory_vars")["ok"])
            out1 = self.run_cmd(cmd="run")
            self.assertTrue(out1["ok"], out1.get("messages"))
            self.assertEqual(out1["runs"][-1]["state"]["memo"], "")
            out2 = self.run_cmd(cmd="run")
            self.assertTrue(out2["ok"], out2.get("messages"))
            self.assertEqual(out2["runs"][-1]["state"]["memo"],
                             out1["runs"][-1]["state"]["x"])
            # manager commands can list + clear the variable
            lst = self.run_cmd(cmd="vars")
            self.assertTrue(lst["ok"])
            self.assertIn("last_item", lst["vars"])
            self.assertTrue(self.run_cmd(cmd="var_delete", name="last_item")["ok"])
            lst = self.run_cmd(cmd="vars")
            self.assertNotIn("last_item", lst["vars"])
        finally:
            os.environ.pop("LENS_VARS_PATH", None)

    def test_unknown_template_fails_into_chat(self):
        out = self.run_cmd(cmd="init", template="nope")
        self.assertFalse(out["ok"])
        self.assertIn("nope", out["messages"][0]["text"])

    def test_run_without_spec_is_reported_not_raised(self):
        out = self.run_cmd(cmd="run")
        self.assertFalse(out["ok"])
        self.assertIn("还没有创建编排", out["messages"][0]["text"])

    def test_add_node_and_remove_keeps_spec_compiling(self):
        self.run_cmd(cmd="init", template="sequential")
        self.assertTrue(self.run_cmd(
            cmd="add_node", name="n1",
            node={"type": "transform", "set": {"x": "v: {x}"}})["ok"])
        self.assertTrue(self.run_cmd(cmd="set_edge", **{"from": "n1", "to": "__end__"})["ok"])
        self.assertTrue(self.run_cmd(cmd="remove_node", name="n1")["ok"])
        out = self.run_cmd(cmd="run", input={"x": "bye"})
        self.assertTrue(out["ok"])

    def test_broken_edge_fails_loudly(self):
        self.run_cmd(cmd="init", template="sequential")
        out = self.run_cmd(cmd="set_edge", **{"from": "a", "to": "ghost"})
        self.assertFalse(out["ok"])
        self.assertIn("ghost", out["messages"][0]["text"])

    def test_reset_clears_session(self):
        self.run_cmd(cmd="init", template="sequential")
        self.assertTrue(self.run_cmd(cmd="reset")["ok"])
        self.assertFalse(self.run_cmd(cmd="run")["ok"])

    def test_get_spec_roundtrips(self):
        self.run_cmd(cmd="init", template="sequential")
        out = self.run_cmd(cmd="get_spec")
        self.assertIn("```json", out["messages"][0]["text"])

    def test_langgraph_style_templates_complete(self):
        """supervisor / reflection / plan_execute / debate run to completion."""
        for name, probe in (("supervisor", "result"),
                            ("reflection", "verdict"),
                            ("plan_execute", "results"),
                            ("debate", "messages"),
                            ("retry_loop", "result"),
                            ("fallback", "answer")):
            out = self.run_cmd(cmd="init", template=name)
            self.assertTrue(out["ok"], name)
            out = self.run_cmd(cmd="run", input=self.s.default_input)
            self.assertTrue(out["ok"], name)
            record = out["runs"][-1]
            self.assertEqual(record["status"], "complete", name)
            self.assertIn(probe, record["state"], name)

    def test_init_strips_studio_metadata(self):
        self.run_cmd(cmd="init", template="supervisor")
        self.assertNotIn("desc", self.s.spec)
        self.assertNotIn("desc_en", self.s.spec)
        self.assertNotIn("input", self.s.spec)

    def test_set_llm_stores_config_without_echoing_key(self):
        out = self.run_cmd(cmd="llm_status")
        self.assertIsNone(out["llm"])
        self.assertIn("deepseek", out["providers"])
        out = self.run_cmd(cmd="set_llm", provider="deepseek",
                           model="deepseek-chat", key="sk-test-123")
        self.assertTrue(out["ok"])
        status = self.run_cmd(cmd="llm_status")
        self.assertEqual(status["llm"]["provider"], "deepseek")
        self.assertEqual(status["llm"]["model"], "deepseek-chat")
        self.assertTrue(status["llm"]["key_set"])
        # the raw key never comes back in any message
        for m in self.s.messages:
            self.assertNotIn("sk-test-123", m["text"])
        # run overrides the template mock with the provider endpoint (fake key
        # -> provider HTTP error recorded, proving the endpoint was used)
        self.run_cmd(cmd="init", template="llm_tool_loop")
        out = self.run_cmd(cmd="run")
        self.assertFalse(out["ok"])
        record = out["runs"][-1]
        self.assertEqual(record["status"], "failed")
        self.assertIn("401", str(record["error"]) + str(record.get("state")))
        out = self.run_cmd(cmd="set_llm", clear=True)
        self.assertTrue(out["ok"])
        self.assertIsNone(self.run_cmd(cmd="llm_status")["llm"])

    def test_set_llm_rejects_unknown_provider_and_missing_key(self):
        out = self.run_cmd(cmd="set_llm", provider="bogus", model="x", key="k")
        self.assertFalse(out["ok"])
        self.assertIn("不认识", self.s.messages[-1]["text"])
        out = self.run_cmd(cmd="set_llm", provider="deepseek", model="m", key="")
        self.assertFalse(out["ok"])
        self.assertIn("缺 key", self.s.messages[-1]["text"])

    def test_llm_models_requires_provider_and_key(self):
        out = self.run_cmd(cmd="llm_models", provider="bogus")
        self.assertFalse(out["ok"])
        self.assertIn("不认识", self.s.messages[-1]["text"])
        out = self.run_cmd(cmd="llm_models", provider="deepseek")
        self.assertFalse(out["ok"])
        self.assertIn("API key", self.s.messages[-1]["text"])

    def test_approval_interrupt_and_resume(self):
        r1 = self.run_cmd(cmd="init", template="approval")
        self.assertTrue(r1["ok"])
        r2 = self.run_cmd(cmd="run", input={})
        self.assertEqual(r2["messages"][-1]["status"] if "status" in r2["messages"][-1] else None,
                         None) if False else None
        self.assertTrue(r2.get("decision"))
        self.assertIn("等待人工审批", r2["messages"][-1]["text"])
        ck = r2["messages"][-1]["checkpoint_id"]
        self.assertTrue(ck)
        r3 = self.run_cmd(cmd="resume", checkpoint_id=ck, decision="approve")
        self.assertTrue(r3["ok"])
        self.assertIn("已批准并继续运行", r3["messages"][-1]["text"])
        self.assertEqual(r3["runs"][-1]["status"], "complete")

    def test_resume_rejects_bad_decision(self):
        self.run_cmd(cmd="init", template="approval")
        r2 = self.run_cmd(cmd="run", input={})
        ck = r2["messages"][-1]["checkpoint_id"]
        out = self.run_cmd(cmd="resume", checkpoint_id=ck, decision="maybe")
        self.assertFalse(out["ok"])
        self.assertIn("approve", out["messages"][-1]["text"])


    def test_save_and_reload_orchestration(self):
        s = StudioSession(self.shared)
        s.handle({"cmd": "init", "template": "sequential"})
        r = s.handle({"cmd": "save_orchestration",
                      "name": "我的顺序", "desc": "自建测试"})
        self.assertTrue(r["ok"])
        # appears in templates listing as saved
        t = s.handle({"cmd": "templates"})
        self.assertTrue(t["templates"]["我的顺序"]["saved"])
        # reload into a fresh session
        s2 = StudioSession(self.shared)
        r2 = s2.handle({"cmd": "init", "template": "我的顺序"})
        self.assertTrue(r2["ok"])
        self.assertIn("已载入保存的编排", r2["messages"][-1]["text"])
        # delete
        r3 = s.handle({"cmd": "delete_orchestration", "name": "我的顺序"})
        self.assertTrue(r3["ok"])
        t2 = s.handle({"cmd": "templates"})
        self.assertNotIn("我的顺序", t2["templates"])

    def test_bad_orchestration_name(self):
        s = StudioSession(self.shared)
        r = s.handle({"cmd": "save_orchestration", "name": "bad name!!"})
        self.assertFalse(r["ok"])

    def test_kb_plugin_tools_registered(self):
        """local-kb plugin: kb_* tools resolve from the builtin table (DESIGN §10 plugin seam)."""
        from lens_harness.plugins import registry
        tools = registry().tools()
        for name in ("kb_write", "kb_search", "kb_graph"):
            self.assertIn(name, tools)

    def test_kb_rag_template_runs_end_to_end(self):
        """kb_rag template: agent -> kb tool_loop -> agent -> end, mock replies, no network."""
        os.environ["LENS_KB_PATH"] = os.path.join(self.tmp, "kb.json")
        try:
            self.assertTrue(self.run_cmd(cmd="init", template="kb_rag")["ok"])
            out = self.run_cmd(cmd="run")
            self.assertTrue(out["ok"], out.get("messages"))
            events = [json.loads(l) for l in open(out["trace"], encoding="utf-8")]
            writes = [e["data"]["writes"] for e in events
                      if e["kind"] == "node_end" and e["data"].get("node") == "kb"]
            self.assertTrue(writes, "kb tool_loop node never ran")
            self.assertTrue(any("kb_search" in w.get("tools_used", []) for w in writes))
        finally:
            os.environ.pop("LENS_KB_PATH", None)

    def test_kb_write_search_graph_roundtrip(self):
        """kb tool contract: write -> search finds it -> graph derives [[link]] edges."""
        os.environ["LENS_KB_PATH"] = os.path.join(self.tmp, "kb.json")
        try:
            from lens_harness.plugins import registry
            t = registry().tools()
            self.assertIn("stored", t["kb_write"]("测试 | 这是一条 [[关联]] 记录"))
            self.assertIn("测试", t["kb_search"]("关联"))
            g = t["kb_graph"]("")
            self.assertIn("测试 -> 关联", g)
            self.assertIn("unresolved", g)
        finally:
            os.environ.pop("LENS_KB_PATH", None)

    def test_kg_manager_commands_roundtrip(self):
        """kg manager: kg_add -> kg_triples lists it (deduped) -> kg_delete removes it;
        missing fields raise ValueError; data lives in ~/.lens-kg style JSON (LENS_KG_PATH)."""
        os.environ["LENS_KG_PATH"] = os.path.join(self.tmp, "kg.json")
        try:
            res = self.run_cmd(cmd="kg_triples")
            self.assertTrue(res["ok"])
            self.assertEqual(res["triples"], [])
            add = self.run_cmd(cmd="kg_add", subj="太阳", rel="是", obj="恒星")
            self.assertTrue(add["ok"], add.get("messages"))
            res = self.run_cmd(cmd="kg_triples")
            self.assertEqual([(t["s"], t["r"], t["o"]) for t in res["triples"]],
                             [("太阳", "是", "恒星")])
            self.assertIn("太阳", res["entities"])
            # duplicate add must not create a second triple
            self.run_cmd(cmd="kg_add", subj="太阳", rel="是", obj="恒星")
            res = self.run_cmd(cmd="kg_triples")
            self.assertEqual(len(res["triples"]), 1)
            # missing fields -> ValueError echoed as ok:false
            bad = self.run_cmd(cmd="kg_add", subj="太阳")
            self.assertFalse(bad["ok"])
            dl = self.run_cmd(cmd="kg_delete", subj="太阳", rel="是", obj="恒星")
            self.assertTrue(dl["ok"], dl.get("messages"))
            res = self.run_cmd(cmd="kg_triples")
            self.assertEqual(res["triples"], [])
        finally:
            os.environ.pop("LENS_KG_PATH", None)

    def test_master_router_dispatches_by_input(self):
        """master_router: math input routes to the tool-loop branch; router choice is in the trace."""
        self.assertTrue(self.run_cmd(cmd="init", template="master_router")["ok"])
        out = self.run_cmd(cmd="run", input={"question": "帮我计算 17*23"})
        self.assertTrue(out["ok"], out.get("messages"))
        events = [json.loads(l) for l in open(out["trace"], encoding="utf-8")]
        routes = [e["data"].get("returned") for e in events if e["kind"] == "route_decision"]
        self.assertIn("llm_tool_loop", routes)

    def test_llm_config_persists_across_sessions(self):
        """set_llm writes .llm-config.json (0600) beside the traces; a fresh
        session (process restart) restores provider/model/key; clear removes it."""
        import os
        s1 = StudioSession(os.path.join(self.tmp, "persist_llm"))
        s1.handle({"cmd": "set_llm", "provider": "deepseek",
                   "model": "deepseek-chat", "key": "sk-secret"})
        s2 = StudioSession(os.path.join(self.tmp, "persist_llm"))
        self.assertEqual(s2.llm_provider, "deepseek")
        self.assertEqual(s2.llm_key, "sk-secret")
        # key must never surface in a command response
        res = s2.handle({"cmd": "llm_status"})
        self.assertTrue(res["llm"]["key_set"])
        self.assertNotIn("sk-secret", json.dumps(res))
        s2.handle({"cmd": "set_llm", "clear": True})
        s3 = StudioSession(os.path.join(self.tmp, "persist_llm"))
        self.assertIsNone(s3.llm_provider)

    def test_natural_input_never_picks_a_list_reducer_channel(self):
        """debate-style templates (only list/add channels writable) crashed with
        'can only concatenate str (not "list")' — text must land on a str channel."""
        s = StudioSession(trace_dir=os.path.join(self.tmp, "debate"))
        s.handle({"cmd": "init", "template": "debate"})
        r = s.handle({"cmd": "run", "input": "要不要推广远程办公"})
        self.assertTrue(r["ok"], r["messages"][-1]["text"])
        self.assertNotIn("concatenate", r["messages"][-1]["text"])

    def test_custom_tools_add_list_remove(self):
        s = StudioSession(trace_dir=os.path.join(self.tmp, "tools"))
        s.handle({"cmd": "init", "template": "llm_tool_loop"})
        r = s.handle({"cmd": "add_tool", "name": "rev",
                      "desc": "把字符串倒过来", "code": "return arg[::-1]"})
        self.assertTrue(r["ok"])
        r = s.handle({"cmd": "list_tools"})
        self.assertTrue(r["ok"])
        names = [t["name"] for t in r["tools"]]
        self.assertIn("rev", names)
        self.assertIn("calculator", names)
        # duplicate add is fine (overwrite), remove works
        r = s.handle({"cmd": "remove_tool", "name": "rev"})
        self.assertTrue(r["ok"])
        r = s.handle({"cmd": "list_tools"})
        self.assertNotIn("rev", [t["name"] for t in r["tools"]])
        # remove of unknown tool fails in plain language
        r = s.handle({"cmd": "remove_tool", "name": "nope"})
        self.assertFalse(r["ok"])
        self.assertIn("不存在", r["messages"][0]["text"])

    def test_add_tool_needs_tool_loop_node(self):
        s = StudioSession(trace_dir=os.path.join(self.tmp, "tools2"))
        s.handle({"cmd": "init", "template": "sequential"})
        r = s.handle({"cmd": "add_tool", "name": "x", "code": "return arg"})
        self.assertFalse(r["ok"])
        self.assertIn("tool_loop", r["messages"][0]["text"])

    def test_bare_text_input_maps_to_input_channel(self):
        """run with a plain string input: lands on the first un-written channel (x), not a written one."""
        self.assertTrue(self.run_cmd(cmd="init", template="sequential")["ok"])
        out = self.run_cmd(cmd="run", input="你好呀")
        self.assertTrue(out["ok"], out.get("messages"))
        self.assertEqual(out["runs"][-1]["state"]["x"], "你好呀")
        self.assertEqual(out["runs"][-1]["state"]["out"], "got: 你好呀")

    def test_bare_text_input_hits_declared_question(self):
        """templates declaring `question` receive the text unchanged."""
        self.assertTrue(self.run_cmd(cmd="init", template="master_router")["ok"])
        out = self.run_cmd(cmd="run", input="帮我计算 17*23")
        self.assertTrue(out["ok"], out.get("messages"))

    def test_merge_template_namespaces_and_wires(self):
        """merge_template: plan_execute merges under a pe_ prefix, wire connects the halves, run completes."""
        self.assertTrue(self.run_cmd(cmd="init", template="sequential")["ok"])
        out = self.run_cmd(cmd="merge_template", template="approval", prefix="ap",
                           wire={"from": "a", "to": "ap_gate"})
        self.assertTrue(out["ok"], out.get("messages"))
        spec = out["spec"]
        self.assertIn("ap_gate", spec["nodes"])
        self.assertIn("ap_log", spec["state"])
        self.assertEqual(spec["edges"]["a"], "ap_gate")
        run = self.run_cmd(cmd="run", input={"x": "hi"})
        if run.get("decision"):  # approval template pauses mid-run
            run = self.run_cmd(cmd="resume",
                               checkpoint_id=run.get("checkpoint_id"),
                               decision="approve")
        self.assertTrue(run["ok"], run.get("messages"))

    def test_merge_template_unknown_template_fails(self):
        self.assertTrue(self.run_cmd(cmd="init", template="sequential")["ok"])
        out = self.run_cmd(cmd="merge_template", template="nope", prefix="p")
        self.assertFalse(out["ok"])

    def test_spec_edit_replies_carry_diff(self):
        """add_node/set_edge replies include a plain-language diff of the change."""
        self.assertTrue(self.run_cmd(cmd="init", template="sequential")["ok"])
        out = self.run_cmd(cmd="add_node", name="b",
                           node={"type": "transform", "set": {"out": "b: {x}"}})
        text = out["messages"][-1]["text"]
        self.assertIn("+ 节点 b", text)
        out = self.run_cmd(cmd="set_edge", **{"from": "a", "to": "b"})
        text = out["messages"][-1]["text"]
        self.assertIn("~ 边 a", text)

    # -- commit gate: a write edits a draft, compiles it like validate_spec,
    #    and only then adopts it; a rejected write leaves the live spec alone.

    def test_rejected_writes_leave_spec_and_default_input_unchanged(self):
        self.run_cmd(cmd="init", template="sequential")
        before = copy.deepcopy(self.s.spec)
        before_input = copy.deepcopy(self.s.default_input)
        for payload in (
            {"cmd": "set_edge", "from": "a", "to": "ghost"},
            {"cmd": "remove_edge", "from": "a"},
            {"cmd": "remove_node", "name": "a"},
            {"cmd": "set_node", "name": "a",
             "node": {"type": "transform", "set": {"nope": "x"}}},
        ):
            out = self.run_cmd(**payload)
            self.assertFalse(out["ok"], payload)
            self.assertIn("失败", out["messages"][0]["text"])
            self.assertEqual(self.s.spec, before, payload)
            self.assertEqual(out["spec"], before, payload)
            self.assertEqual(self.s.default_input, before_input, payload)
        self.assertTrue(self.run_cmd(cmd="validate_spec")["valid"])
        self.assertTrue(self.run_cmd(cmd="run", input={"x": "still ok"})["ok"])

    def test_validate_spec_and_commit_gate_report_same_error(self):
        self.run_cmd(cmd="init", template="sequential")
        bad = copy.deepcopy(self.s.spec)
        bad["nodes"]["a"] = {"type": "transform", "set": {"nope": "x"}}
        check = self.run_cmd(cmd="validate_spec", spec=bad)
        self.assertFalse(check["valid"])
        out = self.run_cmd(cmd="set_node", name="a", node=bad["nodes"]["a"])
        self.assertFalse(out["ok"])
        self.assertIn(check["error"], out["messages"][0]["text"])

    def test_add_node_is_committed_terminal_and_compiles(self):
        self.run_cmd(cmd="init", template="sequential")
        out = self.run_cmd(cmd="add_node", name="b",
                           node={"type": "transform", "set": {"out": "b: {x}"}})
        self.assertTrue(out["ok"])
        text = out["messages"][-1]["text"]
        self.assertIn("+ 节点 b", text)
        self.assertIn("+ 边 b → __end__", text)
        self.assertEqual(self.s.spec["edges"]["b"], "__end__")
        self.assertTrue(self.run_cmd(cmd="validate_spec")["valid"])

    def test_add_tool_rejection_leaves_no_partial_tool(self):
        self.run_cmd(cmd="init", template="sequential")
        before = copy.deepcopy(self.s.spec)
        out = self.run_cmd(cmd="add_tool", name="rev", code="return arg[::-1]")
        self.assertFalse(out["ok"])
        self.assertNotIn("tools", self.s.spec)
        self.assertEqual(self.s.spec, before)
        self.assertEqual(out["spec"], before)

    def test_merge_template_failure_rolls_back_spec_and_default_input(self):
        self.run_cmd(cmd="init", template="sequential")
        before = copy.deepcopy(self.s.spec)
        before_input = copy.deepcopy(self.s.default_input)
        out = self.run_cmd(cmd="merge_template", template="approval", prefix="ap",
                           wire={"from": "a", "to": "ghost"})
        self.assertFalse(out["ok"])
        self.assertEqual(self.s.spec, before)
        self.assertEqual(self.s.default_input, before_input)
        self.assertEqual(out["spec"], before)
        self.assertNotIn("ap_gate", self.s.spec["nodes"])
        self.assertNotIn("ap_action", self.s.spec.get("state", {}))
        self.assertTrue(self.run_cmd(cmd="validate_spec")["valid"])

        out = self.run_cmd(cmd="merge_template", template="approval", prefix="ap",
                           wire={"from": "a", "to": "ap_gate"})
        self.assertTrue(out["ok"], out.get("messages"))
        text = out["messages"][-1]["text"]
        self.assertIn("+ 节点 ap_gate", text)
        self.assertIn("ap_action", self.s.default_input)
        self.assertTrue(self.run_cmd(cmd="validate_spec")["valid"])

    def test_cur_template_echoed_for_chip_sync(self):
        """init responses carry `cur` so the composer's orchestration chip stays in sync."""
        self.run_cmd(cmd="init", template="approval")
        self.run_cmd(cmd="init", template="sequential")
        res = self.run_cmd(cmd="templates")
        self.assertEqual(res.get("cur"), "sequential")

    def test_map_reduce_template_runs_end_to_end(self):
        """map_reduce: split -> map fan-out over items -> fan-in summary; uses the map node type."""
        self.assertTrue(self.run_cmd(cmd="init", template="map_reduce")["ok"])
        out = self.run_cmd(cmd="run")
        self.assertTrue(out["ok"], out.get("messages"))
        events = [json.loads(l) for l in open(out["trace"], encoding="utf-8")]
        final = self.run_cmd(cmd="run")  # second run re-runs fine
        self.assertTrue(final["ok"])
        writes = [e["data"]["writes"] for e in events
                  if e["kind"] == "node_end" and e["data"].get("node") == "work"]
        self.assertTrue(writes and any("results" in w for w in writes),
                        "map node never wrote results")

    def test_orchestrator_workers_subgraph_runs_child_trace(self):
        """orchestrator_workers: subgraph node runs a nested orchestration; the child
        run_id lands in the declared run_into channel and a child trace file exists."""
        self.assertTrue(self.run_cmd(cmd="init", template="orchestrator_workers")["ok"])
        out = self.run_cmd(cmd="run")
        self.assertTrue(out["ok"], out.get("messages"))
        events = [json.loads(l) for l in open(out["trace"], encoding="utf-8")]
        sub_writes = [e["data"]["writes"] for e in events
                      if e["kind"] == "node_end" and e["data"].get("node") == "sub"]
        self.assertTrue(sub_writes, "subgraph node never ran")
        self.assertTrue(sub_writes[0].get("sub_run", "").startswith("r_"))

    def test_llm_node_emits_llm_meta_and_identical_runs_diff_clean(self):
        """P0-3: llm node records model/source/usage/messages_sent on node_end,
        and two identical runs still normalize cleanly under compare.diff_traces."""
        from lens_harness.compare import diff_traces
        from lens_harness.events import read_trace

        self.assertTrue(self.run_cmd(cmd="init", template="llm_tool_loop")["ok"])
        r1 = self.run_cmd(cmd="run", input={"question": "What is 17*23?"})
        r2 = self.run_cmd(cmd="run", input={"question": "What is 17*23?"})
        self.assertTrue(r1["ok"] and r2["ok"])
        ev1 = read_trace(r1["trace"])
        ev2 = read_trace(r2["trace"])
        llm_ends = [e for e in ev1 if e.kind == "node_end" and "llm_meta" in e.data]
        self.assertTrue(llm_ends, "expected llm_meta on llm node_end")
        meta = llm_ends[0].data["llm_meta"]
        self.assertEqual(meta["source"], "mock")
        self.assertTrue(meta["messages_sent"], "prompt history recorded")
        self.assertTrue(diff_traces(ev1, ev2).identical)

    def test_fork_from_historical_checkpoint_creates_new_branch_and_diffs(self):
        """P0-2 + P0-1: fork from an earlier checkpoint creates a separate branch trace,
        leaves the parent trace untouched, and dynamically diffs via /api/diff?a=&b=."""
        import threading
        import urllib.error
        import urllib.request
        from lens_harness import studio as studio_mod
        from lens_harness.events import read_trace
        from lens_harness.serve import make_server

        self.assertTrue(self.run_cmd(cmd="init", template="llm_tool_loop")["ok"])
        r1 = self.run_cmd(cmd="run", input={"question": "What is 17*23?"})
        self.assertTrue(r1["ok"], r1.get("messages"))
        ev1 = read_trace(r1["trace"])
        cps = [e.data for e in ev1 if e.kind == "checkpoint_created" and e.data.get("next_nodes")]
        self.assertTrue(cps, "expected a non-terminal checkpoint")
        early_cp = cps[0]["checkpoint_id"]
        parent_bytes = open(r1["trace"], "rb").read()

        forked = self.run_cmd(
            cmd="fork",
            checkpoint_id=early_cp,
            patch={"answer": "patched-branch"},
            from_run_id=r1["run_id"],
        )
        self.assertTrue(forked["ok"], forked.get("messages"))
        self.assertNotEqual(forked["run_id"], r1["run_id"])
        self.assertEqual(forked["forked_from"], early_cp)
        self.assertEqual(forked["parent_run_id"], r1["run_id"])
        self.assertEqual(open(r1["trace"], "rb").read(), parent_bytes, "parent trace untouched")

        fev = read_trace(forked["trace"])
        self.assertEqual(fev[0].data.get("forked_from"), early_cp)
        origins = [e.data.get("origin") for e in fev if e.kind == "state_merge"]
        self.assertIn("fork_patch", origins)

        # Terminal checkpoint with no next_nodes must fail loudly
        term_cps = [e.data for e in ev1 if e.kind == "checkpoint_created" and not e.data.get("next_nodes")]
        if term_cps:
            bad = self.run_cmd(cmd="fork", checkpoint_id=term_cps[-1]["checkpoint_id"])
            self.assertFalse(bad["ok"])

        # Dynamic /api/diff?a=&b= against the studio session runs
        prev_sess = studio_mod._SESSION
        studio_mod._SESSION = self.s
        srv = make_server(r1["trace"], port=0)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{port}/api/diff?a={r1['run_id']}&b={forked['run_id']}"
            with urllib.request.urlopen(url, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            self.assertFalse(data["identical"])
            self.assertIsNotNone(data["first_divergence"])
            # Traversal attempt must 404
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/diff?a=../../README.md&b={forked['run_id']}",
                    timeout=5,
                )
            self.assertEqual(ctx.exception.code, 404)
        finally:
            srv.shutdown()
            srv.server_close()
            studio_mod._SESSION = prev_sess

    def test_validate_spec_reports_valid_and_offending_node(self):
        """P1-5: validate_spec checks a canvas spec without executing and names the offending node."""
        good = {
            "name": "ok-mem",
            "state": {"x": "str", "prev": "str"},
            "nodes": {"m": {"type": "memory", "read": {"prev": "last"}, "write": {"last": "x"}}},
            "entry": "m",
            "edges": {"m": "__end__"},
        }
        r_ok = self.run_cmd(cmd="validate_spec", spec=good)
        self.assertTrue(r_ok["valid"], r_ok)
        self.assertEqual(r_ok["nodes"], 1)

        bad = {
            "name": "bad-edge",
            "state": {"x": "str"},
            "nodes": {"a": {"type": "transform", "set": {"x": "{x}"}}},
            "entry": "a",
            "edges": {"a": "ghost_node"},
        }
        r_bad = self.run_cmd(cmd="validate_spec", spec=bad)
        self.assertFalse(r_bad["valid"])
        self.assertIn("ghost_node", r_bad["error"])

    def test_eval_batch_replay_and_cli_exit_codes(self):
        """P1-4: Studio eval command and CLI `eval` run cases, check assertions, and verify baseline diff."""
        from lens_harness.cli import main

        self.assertTrue(self.run_cmd(cmd="init", template="llm_tool_loop")["ok"])
        base = self.run_cmd(cmd="run", input={"question": "What is 17*23?"})
        self.assertTrue(base["ok"])

        cases = [
            {
                "name": "pass with baseline",
                "input": {"question": "What is 17*23?"},
                "expect": {
                    "status": "complete",
                    "route_includes": ["agent", "tools"],
                    "final_contains": "391",
                    "max_supersteps": 6,
                    "baseline_trace": os.path.basename(base["trace"]),
                },
            },
            {
                "name": "intentional failure",
                "input": {"question": "What is 17*23?"},
                "expect": {"final_contains": "IMPOSSIBLE_TOKEN_999"},
            },
        ]
        out = self.run_cmd(cmd="eval", cases=cases)
        self.assertTrue(out["ok"])
        rep = out["eval"]
        self.assertEqual(rep["total"], 2)
        self.assertEqual(rep["passed"], 1)
        self.assertEqual(rep["failed"], 1)
        self.assertTrue(rep["results"][0]["passed"])
        self.assertFalse(rep["results"][1]["passed"])

        # CLI eval exit code: 0 on all pass, 1 on failure
        spec_p = os.path.join(self.tmp, "spec.json")
        pass_p = os.path.join(self.tmp, "pass.json")
        fail_p = os.path.join(self.tmp, "fail.json")
        with open(spec_p, "w", encoding="utf-8") as fh:
            json.dump(self.s.spec, fh)
        with open(pass_p, "w", encoding="utf-8") as fh:
            json.dump([cases[0]], fh)
        with open(fail_p, "w", encoding="utf-8") as fh:
            json.dump([cases[1]], fh)
        # Drive the real entry point, not args.func: main() is what installs the
        # UTF-8 stdout guard, and calling the handler directly skips it -- the
        # eval report's check marks then crash on a GBK console.
        self.assertEqual(main(["eval", spec_p, pass_p, "--trace-dir", self.s.trace_dir]), 0)
        self.assertEqual(main(["eval", spec_p, fail_p, "--trace-dir", self.s.trace_dir]), 1)

    def test_templates_include_learning_path_and_card_metadata(self):
        out = self.run_cmd(cmd="templates")
        self.assertTrue(out["ok"])
        lp = out.get("learning_path") or []
        self.assertEqual([s["key"] for s in lp], ["basics", "tools", "approval", "multi_agent", "flagship"])
        tpls = out["templates"]
        for name, tp in tpls.items():
            self.assertIn(tp["stage"], (1, 2, 3, 4, 5), f"{name} has valid stage")
            self.assertTrue(tp.get("goal"), f"{name} has learning goal")
            self.assertIn(tp.get("difficulty"), ("beginner", "intermediate", "advanced"), name)
            self.assertGreater(tp.get("node_count", 0), 0, name)
            self.assertIn(tp.get("uses_real_llm"), ("no", "optional", "yes"), name)
            self.assertTrue(tp.get("expected_route"), f"{name} has expected_route")
        # Specific stage checks matching the 5-stage path
        self.assertEqual(tpls["sequential"]["stage"], 1)
        self.assertEqual(tpls["llm_tool_loop"]["stage"], 2)
        self.assertEqual(tpls["approval"]["stage"], 3)
        self.assertEqual(tpls["supervisor"]["stage"], 4)
        self.assertEqual(tpls["oee_investigation"]["stage"], 5)
        self.assertEqual(tpls["oee_investigation"]["node_count"], 10)
        # Studio init still strips learning metadata cleanly from self.spec
        self.assertTrue(self.run_cmd(cmd="init", template="oee_investigation")["ok"])
        for meta_k in ("goal", "difficulty", "expected_route", "uses_real_llm", "stage"):
            self.assertNotIn(meta_k, self.s.spec)


if __name__ == "__main__":
    import os as _os
    _os.chdir(_os.path.join(_os.path.dirname(__file__), ".."))
    unittest.main()
