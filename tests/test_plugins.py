import json, os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests._scratch import mkdtemp

from lens_harness.plugins import PluginRegistry


class TestPlugins(unittest.TestCase):
    def _registry_with(self, tmp, manifest, py=None):
        os.makedirs(tmp, exist_ok=True)
        pdir = os.path.join(tmp, "demo")
        os.makedirs(pdir, exist_ok=True)
        with open(os.path.join(pdir, "plugin.json"), "w", encoding="utf-8") as fh:
            json.dump(manifest, fh)
        if py:
            with open(os.path.join(pdir, "code.py"), "w", encoding="utf-8") as fh:
                fh.write(py)
        reg = PluginRegistry()
        reg.scan(extra_dirs=[tmp])
        return reg

    def test_capability_tool_registered_and_toggleable(self):
        tmp = mkdtemp(prefix="plug-t1-")
        reg = self._registry_with(tmp, {
            "name": "demo", "kind": "capability",
            "tools": {"echo": "python:code.py:echo"},
        }, py="def echo(x):\n    return x\n")
        self.assertIn("echo", reg.tools())
        reg.set_enabled("demo", False)
        self.assertNotIn("echo", reg.tools())
        reg.set_enabled("demo", True)
        self.assertIn("echo", reg.tools())

    def test_ui_widget_registered(self):
        tmp = mkdtemp(prefix="plug-t2-")
        reg = self._registry_with(tmp, {
            "name": "w", "kind": "ui",
            "ui": [{"slot": "sidebar", "html": "<b>x</b>"}],
        })
        mine = [w for w in reg.widgets() if w.get("plugin") == "w"]
        self.assertEqual(len(mine), 1)

    def test_builtin_tool_reachable_in_build(self):
        from lens_harness.dsl import build_graph
        tmp = mkdtemp(prefix="plug-t3-")
        self._registry_with(tmp, {
            "name": "demo2", "kind": "capability",
            "tools": {"shout": "python:code.py:shout"},
        }, py="def shout(x):\n    return x.upper()\n")
        spec = {"name": "g", "state": {"x": "str", "out": "str"},
                "nodes": {"t": {"type": "tool_loop", "tools": {"t1": "builtin:shout"}}},
                "entry": "t", "edges": {"t": "__end__"}}
        graph = build_graph(spec)  # must not raise unknown-builtin
        self.assertTrue(graph)



# ---------------------------------------------------------------- kg plugin --


class KnowledgeGraphPluginTests(unittest.TestCase):
    """knowledge-graph plugin: tools + kg node type round-trip (§10 plugin types)."""

    def _kg_reg(self):
        import lens_harness.plugins as P
        os.environ["LENS_KG_PATH"] = os.path.join(mkdtemp(prefix="kg-test-"), "kg.json")
        reg = P.registry()
        reg.scan()
        return reg

    def test_kg_tools_round_trip(self):
        reg = self._kg_reg()
        t = reg.tools()
        self.assertIn("kg_add", t)
        self.assertIn("learned", t["kg_add"]("北京 | 是 | 中国首都"))
        self.assertIn("北京 --[是]--> 中国首都", t["kg_query"]("北京"))
        # duplicate add is idempotent
        self.assertIn("already known", t["kg_add"]("北京 | 是 | 中国首都"))
        self.assertIn("forgot 1", t["kg_forget"]("北京 | 是 | 中国首都"))
        self.assertIn("nothing known", t["kg_query"]("北京"))

    def test_kg_node_type_compiles_and_queries(self):
        from lens_harness.dsl import run_spec
        self._kg_reg()
        reg = self._kg_reg()
        reg.tools()["kg_add"]("北京 | 是 | 中国首都")
        spec = {
            "name": "kg-node-test",
            "state": {"entity": "str", "facts": ["str", "overwrite"]},
            "nodes": {"recall": {"type": "kg", "op": "query",
                                 "entity": "{entity}", "into": "facts"}},
            "entry": "recall", "edges": {"recall": "__end__"},
        }
        p = os.path.join(mkdtemp(prefix="spec-"), "spec.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(spec, fh, ensure_ascii=False)
        ev = run_spec(p, {"entity": "北京"}, trace_dir=mkdtemp(prefix="trace-"))
        writes = [e.data["writes"] for e in ev if e.kind == "node_end"]
        self.assertTrue(any("北京 --[是]--> 中国首都" in w.get("facts", "")
                            for w in writes))

    def test_kg_node_add_writes_kg_last(self):
        from lens_harness.dsl import run_spec
        self._kg_reg()
        spec = {
            "name": "kg-add-test",
            "state": {"topic": "str", "kg_last": "str"},
            "nodes": {"learn": {"type": "kg", "op": "add",
                                "subj": "{topic}", "rel": "属于", "obj": "知识图谱"}},
            "entry": "learn", "edges": {"learn": "__end__"},
        }
        p = os.path.join(mkdtemp(prefix="spec-"), "spec.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(spec, fh, ensure_ascii=False)
        ev = run_spec(p, {"topic": "三元组"}, trace_dir=mkdtemp(prefix="trace-"))
        writes = [e.data["writes"] for e in ev if e.kind == "node_end"]
        self.assertIn("learned: 三元组 --[属于]--> 知识图谱", writes[-1]["kg_last"])

    def test_kg_node_bad_op_fails_loudly(self):
        from lens_harness.dsl import build_graph
        self._kg_reg()
        spec = {
            "name": "kg-bad", "state": {"x": "str"},
            "nodes": {"n": {"type": "kg", "op": "merge"}},
            "entry": "n", "edges": {"n": "__end__"},
        }
        p = os.path.join(mkdtemp(prefix="spec-"), "spec.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(spec, fh, ensure_ascii=False)
        with self.assertRaises(ValueError):
            build_graph(p)


class KnowledgeBasePluginTests(unittest.TestCase):
    """local-kb plugin: CJK BM25 chunked search, kb_read, backlinks, tags, import, atomic writes."""

    def setUp(self):
        self._tmp = mkdtemp(prefix="kb-test-")
        self._prev_kb = os.environ.get("LENS_KB_PATH")
        os.environ["LENS_KB_PATH"] = os.path.join(self._tmp, "kb.json")

    def tearDown(self):
        import shutil
        if self._prev_kb is None:
            os.environ.pop("LENS_KB_PATH", None)
        else:
            os.environ["LENS_KB_PATH"] = self._prev_kb
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _kb_tools(self):
        import lens_harness.plugins as P
        reg = P.registry()
        reg.scan()
        return reg.tools()

    def test_cjk_natural_query_and_chunk_snippet_hit(self):
        """Chinese sentence without spaces must hit via CJK bigrams, and long docs must
        return the matching section chunk rather than blindly slicing the first 160 chars."""
        t = self._kb_tools()
        self.assertIn("kb_read", t)
        long_intro = "背景介绍：" + ("这是很长的前言占位内容用于测试分块召回。" * 18)
        body = long_intro + "\n\n## 核心原理\n知识图谱通过实体与三元组连接 [[RAG]] 与推理引擎 #架构"
        self.assertIn("stored '知识图谱'", t["kb_write"](f"知识图谱 | {body}"))
        self.assertIn("stored '索引页'", t["kb_write"]("索引页 | 参见 [[知识图谱]] 了解图结构 #rag"))

        # Natural Chinese question with no spaces and punctuation
        res = t["kb_search"]("什么是知识图谱的核心原理？")
        self.assertIn("hit(s):", res)
        self.assertIn("知识图谱", res)
        self.assertIn("核心原理", res)
        self.assertIn("三元组", res)

        # Tag filter
        tag_res = t["kb_search"]("tag:rag")
        tag_lines = tag_res.splitlines()
        self.assertEqual(tag_lines[0], "1 hit(s):", tag_res)
        self.assertEqual(len(tag_lines), 2, tag_res)
        self.assertTrue(tag_lines[1].startswith("[索引页]"), tag_res)

        # kb_read exposes full text, tags, outgoing links, and backlinks
        full = t["kb_read"]("知识图谱")
        self.assertIn("backlinks: 索引页", full)
        self.assertIn("links: [[RAG]]", full)
        self.assertIn("#架构", full)

        # kb_graph lists dangling target RAG and backlinks
        g_out = t["kb_graph"]("知识图谱")
        self.assertIn("知识图谱 -> RAG", g_out)
        self.assertIn("backlinks (pointing here): 索引页", g_out)
        self.assertIn("unresolved (write these next): RAG", g_out)

    def test_studio_kb_commands_edit_search_import_and_missing_delete(self):
        from lens_harness.studio import StudioSession
        s = StudioSession(os.path.join(self._tmp, "studio"))

        # Title containing pipe '|' works via structured write_doc
        r1 = s.handle({"cmd": "kb_write", "title": "A | B", "text": "links to [[Target]]", "tags": ["ops", "rag"]})
        self.assertTrue(r1["ok"], r1)

        # Rename & update via old_title
        r2 = s.handle({"cmd": "kb_write", "old_title": "A | B", "title": "A_renamed", "text": "updated [[Target]] #newtag"})
        self.assertTrue(r2["ok"], r2)
        docs_res = s.handle({"cmd": "kb_docs"})
        titles = [d["title"] for d in docs_res["docs"]]
        self.assertEqual(titles, ["A_renamed"])
        self.assertEqual(docs_res["dangling"], ["Target"])

        # Markdown import with split_h2
        md = "# Guide\nIntro text\n\n## Setup\nInstall Python 3.13\n\n## Replay\nScrub JSONL traces"
        imp = s.handle({"cmd": "kb_import", "files": [{"name": "guide.md", "content": md}], "split_h2": True})
        self.assertTrue(imp["ok"], imp)
        self.assertEqual(len(imp["imported"]), 3)

        # Live Studio kb_search
        sr = s.handle({"cmd": "kb_search", "query": "Scrub JSONL"})
        self.assertTrue(sr["ok"] and sr["hits"])
        self.assertEqual(sr["hits"][0]["title"], "Guide / Replay")

        # Deleting a non-existent title must fail loudly
        bad_del = s.handle({"cmd": "kb_delete", "title": "does-not-exist"})
        self.assertFalse(bad_del["ok"])

    def test_atomic_write_and_bare_filename_path(self):
        import concurrent.futures
        from lens_harness.studio import StudioSession
        _, mod = StudioSession._kb_db()
        cwd = os.getcwd()
        os.chdir(self._tmp)
        try:
            os.environ["LENS_KB_PATH"] = "bare_kb.json"
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                futs = [pool.submit(mod.write_doc, f"doc_{i}", f"body {i}") for i in range(12)]
                for f in futs:
                    f.result()
            data = mod.list_all_docs()
            self.assertEqual(len(data["docs"]), 12)
        finally:
            os.chdir(cwd)


class StockInvestorPluginTests(unittest.TestCase):
    def setUp(self):
        self._tmp = mkdtemp(prefix="lens-stock-test-")
        self._old_offline = os.environ.get("LENS_STOCK_OFFLINE")
        self._old_port = os.environ.get("LENS_STOCK_PORTFOLIO_PATH")
        self._old_kb = os.environ.get("LENS_KB_PATH")
        os.environ["LENS_STOCK_OFFLINE"] = "1"
        os.environ["LENS_STOCK_PORTFOLIO_PATH"] = os.path.join(self._tmp, "portfolio.json")
        os.environ["LENS_KB_PATH"] = os.path.join(self._tmp, "kb.json")

    def tearDown(self):
        if self._old_offline is None:
            os.environ.pop("LENS_STOCK_OFFLINE", None)
        else:
            os.environ["LENS_STOCK_OFFLINE"] = self._old_offline
        if self._old_port is None:
            os.environ.pop("LENS_STOCK_PORTFOLIO_PATH", None)
        else:
            os.environ["LENS_STOCK_PORTFOLIO_PATH"] = self._old_port
        if self._old_kb is None:
            os.environ.pop("LENS_KB_PATH", None)
        else:
            os.environ["LENS_KB_PATH"] = self._old_kb

    def test_plugin_templates_and_toggle_unwinding(self):
        reg = PluginRegistry(state_path=os.path.join(self._tmp, "state.json"))
        reg.scan()
        self.assertIn("stock-investor", reg.plugins)
        self.assertIn("stock_agent", reg.node_types())
        for tname in ("stock_quote", "stock_technicals", "stock_fundamentals",
                      "stock_screen", "stock_plan", "portfolio_show", "portfolio_trade"):
            self.assertIn(tname, reg.tools())
        tpls = reg.templates()
        self.assertIn("stock_invest_desk", tpls)
        self.assertIn("stock_screener", tpls)
        self.assertEqual(tpls["stock_invest_desk"]["_plugin"], "stock-investor")

        # Disabling cleanly unwinds tools, node types, and templates
        reg.set_enabled("stock-investor", False)
        self.assertNotIn("stock_quote", reg.tools())
        self.assertNotIn("stock_agent", reg.node_types())
        self.assertNotIn("stock_invest_desk", reg.templates())

        # Re-enabling restores them
        reg.set_enabled("stock-investor", True)
        self.assertIn("stock_quote", reg.tools())
        self.assertIn("stock_invest_desk", reg.templates())

    def test_indicator_math_and_all_seven_tools_offline(self):
        from lens_harness.studio import StudioSession
        sdata, _ = StudioSession._stock_mods()
        reg = PluginRegistry(state_path=os.path.join(self._tmp, "state.json"))
        reg.scan()
        tools = reg.tools()

        snap = sdata.get_stock_snapshot("贵州茅台")
        self.assertEqual(snap["ticker"], "600519.SH")
        self.assertEqual(snap["data_source"], "offline_snapshot")
        tech = sdata.compute_technicals(snap["bars"])
        self.assertGreaterEqual(tech["rsi14"], 0.0)
        self.assertLessEqual(tech["rsi14"], 100.0)
        self.assertGreater(tech["atr14"], 0.0)
        self.assertGreater(tech["resistance"], tech["support"])

        # Different screening strategies produce meaningfully different leaders
        div_top = sdata.screen_universe(style="dividend", market="CN", top_k=3)
        gro_top = sdata.screen_universe(style="growth", market="US", top_k=3)
        self.assertEqual(len(div_top), 3)
        self.assertEqual(len(gro_top), 3)
        self.assertIn(div_top[0]["ticker"], ("601088.SH", "600036.SH", "000858.SZ", "601318.SH"))
        self.assertIn(gro_top[0]["ticker"], ("NVDA", "META", "MSFT", "GOOGL"))

        # All 7 tools return coherent output with explicit disclaimer
        q_out = tools["stock_quote"]("600519")
        self.assertIn("贵州茅台", q_out)
        self.assertIn("免责声明", q_out)
        self.assertIn("RSI14", tools["stock_technicals"]("NVDA"))
        self.assertIn("安全边际", tools["stock_fundamentals"]("300750"))
        self.assertIn("多因子选股结果", tools["stock_screen"]("高股息 A股 前3"))
        self.assertIn("硬性止损位", tools["stock_plan"]("宁德时代 预算50万 稳健"))
        self.assertIn("0.00", tools["portfolio_show"](""))
        tr_out = tools["portfolio_trade"]("BUY | 300750 | 100 | 250 | 单元测试建仓")
        self.assertIn("模拟成交已记录", tr_out)
        self.assertIn("300750.SZ", tools["portfolio_show"](""))

    def test_stock_screener_studio_end_to_end(self):
        from lens_harness.studio import StudioSession
        s = StudioSession(os.path.join(self._tmp, "studio_scr"))
        tpls = s.handle({"cmd": "templates"})["templates"]
        self.assertIn("stock_screener", tpls)
        self.assertEqual(tpls["stock_screener"]["plugin"], "stock-investor")

        init_r = s.handle({"cmd": "init", "template": "stock_screener"})
        self.assertTrue(init_r["ok"], init_r)
        run_r = s.handle({"cmd": "run", "input": "高股息 A股 前4"})
        self.assertTrue(run_r["ok"], run_r)
        final = s.runs[-1]["state"]
        self.assertEqual(len(final["ranked_stocks"]), 4)
        self.assertTrue(all(x["market"] == "CN" for x in final["ranked_stocks"]))
        self.assertIn("多因子智能选股与配置指南", final["report"])
        self.assertIn("免责声明", final["report"])

    def test_stock_invest_desk_parallel_analysts_debate_and_approval(self):
        from lens_harness.studio import StudioSession
        s = StudioSession(os.path.join(self._tmp, "studio_desk"))
        self.assertTrue(s.handle({"cmd": "init", "template": "stock_invest_desk"})["ok"])

        # Run pauses at trade_approval interrupt
        run_r = s.handle({"cmd": "run", "input": "宁德时代 预算50万 稳健"})
        self.assertTrue(run_r.get("decision"), run_r)
        ckpt_id = run_r.get("checkpoint_id")
        self.assertTrue(ckpt_id)

        # Verify trace proves 4-way parallel analysts (ss 1) and 2-way parallel Bull/Bear (ss 2)
        with open(run_r["trace"], "r", encoding="utf-8") as fh:
            events = [json.loads(line) for line in fh if line.strip()]
        ss_nodes: dict[int, list[str]] = {}
        for ev in events:
            if ev.get("kind") == "superstep_start":
                pl = ev.get("data") or {}
                ss_nodes[ev["superstep"]] = pl.get("nodes") or []
        self.assertEqual(ss_nodes.get(0), ["market_data"])
        self.assertEqual(set(ss_nodes.get(1, [])), {"fundamentals", "technicals", "valuation", "sentiment"})
        self.assertEqual(set(ss_nodes.get(2, [])), {"bull_researcher", "bear_researcher"})
        self.assertEqual(ss_nodes.get(3), ["risk_manager"])
        self.assertEqual(ss_nodes.get(4), ["portfolio_manager"])
        self.assertEqual(ss_nodes.get(5), ["trade_approval"])

        paused_state = s.runs[-1]["state"]
        plan = paused_state["operation_plan"]
        self.assertEqual(plan["ticker"], "300750.SZ")
        self.assertEqual(plan["action"], "BUY")
        self.assertGreater(plan["suggested_shares"], 0)
        self.assertEqual(plan["suggested_shares"] % 100, 0)  # A-share 100-share lot discipline
        self.assertLess(plan["stop_loss"], plan["price"])
        self.assertGreater(plan["take_profit_2"], plan["take_profit_1"])
        self.assertIn("300750.SZ", paused_state["approval_prompt"])

        # Approve -> executes paper_execute and persists to portfolio.json
        res_ok = s.handle({"cmd": "resume", "checkpoint_id": ckpt_id, "decision": "approve"})
        self.assertTrue(res_ok["ok"], res_ok)
        self.assertIn("模拟成交已完成", s.runs[-1]["state"]["execution_result"])
        port = s.handle({"cmd": "portfolio_status"})["portfolio"]
        self.assertEqual(len(port["positions"]), 1)
        self.assertEqual(port["positions"][0]["ticker"], "300750.SZ")
        self.assertEqual(port["positions"][0]["shares"], plan["suggested_shares"])
        # Default cash=0: total_equity_cny strictly equals live sum of all current stocks
        self.assertEqual(port["total_equity_cny"], port["market_value_cny"])

        # Second run -> Reject leaves portfolio unchanged
        cash_before = port["cash"]
        run2 = s.handle({"cmd": "run", "input": "NVDA 预算50万 稳健"})
        self.assertTrue(run2.get("decision"))
        res_rej = s.handle({"cmd": "resume", "checkpoint_id": run2["checkpoint_id"], "decision": "reject"})
        self.assertTrue(res_rej["ok"], res_rej)
        self.assertIn("人工审批已拒绝执行", s.runs[-1]["state"]["execution_result"])
        port_after = s.handle({"cmd": "portfolio_status"})["portfolio"]
        self.assertEqual(port_after["cash"], cash_before)
        self.assertEqual(len(port_after["positions"]), 1)

    def test_high_valuation_risk_veto_and_studio_portfolio_commands(self):
        from lens_harness.studio import StudioSession
        s = StudioSession(os.path.join(self._tmp, "studio_veto"))
        self.assertTrue(s.handle({"cmd": "init", "template": "stock_invest_desk"})["ok"])

        # TSLA has PE ~96.5 and negative margin of safety -> hard Risk Manager veto
        run_r = s.handle({"cmd": "run", "input": "TSLA 稳健"})
        self.assertTrue(run_r.get("decision"))
        plan = s.runs[-1]["state"]["operation_plan"]
        self.assertEqual(plan["action"], "HOLD")
        self.assertEqual(plan["suggested_shares"], 0)
        self.assertTrue(plan["vetoes"])

        # Studio portfolio commands: manual BUY -> total equity = sum of stocks -> SELL -> reset
        b = s.handle({"cmd": "portfolio_trade", "action": "BUY", "ticker": "招行", "shares": 200, "price": 40.0})
        self.assertTrue(b["ok"], b)
        self.assertEqual(b["portfolio"]["positions"][0]["ticker"], "600036.SH")
        self.assertEqual(b["portfolio"]["total_equity_cny"], b["portfolio"]["market_value_cny"])
        sell = s.handle({"cmd": "portfolio_trade", "action": "SELL", "ticker": "600036", "shares": 200, "price": 42.0})
        self.assertTrue(sell["ok"], sell)
        self.assertEqual(len(sell["portfolio"]["positions"]), 0)
        self.assertEqual(sell["portfolio"]["cash"], 8400.0)
        rst = s.handle({"cmd": "portfolio_reset", "cash": 300000})
        self.assertTrue(rst["ok"], rst)
        self.assertEqual(rst["portfolio"]["cash"], 300000.0)

    def test_chinese_stock_name_resolution_never_silently_becomes_moutai(self):
        from lens_harness.studio import StudioSession
        s = StudioSession(os.path.join(self._tmp, "studio_names"))

        # Extended Chinese/HK names resolve accurately even in offline mode
        b1 = s.handle({"cmd": "portfolio_trade", "action": "BUY", "ticker": "寒武纪", "shares": 100, "price": 500.0})
        self.assertTrue(b1["ok"], b1)
        pos = b1["portfolio"]["positions"][0]
        self.assertEqual(pos["ticker"], "688256.SH")
        self.assertEqual(pos["name"], "寒武纪")
        self.assertTrue(len(pos["sparkline"]) >= 10)

        # HK equity supported too
        b2 = s.handle({"cmd": "portfolio_trade", "action": "BUY", "ticker": "腾讯控股", "shares": 100, "price": 400.0})
        self.assertTrue(b2["ok"], b2)
        tickers = {p["ticker"]: p["name"] for p in b2["portfolio"]["positions"]}
        self.assertEqual(tickers.get("00700.HK"), "腾讯控股")

        # Autocomplete search RPC works
        sr = s.handle({"cmd": "stock_search", "query": "紫金"})
        self.assertTrue(sr["ok"], sr)
        self.assertTrue(any(it["ticker"] == "601899.SH" for it in sr["items"]))

        # Completely unknown Chinese name MUST fail loudly — never turn into 贵州茅台 (600519.SH)!
        bad = s.handle({"cmd": "portfolio_trade", "action": "BUY", "ticker": "火星不存在科技公司", "shares": 100})
        self.assertFalse(bad["ok"], bad)
        self.assertIn("未能识别股票", bad["messages"][-1]["text"])
        tickers_after = {p["ticker"] for p in s.handle({"cmd": "portfolio_status"})["portfolio"]["positions"]}
        self.assertNotIn("600519.SH", tickers_after)

        # Freely adjust cash without wiping positions, and allow recording existing holdings at 0 cash
        cap = s.handle({"cmd": "portfolio_set_capital", "cash": 0})
        self.assertTrue(cap["ok"], cap)
        self.assertEqual(cap["portfolio"]["cash"], 0.0)
        self.assertEqual(len(cap["portfolio"]["positions"]), 2)
        ex = s.handle({"cmd": "portfolio_trade", "action": "BUY", "ticker": "美的集团", "shares": 100, "price": 72.0, "record_existing": True})
        self.assertTrue(ex["ok"], ex)
        self.assertEqual(ex["portfolio"]["cash"], 0.0)
        self.assertTrue(any(p["ticker"] == "000333.SZ" for p in ex["portfolio"]["positions"]))
        self.assertEqual(ex["portfolio"]["total_equity_cny"], ex["portfolio"]["market_value_cny"])

        # Natural-language Chinese stock questions in stock_invest_desk resolve user's stock (never silently 宁德时代)
        self.assertTrue(s.handle({"cmd": "init", "template": "stock_invest_desk"})["ok"])
        nl_r = s.handle({"cmd": "run", "input": "帮我分析一下寒武纪现在能买吗"})
        self.assertTrue(nl_r.get("decision"), nl_r)
        self.assertEqual(s.runs[-1]["state"]["ticker"], "688256.SH")
        self.assertEqual(s.runs[-1]["state"]["stock_name"], "寒武纪")

        # Unrecognized natural-language stock fails loudly instead of falling back to 宁德时代
        bad_nl = s.handle({"cmd": "run", "input": "帮我分析一下宇宙神秘未知公司"})
        self.assertFalse(bad_nl["ok"], bad_nl)
        self.assertNotEqual((s.runs[-1]["state"] or {}).get("ticker"), "300750.SZ")

    def test_no_concentration_warning_and_bidirectional_kb_integration(self):
        from lens_harness.studio import StudioSession
        s = StudioSession(os.path.join(self._tmp, "studio_kb_stock"))

        # Single 100%-weight holding triggers ZERO concentration warnings
        b1 = s.handle({"cmd": "portfolio_trade", "action": "BUY", "ticker": "寒武纪", "shares": 100, "price": 180.0})
        self.assertTrue(b1["ok"], b1)
        b2 = s.handle({"cmd": "portfolio_trade", "action": "BUY", "ticker": "招行", "shares": 100, "price": 40.0})
        self.assertTrue(b2["ok"], b2)
        self.assertFalse(any("集中度" in w for w in b2["portfolio"]["warnings"]), b2["portfolio"]["warnings"])

        # Seed a user research memo into local-kb -> agents automatically recall it during analysis
        w = s.handle({
            "cmd": "kb_write",
            "title": "寒武纪调研纪要",
            "text": "寒武纪 688256 新一代思元算力芯片订单超预期，毛利率稳步上行。[[半导体]]",
            "tags": ["股票投研", "寒武纪"],
        })
        self.assertTrue(w["ok"], w)

        self.assertTrue(s.handle({"cmd": "init", "template": "stock_invest_desk"})["ok"])
        run_r = s.handle({"cmd": "run", "input": "帮我分析一下寒武纪"})
        self.assertTrue(run_r.get("decision"), run_r)
        st = s.runs[-1]["state"]
        # 1) Recalled user memo from KB and cited in Bull case & report
        recalled_titles = [h["title"] for h in (st.get("kb_context") or [])]
        self.assertIn("寒武纪调研纪要", recalled_titles)
        self.assertIn("寒武纪调研纪要", st["bull_case"])
        self.assertIn("本地知识库参考依据", st["report"])
        # 2) Auto-archived agent research note back into local-kb with wiki-links & tags
        archived = st.get("kb_archived") or {}
        self.assertEqual(archived.get("title"), "投研笔记：寒武纪(688256.SH)")
        kb_docs = {d["title"]: d for d in s.handle({"cmd": "kb_docs"})["docs"]}
        self.assertIn("投研笔记：寒武纪(688256.SH)", kb_docs)
        self.assertIn("股票投研", kb_docs["投研笔记：寒武纪(688256.SH)"]["tags"])

        # 3) Explicit stock_kb_recall & stock_kb_archive tools + stock_kb_save command work
        reg = PluginRegistry(state_path=os.path.join(self._tmp, "st_kb.json"))
        reg.scan()
        tools = reg.tools()
        self.assertIn("寒武纪调研纪要", tools["stock_kb_recall"]("寒武纪"))
        self.assertIn("已归档至本地知识库", tools["stock_kb_archive"]("宁德时代"))
        sv = s.handle({"cmd": "stock_kb_save", "title": "手动投研备忘", "text": "关注 [[宁德时代]] 储能出货"})
        self.assertTrue(sv["ok"], sv)


if __name__ == "__main__":
    unittest.main()
