#!/usr/bin/env python3
"""Desktop launcher for lens-harness.

Electron starts this file with the bundled embeddable Python interpreter.  It
does the three things the browser-oriented ``lens_harness.cli serve`` command
cannot do on its own:

1. **Seed a user data directory.**  The first run copies the bundled demo
   traces (and saved orchestrations) into ``<data-dir>/traces`` so the desktop
   app opens on a real run instead of an empty screen.  Later runs never touch
   the directory again -- the marker ``<data-dir>/.seeded`` records that.
2. **Point every kernel store at that directory.**  The kernel's defaults live
   in ``~/.lens-*``; a desktop app should keep its state next to its other
   user data (and out of the user's home directory).  Each override is an
   environment variable the kernel already honours, so no kernel code changes
   are needed.
3. **Bind the HTTP server and announce its port.**  Electron passes ``--port
   0`` (pick a free port) and ``--ready-file <path>``; once the socket is
   bound we atomically write ``{"port": ..., "url": ...}`` to the ready file,
   which is how Electron learns where to point the window.  Nothing is parsed
   out of stdout, so the server log stays a plain log.

The launcher is deliberately thin: the page, the API and the SSE stream are
served by ``lens_harness.serve`` exactly as in the browser workflow.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import sys
import threading
import time

#: Files in the bundled trace directory that must never be copied into user
#: data.  ``.llm-config.json`` holds the API key of whoever ran the Studio
#: during development; it is user state, not part of the product.
_SEED_SKIP = {".llm-config.json"}


def _log(message: str) -> None:
    print(f"[launcher] {message}", flush=True)


def _seed_traces(payload: str, data_dir: str) -> None:
    """Copy the bundled demo runs into ``<data-dir>/traces`` exactly once."""
    marker = os.path.join(data_dir, ".seeded")
    if os.path.exists(marker):
        return
    src_root = os.path.join(payload, "traces")
    dst_root = os.path.join(data_dir, "traces")
    os.makedirs(dst_root, exist_ok=True)
    if not os.path.isdir(src_root):
        _log(f"no bundled traces at {src_root}; starting empty")
        _write_marker(marker)
        return

    copied = 0
    # Top-level pinned traces (r_*.jsonl) become runs directly in the trace dir.
    for name in sorted(os.listdir(src_root)):
        src = os.path.join(src_root, name)
        if os.path.isfile(src) and name.endswith(".jsonl"):
            shutil.copy2(src, os.path.join(dst_root, name))
            copied += 1
    # The studio bundle holds runs, saved orchestrations and checkpoints.
    studio_src = os.path.join(src_root, "studio")
    if os.path.isdir(studio_src):
        for name in sorted(os.listdir(studio_src)):
            if name in _SEED_SKIP:
                continue
            src = os.path.join(studio_src, name)
            dst = os.path.join(dst_root, name)
            if os.path.isdir(src):
                shutil.copytree(src, dst, dirs_exist_ok=True)
            elif not os.path.exists(dst):
                shutil.copy2(src, dst)
            copied += 1
    _write_marker(marker)
    _log(f"seeded {copied} bundled entries into {dst_root}")


def _write_marker(marker: str) -> None:
    try:
        with open(marker, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": time.time()}) + "\n")
    except OSError as exc:
        _log(f"could not write seed marker: {exc}")


def _latest_trace(trace_dir: str) -> str | None:
    """Newest ``r_*.jsonl`` run in the trace dir, or None."""
    try:
        names = [
            os.path.join(trace_dir, name)
            for name in os.listdir(trace_dir)
            if name.startswith("r_") and name.endswith(".jsonl")
        ]
    except OSError:
        return None
    names = [p for p in names if os.path.isfile(p)]
    if not names:
        return None
    return max(names, key=os.path.getmtime)


def _default_trace(payload: str, trace_dir: str) -> str:
    """Pick the trace the server is bound to at startup.

    ``/lens`` without ``?trace=`` streams this file; Studio's ``latest``
    selector resolves the same way.  A user who has already produced a run
    gets their newest one; a fresh install gets the newest bundled demo run.
    """
    found = _latest_trace(trace_dir)
    if found:
        return found
    bundled = os.path.join(payload, "traces", "r_70b323a6.jsonl")
    if os.path.isfile(bundled):
        return bundled
    # make_server needs a readable file; a missing trace is reported to
    # Electron through the ready file rather than a traceback on stderr.
    raise FileNotFoundError(
        f"no trace to serve in {trace_dir} and no bundled demo trace at {bundled}"
    )


def _configure_env(data_dir: str) -> None:
    """Redirect every kernel store into the app's data directory.

    Only set a variable when the caller has not already chosen one, so power
    users can still override individual stores from the environment.
    """
    def put(name: str, *parts: str) -> None:
        os.environ.setdefault(name, os.path.join(data_dir, *parts))

    put("LENS_TRACE_DIR", "traces")
    put("LENS_KB_PATH", "kb", "kb.json")
    put("LENS_KG_PATH", "kg", "kg.json")
    put("LENS_VARS_PATH", "vars", "vars.json")
    put("LENS_STOCK_PORTFOLIO_PATH", "stock", "portfolio.json")
    put("LENS_USER_PLUGINS_DIR", "plugins")
    put("LENS_PLUGIN_STATE_PATH", "plugins-state.json")
    put("LENS_PLUGIN_CONFIG_PATH", "plugins-config.json")


def _write_ready(path: str, record: dict) -> None:
    """Write the ready file atomically so Electron never reads a half file."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(record, fh)
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="lens-harness desktop launcher")
    parser.add_argument("--payload", required=True,
                        help="directory containing lens_harness, webapp/dist, site, traces")
    parser.add_argument("--data-dir", required=True,
                        help="per-user directory for traces, checkpoints and stores")
    parser.add_argument("--ready-file", required=True,
                        help="file to write {port, url, trace} into once bound")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0, help="0 picks a free port")
    args = parser.parse_args(argv)

    payload = os.path.abspath(args.payload)
    data_dir = os.path.abspath(args.data_dir)
    if payload not in sys.path:
        sys.path.insert(0, payload)

    try:
        os.makedirs(data_dir, exist_ok=True)
        _seed_traces(payload, data_dir)
        _configure_env(data_dir)
        from lens_harness.serve import make_server

        trace_path = _default_trace(payload, os.path.join(data_dir, "traces"))
        httpd = make_server(trace_path, host=args.host, port=args.port, follow=False)
        actual_port = httpd.server_address[1]
        url = f"http://{args.host}:{actual_port}/"
        _write_ready(args.ready_file, {
            "ok": True,
            "port": actual_port,
            "url": url,
            "trace": trace_path,
            "pid": os.getpid(),
        })
        _log(f"serving {trace_path} at {url}")
    except Exception as exc:  # noqa: BLE001 - Electron reads the ready file
        _log(f"startup failed: {type(exc).__name__}: {exc}")
        try:
            _write_ready(args.ready_file, {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
            })
        except OSError:
            pass
        return 1

    # Electron stops the child with TerminateProcess on Windows; on POSIX a
    # SIGTERM should shut the HTTP server down cleanly so sockets close.
    def _stop(signum, _frame):  # noqa: ANN001 - signal handler signature
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    for name in ("SIGTERM", "SIGINT"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, _stop)
            except (ValueError, OSError):
                pass

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    _log("stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
