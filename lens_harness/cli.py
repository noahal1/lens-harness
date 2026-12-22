"""``python -m lens_harness`` — inspect a trace, or run an example.

Commands::

    python -m lens_harness show traces/<file>.jsonl        # render a trace
    python -m lens_harness dag traces/<file>.jsonl         # checkpoint DAG
    python -m lens_harness summary traces/<file>.jsonl     # event counts
    python -m lens_harness checkpoints traces/<file>.jsonl # list checkpoints
    python -m lens_harness state traces/<file>.jsonl [<ckpt_id>]
    python -m lens_harness state traces/<file>.jsonl --at <superstep>
    python -m lens_harness watch traces/<file>.jsonl       # follow a live run
    python -m lens_harness diff traces/a.jsonl traces/b.jsonl  # compare two traces
    python -m lens_harness serve traces/<file>.jsonl       # the web view of a trace
    python -m lens_harness serve a.jsonl b.jsonl           # the diff in a browser
    python -m lens_harness run examples.agent:build --input '{"question":"..."}'

``show``/``dag``/``checkpoints``/``watch``/``serve`` take only a trace. ``state``
takes the trace first and then optionally a checkpoint id, or ``--at N`` for the
state that superstep produced. ``diff`` takes exactly two traces and exits 1
when they differ (GNU diff convention). ``serve`` opens a browser page that is
a pure function of the same trace the terminal renderer reads; ``--follow``
keeps reading a run in progress; a second trace argument switches it to the
comparison page (/compare + /api/diff).
"""

from __future__ import annotations

import argparse
import importlib
import inspect
import json
import os
import sys
from typing import Any

from .events import Event, read_trace
from .render import (
    RenderOptions,
    list_checkpoints,
    make_palette,
    render_checkpoint_dag,
    render_events,
    render_summary,
    replay_state_summary_at,
)


def _load(path: str | None) -> list[Event]:
    # ``path`` is optional on the ``state`` subcommand, so a missing argument
    # arrives here as None and must not reach ``os.path.exists`` (it raises
    # "path should be string, bytes, os.PathLike or integer, not NoneType").
    if path is None:
        raise SystemExit(
            "no trace given: pass a trace file, e.g. "
            "`state traces/<run_id>.jsonl --at 2`"
        )
    if not os.path.exists(path):
        raise SystemExit(f"no such trace: {path}")
    return read_trace(path)


def _force_utf8_stdout() -> None:
    """Windows consoles default to GBK/cp1252; our box-drawing glyphs are not.

    Reconfiguring is safer than asking the user to set PYTHONIOENCODING, and
    ``errors="replace"`` guarantees the CLI never crashes on a stray glyph.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def _palette(args: argparse.Namespace) -> Any:
    return make_palette(False if getattr(args, "no_color", False) else None)


def cmd_show(args: argparse.Namespace) -> int:
    events = _load(args.trace)
    print(render_events(
        events,
        options=RenderOptions(
            show_tokens=not args.no_tokens,
            show_state=not args.no_state,
            show_diff=not args.no_diff,
        ),
        palette=_palette(args),
    ))
    return 0


def cmd_dag(args: argparse.Namespace) -> int:
    print(render_checkpoint_dag(_load(args.trace), palette=_palette(args)))
    return 0


def cmd_summary(args: argparse.Namespace) -> int:
    print(render_summary(_load(args.trace), palette=_palette(args)))
    return 0


def cmd_checkpoints(args: argparse.Namespace) -> int:
    for ckpt in list_checkpoints(_load(args.trace)):
        print(f"{ckpt['checkpoint_id']}  ss={ckpt['superstep']:<3} "
              f"{ckpt['status']:<12} next={','.join(ckpt['next_nodes']) or 'end'}")
    return 0


def cmd_state(args: argparse.Namespace) -> int:
    events = _load(args.trace)
    target = args.checkpoint_id
    # --at N is sugar for "the checkpoint that produced superstep N", which is
    # what you actually want when reading a trace top to bottom and you spot
    # something odd at a given step.
    if target is None and args.at is not None:
        matches = [c for c in list_checkpoints(events)
                   if c.get("superstep") == args.at]
        if not matches:
            raise SystemExit(f"no checkpoint at superstep {args.at}")
        target = matches[-1]["checkpoint_id"]
    if target is None:
        raise SystemExit("pass a checkpoint id, or --at <superstep>")
    # The checkpoint file has the FULL state; the trace only carries a summary
    # (summarize_state truncates long strings and lists). Prefer the file, and
    # say so when falling back to the summary so nobody mistakes truncation
    # for the real value (DESIGN.md §11.4).
    state = _full_state_from_checkpoint(args.trace, target)
    source = "checkpoint file"
    if state is None:
        state = replay_state_summary_at(events, target)
        source = "trace summary (long values truncated)"
    if state is None:
        raise SystemExit(f"checkpoint not found in trace: {target}")
    print(f"# full state from {source}")
    print(json.dumps(state, ensure_ascii=False, indent=2))
    return 0


def _full_state_from_checkpoint(trace_path: str, checkpoint_id: str) -> dict[str, Any] | None:
    """Read the complete state out of ``<trace_dir>/checkpoints/<id>.json``.

    The trace stores summaries; only the checkpoint file has every value. The
    path convention is the one :class:`CheckpointStore` writes — the trace's
    sibling ``checkpoints/`` directory — and a missing file is normal (old
    traces, or a checkpoint dir deleted on purpose), hence the ``None``.
    """
    trace_dir = os.path.dirname(trace_path) or "."
    path = os.path.join(trace_dir, "checkpoints", f"{checkpoint_id}.json")
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh).get("state")


def cmd_watch(args: argparse.Namespace) -> int:
    """Follow a trace file while a run is still writing it."""
    from .events import follow_trace

    pal = _palette(args)
    print(pal.dim(f"following {args.trace} (Ctrl-C to stop)"))
    buffer: list[Event] = []
    try:
        for event in follow_trace(args.trace):
            buffer.append(event)
            # Re-rendering the whole buffer keeps the renderer stateless and the
            # contract simple; traces are small enough that this is fine.
            print("\033[H\033[2J", end="")
            print(render_events(buffer, palette=pal))
    except KeyboardInterrupt:
        return 0
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    """Compare two traces after normalizing the fields that always change.

    Exit code follows GNU diff: 1 means "differences found" (a signal, not a
    failure), 0 means the two runs behaved identically after normalization.
    """
    from .compare import diff_traces, render_diff

    events_a = _load(args.trace)
    events_b = _load(args.trace_b)
    diff = diff_traces(events_a, events_b)
    print(render_diff(diff, palette=_palette(args), max_only=args.max_only))
    return 1 if not diff.identical else 0


def cmd_run(args: argparse.Namespace) -> int:
    """Import ``module:attr`` and call it to get the events of one run.

    ``--graph <spec.json>`` switches to the DSL path: the JSON file *is* the
    program, compiled by :mod:`lens_harness.dsl` into the ordinary StateGraph.
    """
    if getattr(args, "graph", None):
        from .dsl import run_spec

        events = run_spec(
            args.graph,
            json.loads(args.input) if args.input else {},
            trace_dir=args.trace_dir,
            llm_spec=args.llm,
        )
        print(render_events(events, options=RenderOptions(show_tokens=not args.no_tokens)))
        return 0

    if not args.target:
        raise SystemExit("pass a target like 'examples.agent:build', or --graph <spec.json>")
    target = args.target
    if ":" not in target:
        raise SystemExit("target must look like 'module.submodule:attribute'")
    module_name, attr = target.split(":", 1)
    sys.path.insert(0, os.getcwd())
    module = importlib.import_module(module_name)
    factory = getattr(module, attr)
    inputs = json.loads(args.input) if args.input else {}

    # Pass only the keyword arguments the target actually declares. Every
    # example writes its own ``build()`` and they legitimately differ (the
    # approval demo has no LLM, so no ``llm_spec``); hard-coding one signature
    # made ``run`` work for exactly one example.
    wanted = {
        "inputs": inputs,
        "trace_dir": args.trace_dir,
        "llm_spec": args.llm,
    }
    try:
        accepted = inspect.signature(factory).parameters
    except (TypeError, ValueError):  # builtins and some C callables
        accepted = wanted.keys()
    kwargs = {k: v for k, v in wanted.items() if k in accepted}
    events = factory(**kwargs)
    print(render_events(events, options=RenderOptions(show_tokens=not args.no_tokens)))
    return 0


def _resolve_default_trace() -> tuple[str, bool]:
    """Pick a default trace when ``lens serve`` is invoked without a positional file.

    Returns ``(trace_path, force_follow)``:
      1. ``$LENS_TRACE`` if set and exists;
      2. Newest ``.jsonl`` in the Studio trace directory;
      3. Bundled demo trace under ``<repo>/traces/``;
      4. Fresh empty placeholder trace in ``follow=True`` mode so the workbench
         always starts cleanly even in an empty working directory.
    """
    env_trace = (os.environ.get("LENS_TRACE") or "").strip()
    if env_trace and os.path.isfile(env_trace):
        return env_trace, False

    from .studio import TRACE_DIR as _STUDIO_DIR

    studio_dir = os.environ.get("LENS_TRACE_DIR") or _STUDIO_DIR
    if os.path.isdir(studio_dir):
        jfiles = [
            os.path.join(studio_dir, fn)
            for fn in os.listdir(studio_dir)
            if fn.endswith(".jsonl") and os.path.isfile(os.path.join(studio_dir, fn))
        ]
        if jfiles:
            return max(jfiles, key=os.path.getmtime), False

    repo_traces = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "traces"
    )
    for cand in (
        os.path.join(repo_traces, "r_70b323a6.jsonl"),
        os.path.join(os.getcwd(), "traces", "r_70b323a6.jsonl"),
    ):
        if os.path.isfile(cand):
            return cand, False
    if os.path.isdir(repo_traces):
        jfiles = [
            os.path.join(repo_traces, fn)
            for fn in sorted(os.listdir(repo_traces))
            if fn.endswith(".jsonl") and os.path.isfile(os.path.join(repo_traces, fn))
        ]
        if jfiles:
            return jfiles[0], False

    os.makedirs(studio_dir, exist_ok=True)
    placeholder = os.path.join(studio_dir, "waiting.jsonl")
    if not os.path.exists(placeholder):
        with open(placeholder, "w", encoding="utf-8"):
            pass
    return placeholder, True


def cmd_serve(args: argparse.Namespace) -> int:
    """Launch the Studio workbench and Lens trace viewer over HTTP."""
    from .serve import serve

    trace_path = args.trace
    follow = bool(args.follow)
    if not trace_path:
        trace_path, auto_follow = _resolve_default_trace()
        follow = follow or auto_follow

    try:
        return serve(
            trace_path,
            host=args.host,
            port=args.port,
            follow=follow,
            compare_path=args.trace_b,
        )
    except FileNotFoundError:
        raise SystemExit(f"no such trace: {trace_path}")
    except OSError as exc:
        # Almost always "port already in use"; say what to do about it.
        raise SystemExit(f"cannot serve on {args.host}:{args.port}: {exc}")


def cmd_eval(args: argparse.Namespace) -> int:
    """Run a batch of regression test cases against a JSON graph spec.

    Exit 0 when every case passes, 1 when any assertion fails.
    """
    from . import dsl
    from .eval import load_cases, render_eval, run_eval

    spec_path = os.path.abspath(args.spec)
    cases_path = os.path.abspath(args.cases)
    spec = dsl.load_spec(spec_path)
    cases = load_cases(cases_path)
    provider, _, model = (args.llm.partition(":") if args.llm else (None, "", ""))
    report = run_eval(
        spec,
        cases,
        trace_dir=args.trace_dir,
        provider=provider or None,
        model=model or None,
        spec_dir_override=os.path.dirname(spec_path),
        base_dir=os.path.dirname(cases_path),
    )
    print(render_eval(report, palette=_palette(args)))
    return 0 if report.all_passed else 1


def cmd_plugin(args: argparse.Namespace) -> int:
    """DSH-style plugin lifecycle CLI: list / inspect / enable / disable / pack / install / uninstall / doctor."""
    from .plugins import PluginError, pack_plugin, registry

    action = args.plugin_action
    reg = registry()
    try:
        if action == "list":
            rows = reg.listing()
            if getattr(args, "json", False):
                print(json.dumps({"plugins": rows, "errors": reg.load_errors()}, ensure_ascii=False, indent=2))
                return 0
            if not rows:
                print("No plugins discovered.")
            else:
                print(f"{'NAME':<18} {'KIND':<11} {'VER':<8} {'SRC':<10} {'ON':<4} {'EFF':<4} PROVIDES")
                for p in rows:
                    prov = p.get("provides") or {}
                    parts = []
                    for k, lbl in (("tools", "T"), ("node_types", "N"), ("templates", "Tpl"), ("commands", "Cmd"), ("hooks", "H")):
                        cnt = len(prov.get(k) or [])
                        if cnt:
                            parts.append(f"{lbl}:{cnt}")
                    if prov.get("ui"):
                        parts.append(f"UI:{prov['ui']}")
                    state = "on" if p["enabled"] else "off"
                    print(
                        f"{p['name']:<18} {p['kind']:<11} {p['version']:<8} "
                        f"{p.get('source', 'builtin'):<10} {state:<4} {p.get('effects', 0):<4} {', '.join(parts) or '-'}"
                    )
            for err in reg.load_errors():
                print(f"error: {err}", file=sys.stderr)
            return 0

        if action == "inspect":
            info = reg.inspect_plugin(args.name)
            print(json.dumps(info, ensure_ascii=False, indent=2))
            return 0

        if action == "enable":
            changed = reg.set_enabled(args.name, True)
            print(f"enabled: {', '.join(changed) or args.name}")
            return 0

        if action == "disable":
            changed = reg.set_enabled(args.name, False, cascade=bool(args.cascade))
            print(f"disabled (effects reversed): {', '.join(changed) or args.name}")
            return 0

        if action == "pack":
            res = pack_plugin(args.dir, out_path=args.output)
            print(f"packed {res['name']}@{res['version']} -> {res['path']} ({res['files']} files, {res['bytes']} bytes)")
            return 0

        if action == "install":
            info = reg.install(args.source, target_dir=args.target_dir)
            print(f"installed {info['name']}@{info['version']} ({info['effects']} active effects) -> {info['plugin_dir']}")
            return 0

        if action == "uninstall":
            res = reg.uninstall(args.name, cascade=bool(args.cascade))
            print(f"uninstalled {res['uninstalled']} (removed {res['removed_dir']})")
            return 0

        if action == "doctor":
            rep = reg.doctor()
            if getattr(args, "json", False):
                print(json.dumps(rep, ensure_ascii=False, indent=2))
            elif rep["ok"]:
                print(f"doctor: OK ({rep['checked']} plugin(s) checked, 0 issues)")
            else:
                print(f"doctor: FAILED ({len(rep['issues'])} issue(s) across {rep['checked']} plugin(s))")
                for item in rep["issues"]:
                    print(f"  [{item['severity']}] {item['plugin']}: {item['message']}")
            return 0 if rep["ok"] else 1

    except (KeyError, PluginError, ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


def _add_color_flag(parser: argparse.ArgumentParser) -> None:
    """``--no-color`` must work both before and after the subcommand."""
    parser.add_argument("--no-color", action="store_true", default=argparse.SUPPRESS,
                        help="disable ANSI colors")


def build_parser() -> argparse.ArgumentParser:
    # RawDescriptionHelpFormatter keeps the newlines in ``__doc__``. The default
    # formatter re-wraps the description and flattens every newline, so `--help`
    # printed the whole command list as one unreadable paragraph.
    parser = argparse.ArgumentParser(
        prog="lens",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_color_flag(parser)
    sub = parser.add_subparsers(dest="command", required=True)

    p_show = sub.add_parser("show", help="render a trace")
    _add_color_flag(p_show)
    p_show.add_argument("trace")
    p_show.add_argument("--no-tokens", action="store_true")
    p_show.add_argument("--no-state", action="store_true")
    p_show.add_argument("--no-diff", action="store_true")
    p_show.set_defaults(func=cmd_show)

    p_dag = sub.add_parser("dag", help="print the checkpoint DAG")
    _add_color_flag(p_dag)
    p_dag.add_argument("trace")
    p_dag.set_defaults(func=cmd_dag)

    p_sum = sub.add_parser("summary", help="event counts")
    _add_color_flag(p_sum)
    p_sum.add_argument("trace")
    p_sum.set_defaults(func=cmd_summary)

    p_ckpt = sub.add_parser("checkpoints", help="list checkpoints")
    _add_color_flag(p_ckpt)
    p_ckpt.add_argument("trace")
    p_ckpt.set_defaults(func=cmd_checkpoints)

    p_state = sub.add_parser("state", help="state at a checkpoint")
    _add_color_flag(p_state)
    p_state.add_argument("trace", nargs="?")
    p_state.add_argument("checkpoint_id", nargs="?")
    p_state.add_argument("--at", type=int, default=None,
                         help="superstep whose resulting state you want")
    p_state.set_defaults(func=cmd_state)

    p_watch = sub.add_parser("watch", help="follow a live trace")
    _add_color_flag(p_watch)
    p_watch.add_argument("trace")
    p_watch.set_defaults(func=cmd_watch)

    p_diff = sub.add_parser("diff", help="compare two traces")
    _add_color_flag(p_diff)
    p_diff.add_argument("trace")
    p_diff.add_argument("trace_b")
    p_diff.add_argument("--max-only", type=int, default=20,
                        help="cap on listed only-a/only-b records")
    p_diff.set_defaults(func=cmd_diff)

    p_serve = sub.add_parser("serve", help="launch the Studio workbench and Lens trace viewer")
    _add_color_flag(p_serve)
    p_serve.add_argument("trace", nargs="?", default=None,
                         help="optional trace .jsonl (defaults to latest studio/demo trace)")
    p_serve.add_argument("trace_b", nargs="?", default=None,
                         help="second trace: serve the comparison page")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8000, help="0 picks a free port")
    p_serve.add_argument("--follow", action="store_true",
                         help="keep following a trace a run is still writing")
    p_serve.set_defaults(func=cmd_serve)

    p_run = sub.add_parser("run", help="run an example that returns events")
    _add_color_flag(p_run)
    p_run.add_argument("target", nargs="?", default=None,
                       help="module:attr (not needed with --graph)")
    p_run.add_argument("--graph", default=None,
                       help="a JSON graph spec: the file is the program")
    p_run.add_argument("--input", default="{}")
    p_run.add_argument("--trace-dir", default="traces")
    p_run.add_argument("--llm", default=None,
                       help="mock | auto | openai:<model> | <provider>:<model> "
                            "(deepseek/moonshot/qwen/zhipu/mistral/xai/openrouter/ollama)")
    p_run.add_argument("--no-tokens", action="store_true")
    p_run.set_defaults(func=cmd_run)

    p_eval = sub.add_parser("eval", help="run batch regression cases against a JSON spec")
    _add_color_flag(p_eval)
    p_eval.add_argument("spec", help="path to JSON graph spec")
    p_eval.add_argument("cases", help="path to JSON eval cases file")
    p_eval.add_argument("--trace-dir", default="traces")
    p_eval.add_argument("--llm", default=None, help="mock | auto | <provider>:<model>")
    p_eval.set_defaults(func=cmd_eval)

    p_plug = sub.add_parser("plugin", help="DSH-style plugin lifecycle (list/inspect/enable/disable/pack/install/uninstall/doctor)")
    psub = p_plug.add_subparsers(dest="plugin_action", required=True)

    pl_list = psub.add_parser("list", help="list installed plugins and capabilities")
    pl_list.add_argument("--json", action="store_true", help="output JSON")
    pl_list.set_defaults(func=cmd_plugin)

    pl_insp = psub.add_parser("inspect", help="inspect one plugin manifest and active effect ledger")
    pl_insp.add_argument("name")
    pl_insp.set_defaults(func=cmd_plugin)

    pl_en = psub.add_parser("enable", help="enable a plugin")
    pl_en.add_argument("name")
    pl_en.set_defaults(func=cmd_plugin)

    pl_dis = psub.add_parser("disable", help="disable a plugin and reverse its effects")
    pl_dis.add_argument("name")
    pl_dis.add_argument("--cascade", action="store_true", help="also disable active dependents")
    pl_dis.set_defaults(func=cmd_plugin)

    pl_pack = psub.add_parser("pack", help="bundle a plugin directory into a distributable .lenspkg archive")
    pl_pack.add_argument("dir", help="plugin directory containing plugin.json")
    pl_pack.add_argument("-o", "--output", default=None, help="output .lenspkg file path")
    pl_pack.set_defaults(func=cmd_plugin)

    pl_inst = psub.add_parser("install", help="install a plugin from a .lenspkg/.zip archive or directory")
    pl_inst.add_argument("source", help="path to .lenspkg/.zip or plugin directory")
    pl_inst.add_argument("--target-dir", default=None, help="override ~/.lens-plugins destination")
    pl_inst.set_defaults(func=cmd_plugin)

    pl_un = psub.add_parser("uninstall", help="uninstall a user-installed plugin")
    pl_un.add_argument("name")
    pl_un.add_argument("--cascade", action="store_true", help="also disable active dependents")
    pl_un.set_defaults(func=cmd_plugin)

    pl_doc = psub.add_parser("doctor", help="audit all plugins, refs, injects, and templates")
    pl_doc.add_argument("--json", action="store_true", help="output JSON")
    pl_doc.set_defaults(func=cmd_plugin)
    return parser


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdout()
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
